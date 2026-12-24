plugins {
    `kotlin-dsl`
    `maven-publish`
}

// Only the published plugin has coordinates that matter (.github/workflows/publish.yml): a mod
// with this repository next to it (includeBuild) gets the plugins from source.
group = "org.bichal.bichal"
version = providers.gradleProperty("bichalBuildLogicVersion").getOrElse("0.0.0-local")

repositories {
    // Each group from the repository that has it: asking the others is slow, and one that does
    // not answer would fail the build.
    fun only(name: String, url: String, vararg groups: String) = exclusiveContent {
        forRepository { maven(url) { this.name = name } }
        filter { groups.forEach { includeGroupAndSubgroups(it) } }
    }
    only("KikuGie", "https://maven.kikugie.dev/releases", "dev.kikugie")
    only("NeoForged", "https://maven.neoforged.net/releases/", "net.neoforged")
    only("Fabric", "https://maven.fabricmc.net/", "net.fabricmc")
    mavenCentral()
    gradlePluginPortal()
}

// Versions come from gradle/libs.versions.toml (the `libs` accessors below), not from
// strings repeated here or parsed out of a TOML file by hand.
dependencies {
    implementation(libs.stonecutter.plugin)
    implementation(libs.moddev.plugin)
    implementation(libs.loom.plugin)
    implementation(libs.foojay.plugin)

    testImplementation(platform(libs.junit.bom))
    testImplementation(libs.junit.jupiter)
    testRuntimeOnly(libs.junit.platform.launcher)
}

tasks.test {
    useJUnitPlatform()
}

// The JNI symbol check runs from the plugin (VerifyJniSymbolsTask).
tasks.processResources {
    from("tools/verify-jni-symbols.sh") { into("net/bichal/gradle") }
    from("src/required-mods") { into("net/bichal/gradle/required-mods") }
}

// The window that RequiredMods.kt puts in the mods: here, only what needs no game is compiled, and tested.
sourceSets.test {
    java.srcDir("src/required-mods/common")
    java.include("**/Download.java", "**/RequiredMod.java")
}

// Class-based plugins. bichal.settings is a settings plugin: a mod's
// settings.gradle.kts applies it after includeBuild(<this checkout>),
// which puts this build (and Stonecutter, ModDevGradle, Foojay) on the settings
// classpath shared by every project of the mod.
gradlePlugin {
    plugins {
        register("bichalSettings") {
            id = "bichal.settings"
            implementationClass = "net.bichal.gradle.BichalSettingsPlugin"
        }
        register("bichalMod") {
            id = "bichal.mod"
            implementationClass = "net.bichal.gradle.BichalModPlugin"
        }
        register("bichalStonecutter") {
            id = "bichal.stonecutter"
            implementationClass = "net.bichal.gradle.BichalStonecutterPlugin"
        }
    }
}

// `kotlin-dsl` auto-registers every `src/main/kotlin/*.gradle.kts` precompiled script
// plugin (bichal.neoforge-mod, bichal.fabric-mod, ...) as a real Gradle plugin,
// markers included -- `maven-publish` just needs a `publishing {}` block to know where
// to put them. Publishing goes to a plain directory, not a real Maven server: CI copies
// that directory's contents onto the `gh-pages` branch (see
// .github/workflows/publish.yml) so consumers hit a static, unauthenticated URL.
publishing {
    repositories {
        maven {
            name = "GitHubPagesStaging"
            url = uri(layout.buildDirectory.dir("publish-repo"))
        }
    }
}
