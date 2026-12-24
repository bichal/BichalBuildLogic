package net.bichal.gradle

import dev.kikugie.stonecutter.settings.StonecutterSettingsExtension
import org.gradle.api.Plugin
import org.gradle.api.initialization.Settings
import java.io.File

/**
 * `plugins { id("bichal.settings") }`: everything a mod's settings.gradle.kts
 * used to do by hand, so that file is a few identical lines in every mod.
 *
 * 1. Merges the build-logic checkout's `common.stonecutter.properties.toml` with the
 *    mod's `mod.stonecutter.properties.toml` into `stonecutter.properties.toml`
 *    ([TomlMerge], whole tables win).
 * 2. Applies Stonecutter and the Foojay toolchain resolver (versions pinned in
 *    `gradle/libs.versions.toml`, through this build's dependencies).
 * 3. Resolves the Minecraft versions to build from `[stonecutter]`:
 *    `versions = [...]`, or `profile = "<name>"` from `[stonecutter.profiles.<name>]`
 *    plus optional `extra_versions` / `exclude_versions`; then
 *    `-Pstonecutter.versions=a,b` narrows that list for one run.
 * 4. Creates the Stonecutter tree for the root project plus every project in
 *    `[stonecutter] branches = ["example"]`, and names the root project after
 *    `[mod] name`. With `[stonecutter] loaders = ["neoforge", "fabric"]` every
 *    Minecraft version gets a second node, `<version>-fabric` (the NeoForge
 *    node keeps the plain version name). A branch is one NeoForge project, built
 *    against the active version.
 *    `-Pbichal.loaders=fabric` builds one loader only.
 * 5. Validates the merged TOML ([BichalDiagnostics]) and reports every problem
 *    at once, before any project configures.
 */
class BichalSettingsPlugin : Plugin<Settings> {

    companion object {
        const val NEOFORGE = "neoforge"
        const val FABRIC = "fabric"

        /**
         * Node name -> Minecraft version, in build order: for each version its NeoForge node (the plain
         * version) and, when the mod builds for Fabric, `<version>-fabric`. [requested] keeps only those
         * loaders, except for the nodes in [kept]: Stonecutter needs the active and the vcs one registered.
         */
        internal fun nodes(
            versions: List<String>, declared: List<String>, requested: List<String>?, fabricOnly: Set<String>, kept: Set<String>,
        ): Map<String, String> {
            fun builds(loader: String, node: String) =
                loader in declared && (requested == null || loader in requested || node in kept)
            return buildMap {
                for (version in versions) {
                    if (version !in fabricOnly && builds(NEOFORGE, version)) put(version, version)
                    val fabric = "$version-$FABRIC"
                    if (builds(FABRIC, fabric)) put(fabric, version)
                }
            }
        }
    }

    override fun apply(settings: Settings) {
        val rootDir = settings.rootDir
        val buildLogicDir = BuildLogicNames.locate(rootDir)
            ?: error("[bichal.settings] the build-logic checkout was not found next to this mod (see BuildLogicNames).")
        val commonToml = File(buildLogicDir, "common.stonecutter.properties.toml")
        val modToml = File(rootDir, "mod.stonecutter.properties.toml")
        val mergedToml = File(rootDir, "stonecutter.properties.toml")

        if (!commonToml.exists()) {
            error("[bichal.settings] '${commonToml.normalize().path}' was not found in the build-logic checkout.")
        }
        if (!modToml.exists()) {
            error("[bichal.settings] 'mod.stonecutter.properties.toml' was not found in '${rootDir.path}'.")
        }

        // Declare both sources as configuration-cache inputs: plain File reads are
        // not reliably fingerprinted, which let an edited TOML build with stale
        // values from the cache. providers.fileContents() is always tracked.
        for (source in listOf(modToml, commonToml)) {
            // Absolute: a checkout on another drive has no relative path.
            settings.providers.fileContents(settings.layout.rootDirectory.file(source.absolutePath)).asBytes.get()
        }

        TomlMerge.writeIfChanged(mergedToml, TomlMerge.merge(commonToml.readLines(), modToml.readLines()))
        val tables = TomlBlockReader.parse(mergedToml)

        settings.pluginManager.apply("org.gradle.toolchains.foojay-resolver-convention")
        settings.pluginManager.apply("dev.kikugie.stonecutter")

        val stonecutterTable = TomlBlockReader.find(tables, "stonecutter")
            ?: error("[bichal.settings] [stonecutter] is missing in stonecutter.properties.toml.")
        val configuredVcs = stonecutterTable.entries["vcs_version"]
            ?: error("[bichal.settings] [stonecutter] must declare 'vcs_version'.")
        val scVersions = resolveVersions(settings, tables, stonecutterTable)
        // Stonecutter needs the vcs version registered; when a subset leaves it
        // out, the active version (always registered) stands in for it.
        val vcsVersion = if (configuredVcs in scVersions) configuredVcs else activeVersion(settings) ?: scVersions.first()
        val branches = TomlBlockReader.parseList(stonecutterTable.entries["branches"])
        val loaders = BichalDiagnostics.loaders(stonecutterTable)
        val fabricOnly = BichalDiagnostics.fabricOnlyVersions(stonecutterTable, scVersions)
        val vcsNode = if (vcsVersion in fabricOnly) "$vcsVersion-$FABRIC" else vcsVersion
        val requested = settings.startParameter.projectProperties["bichal.loaders"]
            ?.split(",")?.map { it.trim() }?.filter { it.isNotEmpty() }
        val nodes = nodes(scVersions, loaders, requested, fabricOnly, setOfNotNull(activeNode(settings), vcsNode))

        branches.forEach { settings.include(":$it") }
        val stonecutter = settings.extensions.getByType(StonecutterSettingsExtension::class.java)
        stonecutter.create(settings.rootProject) {
            versions(nodes)
            this.vcsVersion.set(vcsNode)
        }
        for (branch in branches) {
            stonecutter.create(settings.project(":$branch")) {
                // Only what is there already: any other version would add its NeoForge node to the mod itself.
                versions(scVersions.filter { it in nodes })
                this.vcsVersion.set(vcsVersion)
            }
        }

        TomlBlockReader.find(tables, "mod")?.entries?.get("name")?.takeIf { it.isNotBlank() }?.let {
            settings.rootProject.name = it
        }

        BichalDiagnostics.validate(rootDir, mergedToml, scVersions).renderAndMaybeFail(rootDir.name)
    }

