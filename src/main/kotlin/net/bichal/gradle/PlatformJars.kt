package net.bichal.gradle

import org.gradle.api.DefaultTask
import org.gradle.api.Project
import org.gradle.api.file.ConfigurableFileCollection
import org.gradle.api.file.RegularFileProperty
import org.gradle.api.provider.ListProperty
import org.gradle.api.publish.PublishingExtension
import org.gradle.api.publish.maven.MavenPublication
import org.gradle.api.tasks.CacheableTask
import org.gradle.api.tasks.Input
import org.gradle.api.tasks.InputFiles
import org.gradle.api.tasks.OutputFile
import org.gradle.api.tasks.PathSensitive
import org.gradle.api.tasks.PathSensitivity
import org.gradle.api.tasks.TaskAction
import org.gradle.api.tasks.bundling.AbstractArchiveTask
import org.gradle.api.tasks.bundling.Zip
import java.io.File
import java.security.MessageDigest

/**
 * Per-system copies of the mod jar, for people who want the explicit file for
 * their OS (GitHub releases), declared in the mod's TOML:
 *
 * ```toml
 * [publish]
 * platforms = ["windows", "linux", "macos", "java"]
 * ```
 *
 * Each `<os>Jar` task writes `<mod>-<version>-<os>.jar` next to the universal
 * jar in `build/libs/<mod version>/`: the same jar with only that OS's
 * `natives/<os>-<arch>/` directories (every architecture of it). `java` keeps
 * no native library at all, for the pure-Java fallbacks everywhere. Entries
 * keep the universal jar's order, so META-INF/MANIFEST.MF stays first.
 *
 * Where the mod publishes to a Maven repository, what they are goes with it
 * ([FILES]), for the mods that offer to download this one ([RequiredMods]).
 */
object PlatformJars {

    val OPERATING_SYSTEMS = listOf("windows", "linux", "macos")
    val SUPPORTED = OPERATING_SYSTEMS + "java"

    /** Classifier of the Maven artifact with `<platform>.size` and `<platform>.sha256` of each jar. */
    const val FILES = "files"

    fun register(project: Project, platforms: List<String>, modVersion: String) {
        if (platforms.isEmpty()) {
            return
        }
        val unknown = platforms.filterNot { it in SUPPORTED }
        require(unknown.isEmpty()) { "[publish] platforms $unknown are not supported; use any of $SUPPORTED" }

        val jar = project.tasks.named(ModPackaging.releaseJar(project), AbstractArchiveTask::class.java)
        val outDir = project.rootProject.layout.buildDirectory.dir("libs/$modVersion")
        val tasks = platforms.map { platform ->
            project.tasks.register("${platform}Jar", Zip::class.java) {
                group = "build"
                description = if (platform == "java") "Mod jar without native libraries."
                else "Mod jar with only the $platform native libraries."
                dependsOn(jar)
                archiveBaseName.set(jar.flatMap { it.archiveBaseName })
                archiveVersion.set(jar.flatMap { it.archiveVersion })
                archiveClassifier.set(platform)
                archiveExtension.set("jar")
                destinationDirectory.set(outDir)
                from(project.zipTree(jar.flatMap { it.archiveFile })) {
                    if (platform == "java") {
                        exclude("natives/**")
                    } else {
                        OPERATING_SYSTEMS.filter { it != platform }.forEach { exclude("natives/$it-*/**") }
                    }
                }
            }
        }
        project.tasks.register("platformJars") {
            group = "build"
            description = "Builds the per-system jars declared in [publish] platforms."
            dependsOn(tasks)
        }
        project.tasks.matching { it.name == "buildAndCollect" }.configureEach { dependsOn("platformJars") }

        val files = project.tasks.register("platformFiles", PlatformFilesTask::class.java) {
            description = "Size and SHA-256 of the per-system jars."
            this.platforms.set(platforms)
            jars.from(tasks)
            output.set(project.layout.buildDirectory.file("generated/platformFiles/files.properties"))
        }
        project.pluginManager.withPlugin("maven-publish") {
            project.extensions.getByType(PublishingExtension::class.java).publications.withType(MavenPublication::class.java).configureEach {
                artifact(files.flatMap { it.output }) { classifier = FILES }
            }
        }
    }

    /** Lines of `<name>.size` and `<name>.sha256` for a file. */
    internal fun describe(name: String, file: File): Map<String, String> = mapOf(
        "$name.size" to "${file.length()}",
        "$name.sha256" to MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString("") { "%02x".format(it) },
    )

    /** A properties file that is always the same for the same values. */
    internal fun properties(values: Map<String, String>): String =
        values.toSortedMap().entries.joinToString("") { (key, value) -> "$key=$value\n" }
}

@CacheableTask
abstract class PlatformFilesTask : DefaultTask() {
    @get:Input abstract val platforms: ListProperty<String>
    @get:InputFiles @get:PathSensitive(PathSensitivity.NAME_ONLY) abstract val jars: ConfigurableFileCollection
    @get:OutputFile abstract val output: RegularFileProperty

    @TaskAction
    fun write() {
        val described = platforms.get().zip(jars.files).flatMap { (platform, jar) -> PlatformJars.describe(platform, jar).toList() }
        output.get().asFile.writeText(PlatformJars.properties(described.toMap()))
    }
}
