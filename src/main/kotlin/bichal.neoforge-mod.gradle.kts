import net.bichal.gradle.BichalModExtension
import net.bichal.gradle.ModDevBuild

// A NeoForge mod node (ModDevGradle). The loader-independent part of the
// build is bichal.mod-common.

plugins {
    id("net.neoforged.moddev")
    java
    id("bichal.mod-common")
}

neoForge {
    version = extensions.getByType(BichalModExtension::class.java).props.neoVersion
    ModDevBuild.configure(project, this)
}
