package net.bichal.gradle

import org.gradle.api.DefaultTask
import org.gradle.api.GradleException
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.file.RegularFileProperty
import org.gradle.api.provider.ListProperty
import org.gradle.api.provider.MapProperty
import org.gradle.api.provider.Property
import org.gradle.api.tasks.*
import org.gradle.process.ExecOperations
import java.io.File
import javax.inject.Inject

/**
 * Configures, builds and (optionally) tests a CMake project for the host
 * platform, then copies the resulting shared library to [outputLibrary]
 * (`natives/<os>/<arch>/<file>` in the mod, where `collectNatives` picks it
 * up). Cross-platform binaries come from CI runners of each OS, not from here.
 *
 * Cacheable: the output depends only on the CMake sources and arguments, the
 * platform it is built on and the compiler the environment picks, so an unchanged
 * native tree is never recompiled, locally or in CI. The library's path is not part of
 * a build cache key, so the platform has to be an input: without it an x86-64 build
 * would be handed to an ARM machine that shares the cache.
 */
@CacheableTask
abstract class CMakeBuildTask @Inject constructor(
    private val execOperations: ExecOperations,
) : DefaultTask() {

    @get:InputDirectory
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val sourceDir: DirectoryProperty

    @get:Input
    abstract val target: Property<String>

    /** `<os>-<arch>` of this machine. */
    @get:Input
    abstract val platform: Property<String>

    /** The [COMPILER_VARIABLES], empty when not set. */
    @get:Input
    abstract val compiler: MapProperty<String, String>

    @get:Input
    abstract val buildType: Property<String>

    @get:Input
    abstract val cmakeArgs: ListProperty<String>

    /** Run `ctest` after building (the project's own native tests). */
    @get:Input
    abstract val runTests: Property<Boolean>

    @get:Internal
    abstract val buildDir: DirectoryProperty

    @get:OutputFile
    abstract val outputLibrary: RegularFileProperty

    @TaskAction
    fun build() {
        val build = buildDir.get().asFile
        val cmake = findOnPath("cmake")
            ?: throw GradleException(
                "cmake not found on PATH: install CMake >= 3.16 and a C++20 compiler to build " +
                        "${target.get()}, or build without -Pbichal.native.build."
            )
        execOperations.exec {
            commandLine(listOf(cmake, "-S", sourceDir.get().asFile.absolutePath, "-B", build.absolutePath,
                "-DCMAKE_BUILD_TYPE=${buildType.get()}") + cmakeArgs.get())
        }
        execOperations.exec {
            commandLine(cmake, "--build", build.absolutePath, "--config", buildType.get(), "--parallel")
        }
        if (runTests.get()) {
            val ctest = findOnPath("ctest") ?: throw GradleException(
                "ctest not found on PATH: it comes with CMake and runs the tests of ${target.get()} " +
                        "(-Pbichal.native.test=false builds without them)."
            )
            execOperations.exec {
                commandLine(ctest, "--test-dir", build.absolutePath, "-C", buildType.get(), "--output-on-failure")
            }
        }
        val out = outputLibrary.get().asFile
        val built = builtLibrary(build, out.name, buildType.get())
        out.parentFile.mkdirs()
        built.copyTo(out, overwrite = true)
        logger.lifecycle("[bichal.natives] ${target.get()} -> ${out.path}")
    }

    companion object {
        /** Environment variables CMake takes the compiler and its flags from. */
        val COMPILER_VARIABLES = listOf("CC", "CXX", "CFLAGS", "CXXFLAGS", "LDFLAGS", "CMAKE_GENERATOR", "CMAKE_TOOLCHAIN_FILE")

        /**
         * The [fileName] built for [buildType] under [build]. Multi-configuration generators (Visual Studio,
         * Xcode) put each configuration in a directory of its own, and one from an earlier build may still be there.
         */
        internal fun builtLibrary(build: File, fileName: String, buildType: String): File {
            val found = build.walkTopDown().filter { it.isFile && it.name == fileName }.toList()
            val candidates = found.filter { file -> file.relativeTo(build).invariantSeparatorsPath.split('/').contains(buildType) }
                .ifEmpty { found }
            return candidates.singleOrNull() ?: throw GradleException(
                if (candidates.isEmpty()) "the CMake build made no $fileName under $build"
                else "the CMake build made more than one $fileName: $candidates. Delete $build and build again."
            )
        }
    }

    private fun findOnPath(exe: String): String? {
        val names = if (System.getProperty("os.name").lowercase().contains("win")) listOf("$exe.exe", exe) else listOf(exe)
        return System.getenv("PATH").orEmpty().split(File.pathSeparator)
            .flatMap { dir -> names.map { File(dir, it) } }
            .firstOrNull { it.isFile && it.canExecute() }
            ?.absolutePath
    }
}
