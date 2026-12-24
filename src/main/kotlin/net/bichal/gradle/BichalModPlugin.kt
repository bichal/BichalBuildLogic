package net.bichal.gradle

import dev.kikugie.stonecutter.build.StonecutterBuildExtension
import org.gradle.api.Plugin
import org.gradle.api.Project

/**
 * `plugins { id("bichal.mod") }`: the build plugin of a mod built for more than
 * one loader. Each Stonecutter node applies the plugin of its loader:
 * bichal.fabric-mod on `<version>-fabric` nodes; on the others bichal.neoforge-mod,
 * or bichal.forge-mod up to Minecraft 1.20.1.
 */
class BichalModPlugin : Plugin<Project> {
    override fun apply(project: Project) {
        val current = project.extensions.getByType(StonecutterBuildExtension::class.java).current
        project.pluginManager.apply(when {
            current.project.endsWith("-${BichalSettingsPlugin.FABRIC}") -> "bichal.fabric-mod"
            current.parsed < ModBuildProperties.FIRST_NEOFORGE -> "bichal.forge-mod"
            else -> "bichal.neoforge-mod"
        })
    }
}
