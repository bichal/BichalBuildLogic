package net.bichal.gradle

import dev.kikugie.stonecutter.build.StonecutterBuildExtension
import org.gradle.api.JavaVersion
import org.gradle.api.Project

/**
 * Optional JVM module declared under `[jvm.modules.<name>]` (e.g. an FFM module
 * with `--enable-preview`).
 */
data class OptionalJvmModule(
    val name: String,
    val enablePreview: Boolean,
    val addModules: String,
    /**
     * Target passed to `--enable-native-access=<value>` (e.g. "ALL-UNNAMED", or a
     * comma-separated module list). Empty means the flag is omitted entirely.
     * Not a boolean: `--enable-native-access` always takes a target argument, it's
     * never a bare on/off switch, so the TOML value itself carries that target
     * rather than gating a hardcoded "ALL-UNNAMED".
     */
    val enableNativeAccess: String,
    val addToRuntime: Boolean,
) {
    fun javaCompilerArgs(): List<String> = buildList {
        if (enablePreview) add("--enable-preview")
        if (addModules.isNotBlank()) add("--add-modules=$addModules")
    }

    fun jvmRunArgs(): List<String> = buildList {
        if (enablePreview) add("--enable-preview")
        if (addModules.isNotBlank()) add("--add-modules=$addModules")
        if (enableNativeAccess.isNotBlank()) add("--enable-native-access=$enableNativeAccess")
    }
}

