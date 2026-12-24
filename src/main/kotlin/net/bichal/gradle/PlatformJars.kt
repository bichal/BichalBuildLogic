package net.bichal.gradle

import org.gradle.api.DefaultTask
import org.gradle.api.Project
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.file.FileSystemOperations
import org.gradle.api.file.RegularFileProperty
import org.gradle.api.provider.Property
import org.gradle.api.tasks.CacheableTask
import org.gradle.api.tasks.Input
import org.gradle.api.tasks.InputFile
import org.gradle.api.tasks.OutputDirectory
import org.gradle.api.tasks.PathSensitive
import org.gradle.api.tasks.PathSensitivity
import org.gradle.api.tasks.TaskAction
import org.gradle.api.tasks.bundling.AbstractArchiveTask
import org.gradle.api.tasks.bundling.Zip
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipFile
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream
import javax.inject.Inject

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
 * no native library at all, for the pure-Java fallbacks everywhere. The mods
 * inside the jar (`[depends_on.<id>] embed`) are cut down in the same way.
 * Entries keep the universal jar's order, so META-INF/MANIFEST.MF stays first.
 */
object PlatformJars {

    val OPERATING_SYSTEMS = listOf("windows", "linux", "macos")
    val SUPPORTED = OPERATING_SYSTEMS + "java"

    /** Whether a jar entry is a native library of another system than [platform], or any at all for `java`. */
    fun isForeign(entry: String, platform: String): Boolean =
        if (platform == "java") entry == "natives" || entry.startsWith("natives/")
        else OPERATING_SYSTEMS.any { it != platform && entry.startsWith("natives/$it-") }

    /** Whether a jar entry is a mod inside it, where ModDevGradle's jarJar or Loom's include puts them. */
    fun isEmbedded(entry: String): Boolean =
        entry.endsWith(".jar") && (entry.startsWith("META-INF/jarjar/") || entry.startsWith("META-INF/jars/"))

    fun register(project: Project, platforms: List<String>, modVersion: String) {
        if (platforms.isEmpty()) {
            return
        }
        val unknown = platforms.filterNot { it in SUPPORTED }
        require(unknown.isEmpty()) { "[publish] platforms $unknown are not supported; use any of $SUPPORTED" }

        val jar = project.tasks.named(ModPackaging.releaseJar(project), AbstractArchiveTask::class.java)
        val outDir = project.rootProject.layout.buildDirectory.dir("libs/$modVersion")
        val tasks = platforms.map { platform ->
            val inside = project.tasks.register("${platform}EmbeddedJars", EmbeddedJarsTask::class.java) {
                description = "The mods inside the jar, " +
                        if (platform == "java") "without native libraries." else "with only the $platform native libraries."
                this.jar.set(jar.flatMap { it.archiveFile })
                this.platform.set(platform)
                output.set(project.layout.buildDirectory.dir("embeddedJars/$platform"))
            }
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
                    exclude { isForeign(it.relativePath.pathString, platform) || isEmbedded(it.relativePath.pathString) }
                }
                from(inside) {} // a spec of its own, or its files would come before the ones above
            }
        }
        project.tasks.register("platformJars") {
            group = "build"
            description = "Builds the per-system jars declared in [publish] platforms."
            dependsOn(tasks)
        }
        project.tasks.matching { it.name == "buildAndCollect" }.configureEach { dependsOn("platformJars") }
    }
}

/** Writes the mods that are inside [jar], at the paths they have there, without the native libraries of other systems than [platform]. */
@CacheableTask
abstract class EmbeddedJarsTask @Inject constructor(private val files: FileSystemOperations) : DefaultTask() {

    @get:InputFile
    @get:PathSensitive(PathSensitivity.NONE)
    abstract val jar: RegularFileProperty

    @get:Input
    abstract val platform: Property<String>

    @get:OutputDirectory
    abstract val output: DirectoryProperty

    @TaskAction
    fun write() {
        val directory = output.get().asFile
        files.delete { delete(directory) }
        directory.mkdirs()
        ZipFile(jar.get().asFile).use { zip ->
            zip.entries().asSequence().filter { PlatformJars.isEmbedded(it.name) }.forEach { entry ->
                val target = directory.resolve(entry.name)
                target.parentFile.mkdirs()
                zip.getInputStream(entry).use { cutDown(ZipInputStream(it), target) }
            }
        }
    }

    private fun cutDown(source: ZipInputStream, target: File) {
        ZipOutputStream(target.outputStream().buffered()).use { out ->
            generateSequence { source.nextEntry }.filterNot { PlatformJars.isForeign(it.name, platform.get()) }.forEach { entry ->
                out.putNextEntry(ZipEntry(entry.name).apply { time = entry.time })
                source.copyTo(out)
                out.closeEntry()
            }
        }
    }
}
