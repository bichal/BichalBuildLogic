# Using it in a mod

`bichal new ../Shiny --id shiny` writes a mod that builds. This page explains what it wrote, and what else there is.

## Where Gradle finds it

Clone this repository next to the mod. Its folder can have any of the accepted names, in any case and with any
separators (`bichal-build-logic`, `BichalBuildLogic`, `panzer-build-logic`...), or be anywhere if
`BICHAL_BUILD_LOGIC_DIR` points at it. The mod's `settings.gradle.kts`, which is a [shared file](Shared-files-and-licenses.md),
includes that build and applies `bichal.settings`, which:

1. merges `common.stonecutter.properties.toml` with the mod's `mod.stonecutter.properties.toml` into
   `stonecutter.properties.toml` (generated, ignored by git);
2. applies Stonecutter and the Foojay toolchain resolver;
3. creates a project per [Minecraft version](Minecraft-versions.md) and loader, plus those of
   `[stonecutter] branches`;
4. checks the merged TOML and reports every problem at once.

In the merge, a table the mod declares replaces the common one of the same name. The `["<version>"]` tables are the
exception: they merge key by key.

## The plugins

| Plugin | For |
|---|---|
| `bichal.mod` | a mod for several loaders: each project gets the plugin of its loader |
| `bichal.neoforge-mod` | a NeoForge project (ModDevGradle) |
| `bichal.fabric-mod` | a Fabric project (Loom) |
| `bichal.neoforge-mod-example` | an example mod in the folder `example`, built against the mod itself for `vcs_version`. Its `neoforge.mods.toml` is filled in with the mod's values too |

They set up the game, the Java toolchain, the tests, the [JVM modules](#jvm-modules), the
[native libraries](Native-libraries.md), the metadata and the jars. `buildAndCollect` leaves every jar in
`build/libs/<version>/`: the universal one, one per system in `[publish] platforms`, and the sources.

A `build.gradle.kts` starts like this:

```kotlin
import net.bichal.gradle.BichalModExtension
import net.bichal.gradle.gameRuns
import net.neoforged.moddevgradle.dsl.NeoForgeExtension

plugins { id("bichal.mod") }

val modProps = extensions.getByType(BichalModExtension::class.java).props   // the merged TOML

pluginManager.withPlugin("net.neoforged.moddev") {
    configure<NeoForgeExtension> { gameRuns(project) }   // runClient and runServer
}
```

`gameRuns` gives them, and any other run of the mod, the directory `versions/<version>/run`. Call it before the mod
registers its own runs.

## The mod's TOML

| Table | Says |
|---|---|
| `[mod]` | `id`, `name`, `group`, `package`, `version`, `authors`, `description`, `side`, `issues`, `icon`, `banner`, `mod_menu` |
| `[stonecutter]`, `["<version>"]` | [Minecraft versions](Minecraft-versions.md) and loaders |
| `[depends_on.<id>]` | [other mods it needs](#dependencies-on-other-mods) |
| `[natives.<name>]`, `[vendor.<name>]` | [native libraries](Native-libraries.md) |
| `[jvm.modules.<name>]` | [sources for a JDK feature](#jvm-modules) |
| `[legal.third_party]` | [third-party code in the jar](Shared-files-and-licenses.md#licenses) |
| `[publish]` | [projects on each site, sides, dependencies](Publishing.md#configuration) |
| `[ci]` | `gradle_tasks` instead of `build buildAndCollect`; `display = true` when they open a game |
| `[compat]` | [the check on the other versions it claims](Checks-on-real-games.md) |

`neoforge.mods.toml` and `fabric.mod.json` are expanded with it: `${mod_<key>}` for every `[mod]` key, `${mod_license}`,
the version ranges, and `${<dependency>_version_range}`. In a mixin configuration there is only `${java}`, for its
`compatibilityLevel`.

`icon` (square) and `banner` (wide) are paths in the repository, such as `docs/media/logo.png`. They are packed as
`assets/<id>/icon.png` and `banner.png`, so the README, the sites and the jar use the same files. The icon goes to
Fabric's mod list and the banner to NeoForge's.

## Fabric

```toml
[stonecutter]
loaders = ["neoforge", "fabric"]
```

gives every Minecraft version a second project, `<version>-fabric`. Sources choose with the `fabric` and `neoforge`
constants of Stonecutter (`//? if fabric {`, `//? if fabric && >=26.1 {`), and each jar leaves out the metadata of the
other loader. Everything uses Mojang's names. Minecraft 1.21.x is obfuscated, so Loom remaps that jar; 26.x is not.

- `[fabric] loader_version` and the `fabric_api_version` of each version are in the common TOML.
- `[stonecutter] fabric_only = ["<version>"]` names the versions NeoForge never released.
- `[mod] mod_menu = true` compiles against the Mod Menu API of the version (`modmenu_version`), for the settings button.
- `-Pbichal.loaders=fabric` builds one loader only.
- Loom needs Gradle to run on Java 25.

## Dependencies on other mods

```toml
[depends_on.celeris]
version = "0.2.0"                                 # compiled against
version_range = "[0.2.0,)"                        # ${celeris_version_range}
artifact = "net.bichal.mods:celeris-{mc}"         # {mc}: the Minecraft version being built
maven = "https://bichal.github.io/Celeris/maven"
repo = "bichal/Celeris"
embed = true                                      # its jar goes inside this mod's
ci_build_from_source = true                       # until that version is released: CI builds its main branch
```

It comes from `mavenLocal()` if `publishToMavenLocal` put it there, else from `maven`.
`-Pbichal.celeris.maven=<url>` names another repository.

Without `ci_build_from_source`, that version has to be in its Maven repository. With it, only
[an alpha or beta](Publishing.md#alphas-and-betas) of this mod can come out, with one of the dependency.

### Inside the jar

A site can take days to approve a dependency, and until then nobody can play with the mod that needs it. With
`embed = true` players do not have to install it: its jar goes inside this one's, with ModDevGradle's jar-in-jar or
Loom's `include`, and the loader loads it from there. If several mods have it inside, it takes the newest. Keep the
dependency in `neoforge.mods.toml` and `fabric.mod.json`: the one inside meets it.

- A copy in the `mods` folder counts too. Fabric takes the newest of them all, but NeoForge always takes the one in the
  folder: if that is too old, the game stops at its error screen. Say what to do there, with `reason = "..."` in the
  dependency of `neoforge.mods.toml`.
- The per-system jars of `[publish] platforms` leave the native libraries of other systems out of it too.
- `bichal ci verify-jars` checks that it is there, and the sites get it as an embedded dependency.
- It has to cover every Minecraft version this mod's jar claims, or the loader refuses it on the others. Its
  `minecraft_version_range` may start before its own `game_versions` for that.

A dependency that needs JVM flags says so in a `META-INF/*-runtime-requirements.properties` (`jvm.args`), and the
NeoForge runs of the mod get them.

## JVM modules

Code that needs a preview or incubator feature of the JDK goes in a source set of its own, `src/<name>/java`:

```toml
[jvm.modules.vector]
add_modules = "jdk.incubator.vector"
enable_preview = true
add_to_runtime = true       # its runs get the flags too
```

It compiles against the mod and is packed in the same jar. Where the API changed between JDKs, a source keeps both
versions in a `//? >=25 {` block, whose condition is the version of the JDK. `-Pbichal.jvmModule.vector.enabled=false` leaves the flags out of one
run, to try what happens without them.

## When a build fails right after the TOML changed

`stonecutter.properties.toml` is only written when its content changes. If the build fails then and works on a retry,
something held the file, usually an antivirus on Windows. The build already retries for a while before it gives up.
