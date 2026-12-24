package net.bichal.gradle

import org.gradle.api.file.DuplicatesStrategy
import org.gradle.api.GradleException
import org.gradle.api.JavaVersion
import org.gradle.api.Project
import org.gradle.api.artifacts.ModuleDependency
import org.gradle.api.tasks.Copy
import org.gradle.api.tasks.bundling.Jar
import org.gradle.api.tasks.bundling.ZipEntryCompression
import org.gradle.language.jvm.tasks.ProcessResources
import java.io.File

/**
 * The packaging every mod shares, driven by the merged TOML:
 *
 * - [resources]: `META-INF/neoforge.mods.toml` and `*.mixins.json` expansion, and
 *   the legal files (LICENSE, LICENSE-*, NOTICE written by `bichal sync` from
 *   bichal-build-logic/legal) in every jar and sources jar under `META-INF/`.
 * - [jars]: shared jar settings and `buildAndCollect`.
 * - [dependencies]: `[depends_on.<id>]` Maven repositories and dependencies.
 * - [modMenu]: Mod Menu's API for the Fabric builds that open their settings from it.
 */
object ModPackaging {

    /** Root-level files copied into `META-INF/` of every jar and sources jar. */
    fun legalFiles(project: Project): List<File> =
        project.rootDir.listFiles { file ->
            file.isFile && (file.name == "LICENSE" || file.name.startsWith("LICENSE-") || file.name == "NOTICE")
        }.orEmpty().sortedBy { it.name }

    /**
     * Template values for `neoforge.mods.toml`: `mod_<key>` for every `[mod]`
     * key, `mod_license` from `[legal] code` (falling back to `[mod] license`),
     * `loader_version_range`, `neo_version_range`, `minecraft_version_range`,
     * and `<id>_version` / `<id>_version_range` for every `[depends_on.<id>]`.
     */
    fun modsTomlProperties(project: Project, props: ModBuildProperties, tables: List<TomlBlockReader.Table>): Map<String, String> =
        buildMap {
            TomlBlockReader.find(tables, "mod")?.entries?.forEach { (key, value) -> put("mod_$key", value) }
            images(project, tables).forEach { (key, image) -> put("mod_$key", image.jarPath) }
            put("mod_version", props.modVersion)
            trialWarning(props.modVersion, tables)?.let { put("mod_description", "$it ${get("mod_description").orEmpty()}".trim()) }
            val license = TomlBlockReader.find(tables, "legal")?.entries?.get("code")
                ?: TomlBlockReader.find(tables, "mod")?.entries?.get("license")
                ?: throw GradleException("[bichal] Declare the code license as [legal] code (SPDX id).")
            put("mod_license", license)
            put("java_version", props.requiredJava.majorVersion)
            // NeoForge metadata only: fabric_only versions (no NeoForge release) have none.
            if (!props.isFabric) {
                put("loader_version_range", props.optional(project, "loader_version_range")
                    .ifEmpty { props.req(project, "neoforge.loader_version_range") })
                put("neo_version_range", props.req(project, "neo_version_range"))
            }
            put("minecraft_version_range", props.req(project, "minecraft_version_range"))
            for (table in tables.filter { it.path.size == 2 && it.path[0] == "depends_on" }) {
                val id = table.path[1]
                table.entries["version"]?.let { put("${id}_version", it) }
                table.entries["version_range"]?.let {
                    put("${id}_version_range", it)
                    put("${id}_fabric_version_range", fabricRange(it))
                }
            }
            // fabric.mod.json: the same ranges as Fabric version predicates.
            put("fabric_minecraft_version_range", fabricRange(props.req(project, "minecraft_version_range")))
            if (props.isFabric) {
                put("fabric_loader_version", props.fabricLoaderVersion)
                put("fabric_api_version", props.fabricApiVersion)
            }
        }

    /** What the description of an alpha or beta starts with in the list of mods, from `[trial_warnings]`; null for any other version. */
    internal fun trialWarning(version: String, tables: List<TomlBlockReader.Table>): String? {
        val channel = Regex(""".+-(alpha|beta)\.\d+""").matchEntire(version)?.groupValues?.get(1) ?: return null
        val text = TomlBlockReader.find(tables, "trial_warnings")?.entries?.get(channel)
            ?: throw GradleException("[bichal] [trial_warnings] $channel is missing: what players are told about $version.")
        return "${channel.uppercase()}: $text"
    }

    /**
     * A Maven version range as a Fabric version predicate: `[1.21,1.21.7)` is
     * `>=1.21 <1.21.7`, `[1.21.11]` is `1.21.11`, `[0.2.1,)` is `>=0.2.1`.
     */
    fun fabricRange(maven: String): String {
        val raw = maven.trim()
        if (raw.isEmpty() || raw == "*") return "*"
        if (raw[0] != '[' && raw[0] != '(') return raw
        val open = raw[0]
        val close = raw.last()
        val inner = raw.substring(1, raw.length - 1)
        if (',' !in inner) return inner.trim()
        val (low, high) = inner.split(',', limit = 2).map { it.trim() }
        val parts = buildList {
            if (low.isNotEmpty()) add((if (open == '[') ">=" else ">") + low)
            if (high.isNotEmpty()) add((if (close == ']') "<=" else "<") + high)
        }
        return parts.joinToString(" ").ifEmpty { "*" }
    }