data class ModBuildProperties(
    val modId: String,
    val modVersion: String,
    val modGroup: String,
    /**
     * The Stonecutter node being built: the Minecraft version for NeoForge
     * ("1.21.1"), `<version>-fabric` for Fabric. Used wherever builds must not
     * collide: jar versions, run directories, `{mc}` in dependency artifacts.
     */
    val currentVersion: String,
    val requiredJava: JavaVersion,
    val neoVersion: String,
    val mcVersion: String,
    val parchmentVersion: String,
    val junitVersion: String,
    /** Optional JVM modules declared under [jvm.modules.*], indexed by name. */
    val jvmModules: Map<String, OptionalJvmModule>,
    /** Native libraries declared under [natives.*], indexed by name. */
    val natives: Map<String, NativeLibrarySpec> = emptyMap(),
    /** Per-system jars from `[publish] platforms` (see [PlatformJars]). */
    val publishPlatforms: List<String> = emptyList(),
    /** "neoforge", "forge" up to Minecraft 1.20.1, or "fabric" (nodes named `<version>-fabric`). */
    val loader: String = BichalSettingsPlugin.NEOFORGE,
    /** Fabric only: `[fabric] loader_version`, or the version's own `fabric_loader_version`, and its `fabric_api_version`. */
    val fabricLoaderVersion: String = "",
    val fabricApiVersion: String = "",
) {
    val isFabric: Boolean get() = loader == BichalSettingsPlugin.FABRIC

    /** Forge, up to Minecraft 1.20.1. What a build script says of NeoForge holds for it, unless it says otherwise. */
    val isForge: Boolean get() = loader == FORGE

    /** Forge: where the mixins' names in the production game are. The `refmap` of the mod's mixin configurations. */
    val refmap: String get() = "$modId.refmap.json"

    /** Whether the game being built against is obfuscated ([isObfuscated]). */
    val obfuscated: Boolean get() = isObfuscated(mcVersion)

    companion object {
        /** The first Minecraft version of NeoForge as it is now. Its 1.20.1 is Forge, down to the packages. */
        const val FIRST_NEOFORGE = "1.20.2"
        const val FORGE = "forge"

        /**
         * Minecraft 1.x ships obfuscated: on Fabric, mods are remapped to intermediary names and the mods they
         * use come in through Loom's `mod*` configurations. 26.x has Mojang's names and nothing to remap.
         */
        fun isObfuscated(minecraft: String): Boolean = minecraft.startsWith("1.")

        /**
         * Gradle-property prefix that lets a single build turn an optional JVM
         * module on or off without editing the TOML:
         *
         * ```
         * ./gradlew runClient -Pbichal.jvmModule.ffm.enabled=false
         * ```
         *
         * Useful to force a mod into compatibility mode (or the reverse: turn on a
         * module the TOML has disabled) for one run, e.g. to test the fallback
         * path without switching JDKs. When not passed, `add_to_runtime` from
         * `stonecutter.properties.toml` is used as-is (no behavior change).
         */
        private const val RUNTIME_OVERRIDE_PREFIX = "bichal.jvmModule."
        private const val RUNTIME_OVERRIDE_SUFFIX = ".enabled"

        fun from(project: Project): ModBuildProperties {
            val sc = project.extensions.getByType(StonecutterBuildExtension::class.java)

            fun req(key: String): String = lookup(project, sc, key) ?: missing(sc, key)

            fun optional(key: String, default: String = ""): String = lookup(project, sc, key) ?: default

            val parsed = sc.current.parsed
            val requiredJava = when {
                parsed >= "26.1" -> JavaVersion.VERSION_25
                parsed >= "1.20.5" -> JavaVersion.VERSION_21
                parsed >= "1.18" -> JavaVersion.VERSION_17
                parsed >= "1.17" -> JavaVersion.VERSION_16
                else -> error("Unsupported Minecraft target version '${sc.current.version}' for Java toolchain selection.")
            }

            // Parsed exactly once per project and threaded through everything below
            // (module discovery, natives, publishing) instead of each
            // of those re-reading and re-parsing the same file off disk on its own --
            // this runs once per Stonecutter version subproject on every single
            // Gradle configuration pass, so a redundant file read here is a redundant
            // read times every subproject times every build.
            val mergedToml = project.rootProject.file("stonecutter.properties.toml")
            val tables = TomlBlockReader.parse(mergedToml)
            val moduleNames = discoverModuleNames(tables)

            fun runtimeOverride(name: String): Boolean? {
                val raw = project.findProperty("$RUNTIME_OVERRIDE_PREFIX$name$RUNTIME_OVERRIDE_SUFFIX") as? String
                    ?: return null
                val parsedFlag = raw.toBooleanStrictOrNull()
                if (parsedFlag == null) {
                    project.logger.warn(
                        "[bichal.jvmModule] '$RUNTIME_OVERRIDE_PREFIX$name$RUNTIME_OVERRIDE_SUFFIX=$raw' is not " +
                                "'true'/'false' -- ignoring, falling back to 'add_to_runtime' from the TOML."
                    )
                    return null
                }
                return parsedFlag
            }

            // min_java: a module that needs a newer Java than this Minecraft version runs on is left out of its jar.
            val usable = moduleNames.filter { optional("jvm.modules.$it.min_java", "0").toInt() <= requiredJava.majorVersion.toInt() }
            val jvmModules = usable.associateWith { name ->
                val declaredAddToRuntime = optional("jvm.modules.$name.add_to_runtime", "true").toBoolean()
                val effectiveAddToRuntime = runtimeOverride(name) ?: declaredAddToRuntime
                if (effectiveAddToRuntime != declaredAddToRuntime) {
                    project.logger.lifecycle(
                        "[bichal.jvmModule] '$name' ${if (effectiveAddToRuntime) "enabled" else "disabled"} " +
                                "via -P$RUNTIME_OVERRIDE_PREFIX$name$RUNTIME_OVERRIDE_SUFFIX " +
                                "(TOML declares add_to_runtime=$declaredAddToRuntime for '${sc.current.version}')."
                    )
                }
                OptionalJvmModule(
                    name = name,
                    enablePreview = optional("jvm.modules.$name.enable_preview", "false").toBoolean(),
                    addModules = optional("jvm.modules.$name.add_modules", ""),
                    enableNativeAccess = resolveNativeAccessTarget(
                        optional("jvm.modules.$name.enable_native_access", "")
                    ),
                    addToRuntime = effectiveAddToRuntime,
                )
            }

            val fabric = sc.current.project.endsWith("-fabric")
            return ModBuildProperties(
                modId = req("mod.id"),
                modVersion = req("mod.version"),
                modGroup = req("mod.group"),
                currentVersion = sc.current.project,
                requiredJava = requiredJava,
                // A Fabric node of a version NeoForge never released has no NeoForge build.
                neoVersion = if (fabric) optional("neo_version") else req("neo_version"),
                mcVersion = req("minecraft_version"),
                parchmentVersion = optional("parchment_mappings_version"),
                junitVersion = req("dependencies.junit"),
                jvmModules = jvmModules,
                natives = NativeLibrarySpec.from(tables),
                publishPlatforms = TomlBlockReader.parseList(TomlBlockReader.find(tables, "publish")?.entries?.get("platforms")),
                loader = when {
                    fabric -> BichalSettingsPlugin.FABRIC
                    parsed < FIRST_NEOFORGE -> FORGE
                    else -> BichalSettingsPlugin.NEOFORGE
                },
                fabricLoaderVersion = if (fabric) optional("fabric_loader_version").ifEmpty { req("fabric.loader_version") } else "",
                fabricApiVersion = if (fabric) req("fabric_api_version") else "",
            )
        }

        /**
         * Resolves [key] from a fresh parse of the merged stonecutter.properties.toml:
         * dotted keys ("mod.version") from their table, plain keys from the active
         * ["<version>"] block.
         *
         * Stonecutter's own `properties` reader caches the parsed file for the
         * lifetime of the Gradle daemon, so after editing the TOML it kept serving
         * the previous values (e.g. stale version ranges in the built jar) until
         * the daemon restarted. Reading the file here avoids that.
         */
        internal fun freshProperty(project: Project, key: String): String? {
            val tables = TomlBlockReader.parse(project.rootProject.file("stonecutter.properties.toml"))
            if (tables.isEmpty()) return null
            if (key.contains('.')) {
                val table = TomlBlockReader.find(tables, *key.substringBeforeLast('.').split('.').toTypedArray())
                return table?.entries?.get(key.substringAfterLast('.'))
            }
            val sc = project.extensions.findByType(StonecutterBuildExtension::class.java) ?: return null
            return TomlBlockReader.find(tables, sc.current.version)?.entries?.get(key)
        }

        /** The value of [key]: [freshProperty], else what Stonecutter has for it (a string, an integer or a boolean). */
        private fun lookup(project: Project, sc: StonecutterBuildExtension, key: String): String? =
            freshProperty(project, key)
                ?: sc.properties.getOrNull<String>(key)
                ?: sc.properties.getOrNull<Long>(key)?.toString()
                ?: sc.properties.getOrNull<Boolean>(key)?.toString()

        private fun missing(sc: StonecutterBuildExtension, key: String): Nothing =
            error("Property '$key' is missing in 'stonecutter.properties.toml' for active target '${sc.current.version}'.")

        /** Finds [jvm.modules.<name>] table names among already-parsed tables. */
        private fun discoverModuleNames(tables: List<TomlBlockReader.Table>): Set<String> =
            tables.asSequence()
                .filter { it.path.size == 3 && it.path[0] == "jvm" && it.path[1] == "modules" }
                .map { it.path[2] }
                .toSet()

        /**
         * Interprets `enable_native_access`: "true"/"false" as a convenience for the
         * common case (maps to "ALL-UNNAMED" / disabled), anything else is used
         * verbatim as the `--enable-native-access=<value>` target -- covers the real
         * TOML shape (`enable_native_access = "ALL-UNNAMED"`) as well as a
         * comma-separated module list, without a silent-false trap for either.
         */
        private fun resolveNativeAccessTarget(raw: String): String = when (raw.trim().lowercase()) {
            "", "false" -> ""
            "true" -> "ALL-UNNAMED"
            else -> raw.trim()
        }
    }

    /** Whether any optional module needs --enable-preview. */
    fun anyModuleNeedsPreview(): Boolean = jvmModules.values.any { it.enablePreview }

    /** Reads a mandatory property for the Stonecutter node being built. */
    fun req(project: Project, key: String): String {
        val sc = project.extensions.getByType(StonecutterBuildExtension::class.java)
        return lookup(project, sc, key) ?: missing(sc, key)
    }

    /** Reads an optional property for the Stonecutter node being built. */
    fun optional(project: Project, key: String, default: String = ""): String =
        lookup(project, project.extensions.getByType(StonecutterBuildExtension::class.java), key) ?: default
}
