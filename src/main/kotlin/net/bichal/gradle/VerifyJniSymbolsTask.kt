package net.bichal.gradle

import org.gradle.api.DefaultTask
import org.gradle.api.file.ConfigurableFileCollection
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.file.RegularFileProperty
import org.gradle.api.provider.ListProperty
import org.gradle.api.provider.Property
import org.gradle.api.tasks.CacheableTask
import org.gradle.api.tasks.Input
import org.gradle.api.tasks.InputFiles
import org.gradle.api.tasks.Internal
import org.gradle.api.tasks.OutputFile
import org.gradle.api.tasks.PathSensitive
import org.gradle.api.tasks.PathSensitivity
import org.gradle.api.tasks.TaskAction
import org.gradle.process.ExecOperations
import javax.inject.Inject

/**
 * Compares the `Java_*` symbols the platforms of one library export with the native methods of the classes that
 * load it (tools/verify-jni-symbols.sh, packed into this plugin): a renamed package or class compiles, and then
 * no platform finds its library. A platform without the library is not held to its symbols.
 */
@CacheableTask
abstract class VerifyJniSymbolsTask @Inject constructor(
    private val execOperations: ExecOperations,
) : DefaultTask() {

    @get:InputFiles
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val libraries: ConfigurableFileCollection

    @get:InputFiles
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val sources: ConfigurableFileCollection

    /** The library's file names. */
    @get:Input
    abstract val libraryGlob: Property<String>

    /** The names, without `.java`, of the classes whose native methods it implements. */
    @get:Input
    abstract val classGlob: Property<String>

    /** Whether having no library at all is a failure. */
    @get:Input
    abstract val requireLibraries: Property<Boolean>

    /** `natives/`; what is read of it is in [libraries]. */
    @get:Internal
    abstract val nativesDir: DirectoryProperty

    /** What is read of them is in [sources]. */
    @get:Internal
    abstract val sourceDirs: ListProperty<String>

    /** Written when the check passes, for Gradle to know it did. */
    @get:OutputFile
    abstract val receipt: RegularFileProperty

    @TaskAction
    fun verify() {
        val script = temporaryDir.resolve(SCRIPT)
        script.writeBytes(checkNotNull(javaClass.getResourceAsStream(SCRIPT)) { "$SCRIPT is not in the plugin" }.use { it.readBytes() })
        execOperations.exec {
            commandLine(listOf("sh", script.path, nativesDir.get().asFile.path) + sourceDirs.get())
            environment("LIBRARY_GLOB", libraryGlob.get())
            environment("CLASS_GLOB", classGlob.get())
            environment(NativeTasks.REQUIRE_LIBRARIES, if (requireLibraries.get()) "1" else "0")
        }
        receipt.get().asFile.writeText("${libraries.files.size} libraries match\n")
    }

    private companion object {
        const val SCRIPT = "verify-jni-symbols.sh"
    }
}
