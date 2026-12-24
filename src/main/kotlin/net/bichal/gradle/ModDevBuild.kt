package net.bichal.gradle

import dev.kikugie.stonecutter.build.StonecutterBuildExtension
import net.neoforged.moddevgradle.dsl.ModDevExtension
import org.gradle.api.Project
import org.gradle.api.provider.Provider
import org.gradle.api.tasks.SourceSetContainer
import java.util.Properties
import java.util.zip.ZipFile

/**
 * What the builds of `bichal.neoforge-mod` and `bichal.forge-mod` have in common: ModDevGradle has a plugin for each
 * loader, with the same [ModDevExtension] in both.
 */
object ModDevBuild {

    fun configure(project: Project, extension: ModDevExtension) {
        val props = project.extensions.getByType(BichalModExtension::class.java).props
        project.pluginManager.apply(NeoForgeMutexPlugin::class.java)
        project.repositories.maven {
            name = "NeoForged"
            setUrl("https://maven.neoforged.net/releases/")
        }
        if (props.parchmentVersion.isNotBlank()) {
            extension.parchment {
                mappingsVersion.set(props.parchmentVersion)
                minecraftVersion.set(props.mcVersion)
            }
        }
        // An example mod has no node of its own, and declares what it runs with.
        if (project.extensions.findByType(StonecutterBuildExtension::class.java) != null) {
            // Here and not in afterEvaluate: the extension is finalised by then.
            val sourceSets = project.extensions.getByType(SourceSetContainer::class.java)
            extension.mods.register(props.modId) {
                sourceSet(sourceSets.getByName("main"))
                for (module in props.jvmModules.values.filter { it.addToRuntime }) {
                    sourceSets.findByName(module.name)?.let { sourceSet(it) }
                }
            }
            project.tasks.named("createMinecraftArtifacts") { dependsOn("stonecutterGenerate") }
        }
        project.afterEvaluate {
            val own = withoutNativeAccess(props.jvmModules.values.filter { it.addToRuntime }.flatMap { it.jvmRunArgs() })
            val propagated = propagatedJvmArgs(project).map(::withoutNativeAccess)
            extension.runs.configureEach {
                own.forEach { jvmArgument(it) }
                jvmArguments.addAll(propagated)
            }
        }
    }

    /**
     * Drops --enable-native-access from NeoForge run arguments. FML loads every mod
     * as a named module in its own module layer. On Java 21, once the flag is on
     * the command line, restricted FFM calls from any module it does not list throw
     * IllegalCallerException, and no value can list a mod (the JVM only matches
     * boot-layer modules), so it switched Celeris's native physics and zstd off.
     * On Java 22+ it only covers class-path code, which a mod is not.
     */
    private fun withoutNativeAccess(args: List<String>): List<String> =
        args.filterNot { it.startsWith("--enable-native-access") }

    /**
     * A dependency's runtime-requirements file: under META-INF/, or at the jar root
     * where Celeris 0.2.0 - 0.2.2 put it.
     */
    private fun isRuntimeRequirements(entryName: String): Boolean =
        entryName.endsWith("-runtime-requirements.properties") &&
                (entryName.startsWith("META-INF/") || '/' !in entryName)

    private fun propagatedJvmArgs(project: Project): Provider<List<String>> {
        val runtimeClasspath = project.configurations.findByName("runtimeClasspath")
            ?: return project.provider { emptyList() }

        return project.provider {
            val seen = linkedSetOf<String>()
            val files = runCatching {
                runtimeClasspath.incoming.artifactView { lenient(true) }.files.files
            }.getOrElse { emptySet() }

            for (file in files.filter { it.name.endsWith(".jar") }) {
                runCatching {
                    ZipFile(file).use { zip ->
                        for (entry in zip.entries().asSequence().filter { isRuntimeRequirements(it.name) }) {
                            val requirements = Properties().apply { zip.getInputStream(entry).use { load(it) } }
                            seen += requirements.getProperty("jvm.args").orEmpty().split(Regex("\\s+")).filter { it.isNotBlank() }
                        }
                    }
                }.onFailure {
                    project.logger.warn("[bichal] Failed reading runtime-requirements metadata from ${file.name}: ${it.message}")
                }
            }
            seen.toList()
        }
    }
}
