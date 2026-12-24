package net.bichal.gradle

import java.io.File

/**
 * Validates a mod's merged TOML before any Gradle project exists (called by
 * [BichalSettingsPlugin], right after the merge). Collects every problem found
 * and fails once with a complete report, instead of making the developer fix
 * and re-run Gradle one error at a time.
 *
 * Does not replace the individual `error(...)` calls [ModBuildProperties] already
 * has for single keys -- those remain the safety net at project-configuration
 * time. This is an earlier pass: cheaper and more thorough.
 */
object BichalDiagnostics {

    private val REQUIRED_TOP_LEVEL_KEYS = listOf(
        "mod.id", "mod.version", "mod.group", "mod.name", "mod.package",
    )

    // parchment_mappings_version is optional: ParchmentMC has no mappings for
    // every Minecraft version (none for 26.x).
    private val REQUIRED_VERSION_FIELDS = listOf(
        "minecraft_version", "minecraft_version_range",
        "neo_version", "neo_version_range",
    )

    /** `[21.1,21.2)`, open at either end, or the one version `[21.1]`. */
    private val VERSION_RANGE_PATTERN = Regex("""[\[(][^,]*,[^,]*[])]|\[[^,]+]""")

    /** `[stonecutter] loaders`, NeoForge alone when it does not say. */
    fun loaders(stonecutter: TomlBlockReader.Table?): List<String> {
        val declared = TomlBlockReader.parseList(stonecutter?.entries?.get("loaders")).ifEmpty { listOf(BichalSettingsPlugin.NEOFORGE) }
        val unknown = declared - setOf(BichalSettingsPlugin.NEOFORGE, BichalSettingsPlugin.FABRIC)
        if (unknown.isNotEmpty()) error("[bichal.settings] [stonecutter] loaders: unknown $unknown (neoforge, fabric).")
        return declared
    }

    /**
     * Those of [versions] with only a `<version>-fabric` node, which need no NeoForge fields: the Minecraft versions
     * NeoForge never released, `[stonecutter] fabric_only = [...]`, or all of them in a mod without NeoForge.
     */
    fun fabricOnlyVersions(stonecutter: TomlBlockReader.Table?, versions: List<String>): Set<String> =
        if (BichalSettingsPlugin.NEOFORGE !in loaders(stonecutter)) versions.toSet()
        else TomlBlockReader.parseList(stonecutter?.entries?.get("fabric_only")).toSet()

    class Report(val errors: List<String>, val warnings: List<String>) {
        val hasErrors: Boolean get() = errors.isNotEmpty()

        fun renderAndMaybeFail(modDisplayName: String) {
            if (warnings.isNotEmpty()) {
                println("[bichal-diagnostics] $modDisplayName -- ${warnings.size} warning(s):")
                warnings.forEach { println("  ! $it") }
            }
            if (hasErrors) {
                val body = errors.joinToString("\n") { "  - $it" }
                error(
                    "[bichal-diagnostics] $modDisplayName -- ${errors.size} configuration error(s) " +
                            "in stonecutter.properties.toml:\n$body"
                )
            }
        }
    }

    fun validate(modRoot: File, mergedToml: File, activeVersions: List<String>): Report {
        val errors = mutableListOf<String>()
        val warnings = mutableListOf<String>()

        if (!mergedToml.exists()) {
            errors += "Could not find '${mergedToml.path}'. Did the bichal.settings plugin run the merge?"
            return Report(errors, warnings)
        }

        val tables = TomlBlockReader.parse(mergedToml)

        val modTable = tables.firstOrNull { it.path == listOf("mod") }?.entries.orEmpty()
        for (key in REQUIRED_TOP_LEVEL_KEYS) {
            val field = key.substringAfter("mod.")
            if (modTable[field].isNullOrBlank()) {
                errors += "Missing '$key' in table [mod]."
            }
        }

        if (activeVersions.isEmpty()) {
            errors += "[stonecutter] does not declare any active version."
        }

        val fabricOnly = fabricOnlyVersions(TomlBlockReader.find(tables, "stonecutter"), activeVersions)
        for (version in activeVersions) {
            val block = TomlBlockReader.find(tables, version)
            if (block == null) {
                errors += "Active version \"$version\" has no [\"$version\"] block " +
                        "in either the mod's TOML or the common one."
                continue
            }
            val required = if (version in fabricOnly) REQUIRED_VERSION_FIELDS.filterNot { it.startsWith("neo_") }
                           else REQUIRED_VERSION_FIELDS
            for (field in required) {
                val value = block.entries[field]
                if (value.isNullOrBlank()) {
                    errors += "[\"$version\"] does not declare '$field'."
                    continue
                }
                if (field.endsWith("_range") && !VERSION_RANGE_PATTERN.matches(value)) {
                    errors += "[\"$version\"].$field = \"$value\" is not shaped like a Maven range " +
                            "(e.g. \"[21.1,21.2)\" or \"[21.1]\")."
                }
            }
        }

        for (table in tables.filter { it.path.size == 3 && it.path[0] == "jvm" && it.path[1] == "modules" }) {
            val moduleName = table.path[2]
            val srcDir = modRoot.resolve("src/$moduleName/java")
            if (!srcDir.exists()) {
                warnings += "[jvm.modules.$moduleName] is declared but 'src/$moduleName/java' does not exist " +
                        "-- this module will be skipped in the build."
            }
        }

        return Report(errors, warnings)
    }
}