    /** The jar a release ships: the one with the names of the production game, on Fabric (1.x) and Forge, otherwise `jar`. */
    fun releaseJar(project: Project): String =
        listOf("remapJar", "reobfJar").firstOrNull { it in project.tasks.names } ?: "jar"

    fun releaseSourcesJar(project: Project): String =
        if (project.tasks.names.contains("remapSourcesJar")) "remapSourcesJar" else "sourcesJar"

    /** An image from the repository packed into the jar: [source] in the repo, [jarPath] in the jar. */
    data class PackedImage(val source: File, val jarPath: String)

    /** `[mod]` keys that name an image: `icon` (square, the Fabric mod list) and `banner` (wide, NeoForge's mod list). */
    private val IMAGE_KEYS = listOf("icon", "banner")

    /**
     * `[mod] icon` and `banner` given as a path in the repository (with a `/`,
     * e.g. `docs/media/logo.png`): the same file the README and the sites use
     * is packed as `assets/<mod id>/<key>.png`, so no copy lives under
     * `src/main/resources`. A bare file name is still a path inside the jar.
     */
    fun images(project: Project, tables: List<TomlBlockReader.Table>): Map<String, PackedImage> {
        val mod = TomlBlockReader.find(tables, "mod")?.entries ?: return emptyMap()
        val id = mod["id"] ?: return emptyMap()
        return buildMap {
            for (key in IMAGE_KEYS) {
                val path = mod[key]?.trim().orEmpty()
                if ('/' !in path) continue
                val source = project.rootDir.resolve(path)
                if (!source.isFile) throw GradleException("[bichal] [mod] $key = \"$path\": no such file in the repository.")
                put(key, PackedImage(source, "assets/$id/$key.${source.extension}"))
            }
        }
    }

    /** Fills in the loader's metadata with the values of [node], the project of one version: this one, or for an example mod the mod's. */
    fun metadata(project: Project, node: Project, props: ModBuildProperties, tables: List<TomlBlockReader.Table>) {
        project.tasks.named("processResources", ProcessResources::class.java) {
            val values = modsTomlProperties(node, props, tables)
            values.forEach { (key, value) -> inputs.property(key, value) }
            val older = legacyMetadata(props)
            inputs.property("metadata", older.toString())
            older?.packMetadata(values.getValue("mod_name"))?.let { pack ->
                inputs.property("pack", pack)
                doLast { (this as ProcessResources).destinationDir.resolve("pack.mcmeta").writeText(pack) }
            }
            filesMatching("META-INF/neoforge.mods.toml") {
                expand(values)
                if (older != null) {
                    name = "mods.toml"
                    filter { older.line(it) }
                }
            }
            filesMatching("fabric.mod.json") { expand(values) }
        }
    }

    /** NeoForge's metadata as Minecraft versions before 1.20.5 read it: `mods.toml`, with `mandatory` in the dependencies. */
    internal data class LegacyMetadata(val forge: Boolean) {
        fun line(line: String): String = when {
            forge && NEOFORGE_ID.matches(line) -> "modId = \"${ModBuildProperties.FORGE}\""
            else -> when (val type = DEPENDENCY_TYPE.matchEntire(line)?.groupValues?.get(1)) {
                null -> line
                "required", "optional" -> "$line\nmandatory = ${type == "required"}"
                else -> throw GradleException("[bichal] neoforge.mods.toml: before Minecraft 1.20.5 no dependency can be \"$type\".")
            }
        }

        /** The `pack.mcmeta` without which Forge leaves a mod's assets out. */
        fun packMetadata(mod: String): String? =
            """{"pack": {"description": "Resources of $mod", "pack_format": $PACK_FORMAT}}""".takeIf { forge }

        private companion object {
            const val PACK_FORMAT = 15 // Minecraft 1.20 and 1.20.1
            val DEPENDENCY_TYPE = Regex("""\s*type\s*=\s*"(\w+)"\s*""")
            val NEOFORGE_ID = Regex("""\s*modId\s*=\s*"neoforge"\s*""")
        }
    }

    private fun legacyMetadata(props: ModBuildProperties): LegacyMetadata? =
        LegacyMetadata(props.isForge).takeIf { props.requiredJava < JavaVersion.VERSION_21 } // 1.20.5 brought both

