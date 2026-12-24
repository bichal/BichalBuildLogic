import net.bichal.gradle.BichalModExtension
import net.neoforged.moddevgradle.dsl.NeoForgeExtension

plugins {
    id("bichal.neoforge-mod")
}

val modProps = extensions.getByType(BichalModExtension::class.java).props

version = "${modProps.modVersion}-example+${modProps.currentVersion}"
base.archivesName.set("${modProps.modId}-example")
group = "${modProps.modGroup}.example"

dependencies {
    // NOTE: project(":") resolves to the Stonecutter controller root
    compileOnly(project(":${modProps.currentVersion}"))
    runtimeOnly(project(":${modProps.currentVersion}"))
}

extensions.configure<NeoForgeExtension> {
    mods {
        create(modProps.modId) {
            val mod = project(":${modProps.currentVersion}").sourceSets
            sourceSet(mod.main.get())
            // Its [jvm.modules.*] too, as in its own runs: without them it would run its fallbacks.
            modProps.jvmModules.values.filter { it.addToRuntime }.forEach { module -> mod.findByName(module.name)?.let { sourceSet(it) } }
        }
        create("${modProps.modId}_example") {
            sourceSet(sourceSets.main.get())
        }
    }
}
