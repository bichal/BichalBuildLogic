import net.bichal.gradle.BichalModExtension
import net.bichal.gradle.ModDevBuild

// A node of Minecraft 1.20.1 or older: Forge, which NeoForge was still the same as and runs the mods of
// (ModDevGradle's plugin for it). The game has its own names at runtime (SRG): reobfJar turns the jar into
// them, and a refmap the mixins. The loader-independent part of the build is bichal.mod-common.

plugins {
    id("net.neoforged.moddev.legacyforge")
    java
    id("bichal.mod-common")
}

val modProps = extensions.getByType(BichalModExtension::class.java).props

legacyForge {
    enable {
        forgeVersion = modProps.neoVersion
        // By default the game is not compiled again in CI. The jar then has Forge's signature, which does not fit its
        // classes any more, so that no test can load them, and parameters all named "o", which javac takes for a clash.
        isDisableRecompilation = false
    }
    ModDevBuild.configure(project, this)
}

// Forge learns of mixin configurations from the jar's manifest, and the development runs from their arguments.
val mixinConfigs = rootDir.resolve("src/main/resources").list { _, name -> name.endsWith(".mixins.json") }.orEmpty().sorted()
if (mixinConfigs.isNotEmpty()) {
    dependencies { annotationProcessor("org.spongepowered:mixin:0.8.5:processor") }
    mixin {
        add(sourceSets.main.get(), modProps.refmap)
        mixinConfigs.forEach { config(it) }
    }
    tasks.jar { manifest.attributes("MixinConfigs" to mixinConfigs.joinToString(",")) }
}
