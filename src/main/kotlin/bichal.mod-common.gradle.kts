import net.bichal.gradle.BichalModExtension
import net.bichal.gradle.JvmModulePreprocessor
import net.bichal.gradle.ModBuildProperties
import net.bichal.gradle.ModPackaging
import net.bichal.gradle.NativeTasks
import net.bichal.gradle.PlatformJars
import net.bichal.gradle.PreprocessJvmModuleTask
import net.bichal.gradle.RequiredMods
import net.bichal.gradle.TomlBlockReader
import org.gradle.process.CommandLineArgumentProvider
import dev.kikugie.stonecutter.build.StonecutterBuildExtension

// Everything a mod build shares whatever its loader: the mod properties
// (bichalMod extension), Java toolchain, [jvm.modules.*] source sets, tests,
// packaging (ModPackaging, PlatformJars) and [natives.*] (NativeTasks).
// Applied by bichal.neoforge-mod and bichal.fabric-mod after their loader's
// Gradle plugin, which provides the `java` plugin and Minecraft.

plugins {
    java
}

val hasStonecutterExtension =
    project.extensions.findByType(StonecutterBuildExtension::class.java) != null

val modProps = if (hasStonecutterExtension) {
    ModBuildProperties.from(project)
} else {
    val tomlFile = rootProject.file("stonecutter.properties.toml")
    val activeVersion = TomlBlockReader.find(TomlBlockReader.parse(tomlFile), "stonecutter")?.entries?.get("vcs_version")
        ?: error("Could not read 'vcs_version' from '${tomlFile.path}' to resolve :example's active sibling node.")

    project.evaluationDependsOn(":$activeVersion")
    project(":$activeVersion").extensions.getByType(BichalModExtension::class.java).props
}

extensions.create("bichalMod", BichalModExtension::class.java, modProps)

version = "${modProps.modVersion}+${modProps.currentVersion}"
base.archivesName.set(modProps.modId)
group = modProps.modGroup

repositories {
    mavenCentral()
    maven("https://api.modrinth.com/maven") {
        name = "Modrinth"
        content { includeGroup("maven.modrinth") }
    }
}

java {
    withSourcesJar()
    targetCompatibility = modProps.requiredJava
    sourceCompatibility = modProps.requiredJava

    toolchain {
        vendor.set(JvmVendorSpec.AZUL)
        languageVersion.set(JavaLanguageVersion.of(modProps.requiredJava.majorVersion))
    }
}

val mainSourceSet = sourceSets.main.get()

for ((name, module) in modProps.jvmModules) {
    val javaMajor = modProps.requiredJava.majorVersion
    val baseSrcDir = rootDir.resolve("src/$name/java")

    if (!baseSrcDir.exists()) {
        logger.warn(
            "[bichal] [jvm.modules.$name] is declared in stonecutter.properties.toml " +
                    "but 'src/$name/java' does not exist for $path. Create it (even empty) to silence " +
                    "this warning, or remove the table if unused."
        )
        continue
    }

    // Preprocessed once per distinct javaMajor under the ROOT build dir (not
    // this subproject's), so every Stonecutter version subproject that
    // resolves to the same JDK (e.g. every 1.21.x on Java 21) shares one
    // task instance and one output directory -- Gradle's up-to-date check
    // then skips re-running this for the 2nd..Nth subproject on that JDK.
    val preprocessTaskName = "preprocessJvmModule${name.replaceFirstChar { it.uppercase() }}Java$javaMajor"
    val generatedDir = rootProject.layout.buildDirectory.dir("generated/bichalJvmModules/java$javaMajor/$name")
    val generatedDirFile = generatedDir.get().asFile

    // Also run the preprocessor synchronously right now, during Gradle's
    // configuration phase -- not only later as a task action. IDEs (IntelliJ's
    // Gradle sync in particular) build their "this folder has real, indexable
    // .java files with completion" model from what's on disk on the
    // filesystem *at sync time*, before any compile task ever runs. Without
    // this eager pass, `generatedDir` is empty (or missing) right after a
    // fresh clone/clean, so the IDE has nothing to index and shows the
    // sourceSet as a plain "Java" folder instead of proper sources with
    // autocomplete. This eager run is cheap (a handful of small .java files,
    // pure text processing, no compilation) and idempotent; the real
    // `PreprocessJvmModuleTask` below still re-runs it on every build via
    // normal Gradle up-to-date checking, so behaviour at build time is
    // unchanged -- this is purely to make the IDE's initial snapshot correct.
    if (!rootProject.tasks.names.contains(preprocessTaskName)) {
        JvmModulePreprocessor.processDirectory(baseSrcDir, generatedDirFile, javaMajor.toInt())
    }

    val preprocessTask = rootProject.tasks.run {
        if (names.contains(preprocessTaskName)) {
            named<PreprocessJvmModuleTask>(preprocessTaskName)
        } else {
            register<PreprocessJvmModuleTask>(preprocessTaskName) {
                group = "bichal"
                description = "Preprocesses src/$name/java for Java $javaMajor (//? blocks)."
                sourceDir.set(baseSrcDir)
                this.javaMajor.set(javaMajor.toInt())
                outputDir.set(generatedDir)
            }
        }
    }

    val moduleSourceSet = sourceSets.create(name) {
        java.setSrcDirs(listOf(preprocessTask.flatMap { it.outputDir }))
        resources.setSrcDirs(listOf(rootDir.resolve("src/$name/resources")))
    }

    configurations {
        named(moduleSourceSet.implementationConfigurationName) {
            extendsFrom(configurations["implementation"], configurations["compileOnly"])
        }
        named(moduleSourceSet.runtimeOnlyConfigurationName) {
            extendsFrom(configurations["runtimeOnly"])
        }
        named(moduleSourceSet.compileClasspathConfigurationName) {
            extendsFrom(configurations["compileClasspath"])
        }
        named(moduleSourceSet.runtimeClasspathConfigurationName) {
            extendsFrom(configurations["runtimeClasspath"])
        }
    }

    tasks.named<JavaCompile>(moduleSourceSet.compileJavaTaskName) {
        options.compilerArgs.addAll(module.javaCompilerArgs())
        if (module.enablePreview) options.compilerArgs.add("-Xlint:-preview")
    }

    dependencies {
        add(moduleSourceSet.compileOnlyConfigurationName, mainSourceSet.output)
        testImplementation(moduleSourceSet.output)
    }

    tasks.named<Jar>("jar") { from(moduleSourceSet.output) }
    tasks.named<Jar>("sourcesJar") { from(moduleSourceSet.allSource) }
}