    fun resources(project: Project, props: ModBuildProperties, tables: List<TomlBlockReader.Table>) {
        metadata(project, project, props, tables)
        val legal = legalFiles(project)
        val images = images(project, tables)
        project.tasks.named("processResources", ProcessResources::class.java) {
            duplicatesStrategy = DuplicatesStrategy.EXCLUDE
            // Each loader's jar carries only its own metadata.
            if (props.isFabric) exclude("META-INF/neoforge.mods.toml") else exclude("fabric.mod.json")
            val mixinJava = "JAVA_${props.requiredJava.majorVersion}"
            inputs.property("mixin_java", mixinJava)
            filesMatching("*.mixins.json") { expand(mapOf("java" to mixinJava)) }
            from(legal) { into("META-INF") }
            images.values.forEach { image ->
                from(image.source) {
                    into(image.jarPath.substringBeforeLast('/'))
                    rename { image.jarPath.substringAfterLast('/') }
                }
            }
        }
        project.tasks.named("sourcesJar", Jar::class.java) {
            from(legal) { into("META-INF") }
            exclude("natives/**") // resources of the jar, not sources
        }
    }

    fun jars(project: Project, props: ModBuildProperties) {
        project.tasks.withType(Jar::class.java).configureEach {
            duplicatesStrategy = DuplicatesStrategy.EXCLUDE
            entryCompression = ZipEntryCompression.DEFLATED
            dependsOn("processResources")
            exclude("META-INF/*.SF", "META-INF/*.DSA", "META-INF/*.RSA")
            exclude("META-INF/maven/**", "META-INF/DEPENDENCIES", "META-INF/INDEX.LIST")
            exclude("**/*.kotlin_module", "**/*.kotlin_builtins")
        }

        project.tasks.register("buildAndCollect", Copy::class.java) {
            group = "build"
            description = "Builds the mod, sources and per-system jars into build/libs/<mod version>/."
            from(project.tasks.named(releaseJar(project)))
            from(project.tasks.named(releaseSourcesJar(project)))
            inputs.property("version", props.modVersion)
            into(project.rootProject.layout.buildDirectory.dir("libs/${props.modVersion}"))
        }
        // Publishing is never a side effect of building: mods that depend on this
        // one get a local build through an explicit `publishToMavenLocal`.
    }

    /** The configuration a mod comes in through as [name]: `modImplementation` where its names have to change. */
    private fun modConfiguration(props: ModBuildProperties, name: String): String =
        if (props.isForge || props.isFabric && props.obfuscated) "mod${name.replaceFirstChar { it.uppercase() }}" else name

    /**
     * `[mod] mod_menu = true`: the Fabric builds compile against Mod Menu's API, in the version of the
     * Minecraft block's `modmenu_version`, for the entrypoint that opens the mod's settings. It is neither
     * bundled nor required: Mod Menu calls the entrypoint when it is installed.
     */
    fun modMenu(project: Project, props: ModBuildProperties, tables: List<TomlBlockReader.Table>) {
        val wanted = TomlBlockReader.find(tables, "mod")?.entries?.get("mod_menu").toBoolean()
        if (!wanted || !props.isFabric) return
        project.repositories.maven {
            name = "Terraformers"
            setUrl("https://maven.terraformersmc.com/releases/")
            content { includeGroup("com.terraformersmc") }
        }
        val dependency = project.dependencies.create("com.terraformersmc:modmenu:${props.req(project, "modmenu_version")}")
        (dependency as ModuleDependency).isTransitive = false
        project.dependencies.add(modConfiguration(props, "compileOnly"), dependency)
    }

    /**
     * `[depends_on.<id>]` with an `artifact` becomes a dependency resolved from
     * mavenLocal() first (a local `publishToMavenLocal` of that mod wins), then
     * from `maven`; both restricted to the artifact's group.
     *
     * ```toml
     * [depends_on.celeris]
     * version = "0.2.0"                  # compiled against
     * version_range = "[0.2.0,)"         # accepted at runtime (neoforge.mods.toml)
     * artifact = "net.bichal.mods:celeris-{mc}"
     * maven = "https://bichal.github.io/Celeris/maven"
     * ```
     *
     * `-Pbichal.<id>.maven=<url>` (or the older `-P<id>MavenUrl`) points at
     * another repository, e.g. a local build/publish-repo.
     */
    fun dependencies(project: Project, props: ModBuildProperties, tables: List<TomlBlockReader.Table>) {
        val groups = mutableSetOf<String>()
        for (table in tables.filter { it.path.size == 2 && it.path[0] == "depends_on" }) {
            val id = table.path[1]
            val artifact = table.entries["artifact"]?.takeIf { it.isNotBlank() } ?: continue
            val version = table.entries["version"]
                ?: throw GradleException("[bichal] [depends_on.$id] declares 'artifact' but no 'version'.")
            val coordinates = artifact.replace("{mc}", props.currentVersion)
            val group = coordinates.substringBefore(':')
            if (groups.add(group)) {
                project.repositories.mavenLocal { content { includeGroup(group) } }
            }
            val url = project.providers.gradleProperty("bichal.$id.maven")
                .orElse(project.providers.gradleProperty("${id}MavenUrl")).orNull
                ?: table.entries["maven"]?.takeIf { it.isNotBlank() }
            if (url != null) {
                project.repositories.maven {
                    name = "${id.replaceFirstChar { it.uppercase() }}Maven"
                    setUrl(url)
                    content { includeGroup(group) }
                }
            }
            project.dependencies.add(
                table.entries["configuration"] ?: modConfiguration(props, "implementation"),
                "$coordinates:$version"
            )
        }
    }
}
