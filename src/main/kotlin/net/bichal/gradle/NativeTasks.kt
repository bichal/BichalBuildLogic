package net.bichal.gradle

import org.gradle.api.GradleException
import org.gradle.api.Project
import org.gradle.api.Task
import org.gradle.api.tasks.SourceSetContainer
import org.gradle.api.tasks.Sync
import org.gradle.api.tasks.TaskProvider
import org.gradle.api.tasks.bundling.Zip
import org.gradle.api.tasks.testing.Test
import java.io.File

/**
 * The tasks of `[natives.<name>]` ([NativeLibrarySpec]).
 *
 * On the root project, once whatever the number of Minecraft versions (a library does not vary with them):
 *
 * - `buildNative<Name>`: the CMake build for this machine, into `natives/<os>/<arch>/<file>`; `buildNatives`: all of them.
 * - `nativeHeaders<Name>`: a zip of the public headers, for a `native-headers` publication artifact.
 * - `verifyJniSymbols<Name>`: what the library exports against the native methods Java declares ([VerifyJniSymbolsTask]),
 *   part of every version's `check`.
 *
 * On each version: `checkNatives` and `collectNatives` ([collect]), which stage the libraries into the jar (and
 * so into the tests' class path).
 *
 * `-Pbichal.native.build=true` builds the libraries of this machine first; without it, `natives/` is used as it is.
 */
object NativeTasks {

    fun register(project: Project, props: ModBuildProperties) {
        val specs = props.natives.values
        if (specs.isEmpty()) return
        collect(project, props, specs)

        val root = project.rootProject
        val strict = flag(project, props, "strict").toBoolean()
        val buildFirst = project.providers.gradleProperty("bichal.native.build").map { it.toBoolean() }.getOrElse(false)
        val builds = specs.filter { it.cmakeDir != null }.associateWith { build(root, it) }
        once(root, "buildNatives") {
            root.tasks.register(it) {
                group = "bichal"
                description = "Builds every CMake-backed [natives.*] library for the host platform."
                dependsOn(builds.values)
            }
        }
        for (reader in listOf("checkNatives", "collectNatives")) {
            project.tasks.named(reader) { if (buildFirst) dependsOn(builds.values) else mustRunAfter(builds.values) }
        }

        specs.filter { it.headersDir != null }.forEach { headers(root, props, it) }
        val checks = specs.filter { it.jniClasses != null }.map { spec ->
            verify(root, props, spec, strict).also { check ->
                builds[spec]?.let { build -> check.configure { if (buildFirst) dependsOn(build) else mustRunAfter(build) } }
            }
        }
        project.tasks.named("check") { dependsOn(checks) }
    }

    /** The task [name] of the root project, made by the first version that asks for it. */
    private fun once(root: Project, name: String, register: (String) -> TaskProvider<out Task>): TaskProvider<out Task> =
        if (root.tasks.names.contains(name)) root.tasks.named(name) else register(name)

    private fun build(root: Project, spec: NativeLibrarySpec): TaskProvider<out Task> =
        once(root, "buildNative${spec.taskSuffix}") { name ->
            val host = NativePlatform.host()
            val properties = root.providers
            root.tasks.register(name, CMakeBuildTask::class.java) {
                group = "bichal"
                description = "Builds native library '${spec.name}' (${spec.cmakeDir}) for ${host.classifier} with CMake."
                sourceDir.set(root.layout.projectDirectory.dir(spec.cmakeDir!!))
                target.set(spec.name)
                platform.set(host.classifier)
                for (variable in CMakeBuildTask.COMPILER_VARIABLES) {
                    compiler.put(variable, properties.environmentVariable(variable).orElse(""))
                }
                buildType.set(properties.gradleProperty("bichal.native.buildType").orElse("Release"))
                cmakeArgs.set(properties.gradleProperty("bichal.native.cmakeArgs")
                    .map { it.split(' ').filter(String::isNotBlank) }.orElse(emptyList()))
                runTests.set(properties.gradleProperty("bichal.native.test").map { it.toBoolean() }.orElse(true))
                buildDir.set(root.layout.buildDirectory.dir("native/${spec.name}/${host.classifier}"))
                outputLibrary.set(root.layout.projectDirectory.file("natives/${host.sourcePath}/${spec.fileName(host)}"))
            }
        }

    private fun headers(root: Project, props: ModBuildProperties, spec: NativeLibrarySpec) {
        once(root, "nativeHeaders${spec.taskSuffix}") { name ->
            root.tasks.register(name, Zip::class.java) {
                group = "bichal"
                description = "Packages the public headers of native library '${spec.name}'."
                from(root.layout.projectDirectory.dir(spec.headersDir!!))
                archiveBaseName.set("${props.modId}-${spec.name}")
                archiveVersion.set(props.modVersion)
                archiveClassifier.set("native-headers")
                destinationDirectory.set(root.layout.buildDirectory.dir("native/headers"))
            }
        }
    }

    private fun verify(root: Project, props: ModBuildProperties, spec: NativeLibrarySpec, strict: Boolean): TaskProvider<out Task> =
        once(root, "verifyJniSymbols${spec.taskSuffix}") { name ->
            root.tasks.register(name, VerifyJniSymbolsTask::class.java) {
                group = "verification"
                description = "Checks the Java_* symbols of '${spec.name}' against the native methods of ${spec.jniClasses}."
                libraryGlob.set("*${spec.name}*")
                classGlob.set(spec.jniClasses)
                requireLibraries.set(strict)
                nativesDir.set(root.layout.projectDirectory.dir("natives"))
                libraries.from(root.fileTree("natives") { include("**/*${spec.name}*") })
                sourceDirs.set((listOf("main") + props.jvmModules.keys).map { root.file("src/$it/java").path })
                sources.from(sourceDirs.map { dirs -> dirs.map { dir -> root.fileTree(dir) { include("**/*.java") } } })
                receipt.set(root.layout.buildDirectory.file("bichal/$name.txt"))
            }
        }

