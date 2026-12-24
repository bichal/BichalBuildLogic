package net.bichal.gradle

import org.gradle.api.DefaultTask
import org.gradle.api.GradleException
import org.gradle.api.Project
import org.gradle.api.artifacts.ModuleDependency
import org.gradle.api.file.ConfigurableFileCollection
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.file.FileSystemOperations
import org.gradle.api.provider.ListProperty
import org.gradle.api.provider.MapProperty
import org.gradle.api.provider.Property
import org.gradle.api.tasks.CacheableTask
import org.gradle.api.tasks.Input
import org.gradle.api.tasks.InputFiles
import org.gradle.api.tasks.OutputDirectory
import org.gradle.api.tasks.PathSensitive
import org.gradle.api.tasks.PathSensitivity
import org.gradle.api.tasks.SourceSetContainer
import org.gradle.api.tasks.TaskAction
import org.gradle.language.jvm.tasks.ProcessResources
import java.io.File
import java.security.MessageDigest
import javax.inject.Inject

/**
 * `[depends_on.<id>] offer_download = true`: the mod starts without that one, and its title screen offers to download it.
 *
 * The code is `src/required-mods` of this build, compiled into the mod in its own package (`<package>.requiredmods`), so
 * that two mods which have it never meet. The mod's part is in the wiki (Using-it-in-a-mod.md, "Offer to download it").
 */
object RequiredMods {

    /** Where `processResources` of this build puts `src/required-mods`. */
    private const val TEMPLATES = "required-mods"
    private const val PACKAGE = "net.bichal.requiredmods"
    private val COMMON = listOf("Download", "RequiredMod", "RequiredMods", "RequiredModsPlugin", "RequiredModsScreen", "TitleScreenWatch")
    private val LANGUAGES = listOf("en_us", "es_es")

    fun register(project: Project, props: ModBuildProperties, tables: List<TomlBlockReader.Table>) {
        val wanted = tables.filter { it.path.size == 2 && it.path[0] == "depends_on" && it.entries["offer_download"].toBoolean() }
        if (wanted.isEmpty()) return
        val mod = TomlBlockReader.find(tables, "mod")?.entries.orEmpty()
        val base = mod["package"] ?: throw GradleException("[bichal] offer_download needs [mod] package, where its code goes.")

        val sources = project.tasks.register("requiredModsSources", RequiredModsSourcesTask::class.java) {
            description = "The window that offers to download the mods this one needs."
            loader.set(props.loader)
            values.set(mapOf(PACKAGE to "$base.requiredmods", "@mod_id@" to props.modId, "@mod_name@" to (mod["name"] ?: props.modId)))
            output.set(project.layout.buildDirectory.dir("generated/requiredMods/java"))
        }
        val list = project.tasks.register("requiredModsList", RequiredModsListTask::class.java) {
            description = "Which mods this one needs, and the file of each one."
            modId.set(props.modId)
            wanted.forEach { add(this, project, props, it) }
            output.set(project.layout.buildDirectory.dir("generated/requiredMods/resources"))
        }
        project.extensions.getByType(SourceSetContainer::class.java).named("main") { java.srcDir(sources) }
        project.tasks.named("processResources", ProcessResources::class.java) { from(list) }
    }

    private fun add(task: RequiredModsListTask, project: Project, props: ModBuildProperties, table: TomlBlockReader.Table) {
        val id = table.path[1]
        fun req(key: String) = table.entries[key] ?: throw GradleException("[bichal] [depends_on.$id] offer_download needs '$key'.")
        val version = req("version")
        val dependency = project.dependencies.create("${req("artifact").replace("{mc}", props.currentVersion)}:$version@jar") as ModuleDependency
        // By itself: as the mod sees it, Loom has changed the names in it.
        task.files.from(project.configurations.detachedConfiguration(dependency))
        task.ids.add(id)
        val repository = "https://github.com/${req("repo")}"
        val file = "$id-$version+${props.currentVersion}.jar"
        val range = table.entries["version_range"] ?: "[$version,)"
        task.values.putAll(mapOf(
            "$id.name" to (table.entries["name"] ?: id.replaceFirstChar { it.uppercase() }),
            "$id.version" to version,
            "$id.range" to if (props.isFabric) ModPackaging.fabricRange(range) else range,
            "$id.file" to file,
            "$id.url" to "$repository/releases/download/v$version/$file",
            "$id.page" to "$repository/releases",
        ))
    }

    /** The sources and languages for one [loader], by path, with the [values] in place. */
    internal fun templates(loader: String, values: Map<String, String>): Map<String, String> = buildMap {
        val folder = PACKAGE.replace('.', '/')
        for ((from, name) in COMMON.map { "common" to it } + (loader to "Loader")) {
            val text = read("$TEMPLATES/$from/$folder/$name.java")
            put("${values.getValue(PACKAGE).replace('.', '/')}/$name.java", values.entries.fold(text) { all, (key, value) -> all.replace(key, value) })
        }
    }

    internal fun languages(): Map<String, String> = LANGUAGES.associate { "assets/required_mods/lang/$it.json" to read("$TEMPLATES/lang/$it.json") }

    private fun read(path: String): String =
        (RequiredMods::class.java.getResourceAsStream(path) ?: error("$path is not in the build logic")).use { it.readBytes().decodeToString() }

    /** What the mod reads at runtime (`RequiredMod.read`). */
    internal fun list(ids: List<String>, files: List<File>, values: Map<String, String>): String {
        check(ids.size == files.size) { "one file expected for each of $ids, not $files" }
        val found = ids.zip(files).flatMap { (id, file) ->
            val sha256 = MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString("") { "%02x".format(it) }
            listOf("$id.size" to "${file.length()}", "$id.sha256" to sha256)
        }
        return (values + found).toSortedMap().entries.joinToString("") { (key, value) -> "$key=$value\n" }
    }
}

@CacheableTask
abstract class RequiredModsSourcesTask @Inject constructor(private val fileSystem: FileSystemOperations) : DefaultTask() {
    @get:Input abstract val loader: Property<String>
    @get:Input abstract val values: MapProperty<String, String>
    @get:OutputDirectory abstract val output: DirectoryProperty

    @TaskAction
    fun write() = writeAll(fileSystem, output, RequiredMods.templates(loader.get(), values.get()))
}

@CacheableTask
abstract class RequiredModsListTask @Inject constructor(private val fileSystem: FileSystemOperations) : DefaultTask() {
    @get:Input abstract val modId: Property<String>
    @get:Input abstract val ids: ListProperty<String>
    @get:Input abstract val values: MapProperty<String, String>
    @get:InputFiles @get:PathSensitive(PathSensitivity.NONE) abstract val files: ConfigurableFileCollection
    @get:OutputDirectory abstract val output: DirectoryProperty

    @TaskAction
    fun write() = writeAll(fileSystem, output, RequiredMods.languages() +
            ("META-INF/${modId.get()}.required-mods.properties" to RequiredMods.list(ids.get(), files.files.toList(), values.get())))
}

private fun writeAll(fileSystem: FileSystemOperations, output: DirectoryProperty, files: Map<String, String>) {
    val directory = output.get().asFile
    fileSystem.delete { delete(directory) }
    files.forEach { (path, text) -> directory.resolve(path).apply { parentFile.mkdirs() }.writeText(text) }
}