tasks.named<JavaCompile>("compileTestJava") {
    options.compilerArgs.add("-Xlint:deprecation")
    options.compilerArgs.addAll(modProps.jvmModules.values.flatMap { it.javaCompilerArgs() }.distinct())
}

// Code built with --add-modules=jdk.incubator.* uses the incubator on purpose:
// drop javac's "using incubating module(s)" note. The lint key exists on the
// JDK 25 compiler, not on 21's, so it is added only there.
tasks.withType<JavaCompile>().configureEach {
    val compiler = javaCompiler
    val args = options.compilerArgs
    options.compilerArgumentProviders.add(CommandLineArgumentProvider {
        val incubator = args.any { "jdk.incubator" in it }
        if (incubator && compiler.get().metadata.languageVersion.asInt() >= 25) listOf("-Xlint:-incubating")
        else emptyList()
    })
}

// What CI builds is what players get: without the names of local variables, which only a debugger shows and which are a
// tenth of the classes. Source files and line numbers stay, for crash reports.
if (providers.environmentVariable("CI").isPresent) {
    tasks.withType<JavaCompile>().configureEach { options.debugOptions.debugLevel = "source,lines" }
}

tasks.withType<Test>().configureEach {
    useJUnitPlatform()
    jvmArgs(modProps.jvmModules.values.flatMap { it.javaCompilerArgs() }.distinct())
    // Tests run on the class path: let it call restricted methods (FFM lookups,
    // System.load of the natives) without the JVM's warning, and on Java 23+ let
    // the sun.misc.Unsafe fallback backends be tested without its deprecation
    // warning (the flag does not exist before 23).
    jvmArgs("--enable-native-access=ALL-UNNAMED")
    val launcher = javaLauncher
    jvmArgumentProviders.add(CommandLineArgumentProvider {
        if (launcher.get().metadata.languageVersion.asInt() >= 23) listOf("--sun-misc-unsafe-memory-access=allow")
        else emptyList()
    })
    // LWJGL unpacks its libraries to a folder all processes of a user share. When the tests of two loaders start at once,
    // one can load a library the other is still writing, and the JVM dies. As an argument it is no input of the task: the
    // path differs from one checkout to the next.
    val natives = temporaryDir.resolve("lwjgl")
    jvmArgumentProviders.add(CommandLineArgumentProvider { listOf("-Dorg.lwjgl.system.SharedLibraryExtractPath=$natives") })
}

dependencies {
    testImplementation(platform("org.junit:junit-bom:${modProps.junitVersion}"))

    testImplementation("org.junit.jupiter:junit-jupiter-api")
    testRuntimeOnly("org.junit.jupiter:junit-jupiter-engine")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

// Packaging every mod shares (see ModPackaging): [depends_on.*] dependencies,
// neoforge.mods.toml / mixin expansion, the window for missing ones (RequiredMods),
// legal files in every jar, natives,
// buildAndCollect and the per-system jars of [publish] platforms.
val mergedTables = TomlBlockReader.parse(rootProject.file("stonecutter.properties.toml"))
if (hasStonecutterExtension) {
    ModPackaging.dependencies(project, modProps, mergedTables)
    ModPackaging.modMenu(project, modProps, mergedTables)
    ModPackaging.resources(project, modProps, mergedTables)
    RequiredMods.register(project, modProps, mergedTables)
    ModPackaging.jars(project, modProps)
    NativeTasks.register(project, modProps)
    PlatformJars.register(project, modProps.publishPlatforms)

    tasks.named("compileJava") { dependsOn("stonecutterGenerate") }
    tasks.named("compileTestJava") { dependsOn("stonecutterGenerateTest") }
} else {
    // An example mod has the versions and the license of its mod.
    ModPackaging.metadata(project, project(":${modProps.currentVersion}"), modProps, mergedTables)
}

configurations {
    named("testCompileClasspath") { extendsFrom(configurations["compileClasspath"]) }
    named("testRuntimeClasspath") { extendsFrom(configurations["runtimeClasspath"]) }
}
