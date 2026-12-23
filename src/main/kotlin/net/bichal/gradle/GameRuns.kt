package net.bichal.gradle

import net.neoforged.moddevgradle.dsl.NeoForgeExtension
import org.gradle.api.Project
import org.gradle.api.tasks.SourceSetContainer

/**
 * The `client` and `server` runs of a NeoForge build, in `versions/<version>/<directory>`:
 *
 * ```kotlin
 * pluginManager.withPlugin("net.neoforged.moddev") {
 *     configure<NeoForgeExtension> { gameRuns(project) }
 * }
 * ```
 *
 * Any other run of the mod starts from the same directory and sources, and may set its own.
 */
fun NeoForgeExtension.gameRuns(project: Project, directory: String = "run") {
    val props = project.extensions.getByType(BichalModExtension::class.java).props
    val gameDirectory = project.rootProject.file("versions/${props.currentVersion}/$directory").apply { mkdirs() }
    val main = project.extensions.getByType(SourceSetContainer::class.java).named("main")
    runs.configureEach {
        sourceSet.set(main)
        this.gameDirectory.set(gameDirectory)
    }
    runs.register("client") {
        client()
        systemProperty("neoforge.enabledGameTestNamespaces", props.modId)
    }
    runs.register("server") {
        server()
        programArgument("--nogui")
        systemProperty("neoforge.enabledGameTestNamespaces", props.modId)
    }
}