    private fun flag(project: Project, props: ModBuildProperties, name: String): String? =
        project.providers.gradleProperty("bichal.native.$name")
            .orElse(project.providers.gradleProperty("${props.modId}.native.$name")).orNull

    /**
     * `collectNatives`: copies `natives/<os>/<arch>/<file>` of every
     * `[natives.<name>]` platform into the jar as `natives/<os>-<arch>/<file>`
     * (`jar_name_<os>` renames it there).
     *
     * `-Pbichal.native.mode=fat|auto|off` (every platform, host only, none),
     * `-Pbichal.native.target=<os>-<arch>` (one platform) and
     * `-Pbichal.native.strict=true` (CI: every selected platform of every
     * library must be present, and tests that need one fail instead of skipping:
     * they get `REQUIRE_LIBRARIES=1`). `-P<mod id>.native.*` works too. A missing
     * `required` library only warns, except for the host platform under
     * `buildAndCollect`, which can always be built locally.
     *
     * `checkNatives` looks for them, in a task of its own: with nothing at all to
     * copy, Gradle skips `collectNatives` and any action of it.
     */
    private fun collect(project: Project, props: ModBuildProperties, specs: Collection<NativeLibrarySpec>) {
        fun flag(name: String): String? = flag(project, props, name)
        val collecting = project.gradle.startParameter.taskNames.any { it.endsWith("buildAndCollect") }
        val mode = if (collecting) "fat" else flag("mode") ?: "fat"
        val target = flag("target")?.takeIf { it.isNotBlank() }?.let(::normalizeTarget)
        val strict = flag("strict").toBoolean()
        val host = NativePlatform.host()
        val sourceRoot = project.rootDir.resolve("natives")
        val outDir = project.layout.buildDirectory.dir("generated/natives")

        fun selected(platform: NativePlatform): Boolean = when {
            target != null -> platform.classifier == target
            mode == "off" -> false
            mode == "auto" -> platform == host
            else -> true
        }

        fun source(spec: NativeLibrarySpec, platform: NativePlatform): File =
            sourceRoot.resolve(platform.sourcePath).resolve(spec.fileName(platform))

        val wanted = specs.flatMap { spec -> spec.platforms.filter(::selected).map { spec to it } }

        // Files are looked for when the task runs, not when it is configured: the host's
        // may be built by buildNative<Name> in this same run (-Pbichal.native.build).
        val check = project.tasks.register("checkNatives") {
            group = "bichal"
            description = "Reports the declared native libraries that natives/<os>/<arch>/ lacks."
            val expected = wanted.map { (spec, platform) ->
                val hostRequired = spec.required && collecting && platform == host
                ExpectedNative(source(spec, platform), "${spec.name} for ${platform.classifier} (natives/${platform.sourcePath}/${spec.fileName(platform)})",
                    strict || hostRequired, strict || spec.required)
            }
            doLast {
                val missing = expected.filter { it.report && !it.file.exists() }
                if (missing.isNotEmpty()) {
                    val message = "[bichal] Missing native libraries: ${missing.joinToString { it.label }}. Build them " +
                            "(buildNatives, or CI) first; without them those platforms use the mod's Java fallback."
                    if (missing.any { it.fatal }) throw GradleException(message) else logger.warn(message)
                }
            }
        }

        // Sync, so that a library no longer selected or declared does not stay in the jar.
        val collect = project.tasks.register("collectNatives", Sync::class.java) {
            group = "bichal"
            description = "Stages natives/<os>/<arch>/ into the jar as natives/<os>-<arch>/."
            dependsOn(check)
            for ((spec, platform) in wanted) {
                from(source(spec, platform)) {
                    into("natives/${platform.classifier}")
                    spec.jarName(platform)?.let { name -> rename { name } }
                }
            }
            into(outDir)
        }

        project.extensions.getByType(SourceSetContainer::class.java).named("main") {
            resources.srcDir(outDir)
        }
        project.tasks.named("processResources") { dependsOn(collect) }
        project.tasks.withType(Test::class.java).configureEach {
            // What the test JVM picks at run time and Gradle cannot see: the variant of the kernel for this CPU.
            inputs.property("hostCpu", project.providers.of(HostCpu::class.java) {})
            if (strict) environment(REQUIRE_LIBRARIES, "1")
        }
    }

    /** Set to 1 where a native library must be there: the mods' tests and verify-jni-symbols.sh fail without it. */
    const val REQUIRE_LIBRARIES = "REQUIRE_LIBRARIES"

    /** A native library checkNatives looks for. */
    private data class ExpectedNative(val file: File, val label: String, val fatal: Boolean, val report: Boolean) :
        java.io.Serializable

    /** Accepts `linux-x86_64`, `linux_x86_64` and Rust-style triples (`x86_64-pc-windows-msvc`). */
    private fun normalizeTarget(raw: String): String = when {
        raw.contains("pc-windows") -> if (raw.startsWith("aarch64")) "windows-aarch64" else "windows-x86_64"
        raw.contains("apple-darwin") -> if (raw.startsWith("aarch64")) "macos-aarch64" else "macos-x86_64"
        raw.contains("linux") && raw.contains("-unknown-") -> "linux-${raw.substringBefore('-')}"
        else -> raw.replace('_', '-').replace("x86-64", "x86_64")
    }
}