    /**
     * The Minecraft versions to register:
     *
     * - declared: `[stonecutter] versions`, or the profile's versions plus
     *   `extra_versions` minus `exclude_versions`;
     * - narrowed by `-Pstonecutter.versions=a,b` or, outside CI, by the local
     *   `.bichal/versions` file `bichal versions use` writes. Either may also
     *   name a profile version the mod excludes (to try a port);
     * - always including the active Stonecutter version, which Stonecutter
     *   requires to be registered.
     */
    private fun resolveVersions(
        settings: Settings,
        tables: List<TomlBlockReader.Table>,
        stonecutter: TomlBlockReader.Table,
    ): List<String> {
        val explicit = TomlBlockReader.parseList(stonecutter.entries["versions"])
        val available: List<String>
        val declared: List<String>
        if (explicit.isNotEmpty()) {
            available = explicit
            declared = explicit
        } else {
            val profile = stonecutter.entries["profile"]
                ?: error("[bichal.settings] [stonecutter] must declare either 'versions' or 'profile'.")
            val profileTable = TomlBlockReader.find(tables, "stonecutter", "profiles", profile)
                ?: error("[bichal.settings] [stonecutter] profile = \"$profile\" but no " +
                        "[stonecutter.profiles.$profile] exists in the mod's TOML or the common one.")
            val base = TomlBlockReader.parseList(profileTable.entries["versions"])
                .ifEmpty { error("[bichal.settings] [stonecutter.profiles.$profile] has no 'versions' array.") }
            val exclude = TomlBlockReader.parseList(stonecutter.entries["exclude_versions"]).toSet()
            available = (base + TomlBlockReader.parseList(stonecutter.entries["extra_versions"])).distinct()
            declared = available.filterNot { it in exclude }
                .ifEmpty { error("[bichal.settings] profile \"$profile\" is empty after 'exclude_versions'.") }
        }

        val cli = settings.startParameter.projectProperties["stonecutter.versions"]
        val local = if (cli == null && System.getenv("CI") != "true") localSubset(settings) else null
        val raw = cli ?: local ?: return withActive(settings, declared, available)
        val requested = raw.split(",").map { it.trim() }.filter { it.isNotEmpty() }
        val unknown = requested.filterNot { it in available }
        if (unknown.isNotEmpty()) {
            val origin = if (cli != null) "-Pstonecutter.versions" else ".bichal/versions"
            error("[bichal.settings] $origin asks for $unknown, but this mod can build $available.")
        }
        val selected = withActive(settings, available.filter { it in requested }, available)
        if (selected != declared) {
            val origin = if (cli != null) "-Pstonecutter.versions" else ".bichal/versions (bichal versions all: every version)"
            println("[bichal] Building $selected of $declared ($origin).")
        }
        return selected
    }

    private fun withActive(settings: Settings, versions: List<String>, available: List<String>): List<String> {
        val active = activeVersion(settings) ?: return versions
        if (active in versions || active !in available) return versions
        println("[bichal] Also registering $active: it is Stonecutter's active version (bichal versions use <v> switches it).")
        return available.filter { it in versions || it == active }
    }

    /** The Minecraft version of the [activeNode]. */
    private fun activeVersion(settings: Settings): String? = activeNode(settings)?.removeSuffix("-$FABRIC")

    /** `stonecutter active "<node>"` from stonecutter.gradle.kts: a version, or `<version>-fabric`. */
    private fun activeNode(settings: Settings): String? {
        val script = settings.layout.rootDirectory.file("stonecutter.gradle.kts")
        val text = settings.providers.fileContents(script).asText.orNull ?: return null
        return Regex("""^stonecutter active "([^"]+)"""", RegexOption.MULTILINE).find(text)?.groupValues?.get(1)
    }

    /** `.bichal/versions` (git-ignored): the versions this checkout works on. */
    private fun localSubset(settings: Settings): String? {
        val file = settings.layout.rootDirectory.file(".bichal/versions")
        return settings.providers.fileContents(file).asText.orNull
            ?.lines()?.map { it.substringBefore('#').trim() }?.filter { it.isNotEmpty() }
            ?.joinToString(",")?.takeIf { it.isNotEmpty() }
    }
}
