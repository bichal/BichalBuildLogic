# Minecraft versions

Every mod builds from one version matrix, in `common.stonecutter.properties.toml`: for each version, the builds of
Minecraft, NeoForge, Parchment, Fabric API and Mod Menu. As all mods compile against the same ones, a version is
downloaded and decompiled once per machine, whatever the number of mods.

| Version | NeoForge | Java |
|---|---|---|
| `1.20.1` | Forge 47.4 | 17 |
| `1.20.4` | 20.4 | 17 |
| `1.20.6` | 20.6 | 21 |
| `1.21.1` | 21.1 | 21 |
| `1.21.10` | 21.10 | 21 |
| `1.21.11` | 21.11 | 21 |
| `26.1` | 26.1 | 25 |
| `26.4` | 26.4 | 25 |

## What a mod builds and claims

A mod picks a profile and says for each version what its jar runs on. `bichal` has those from 1.21.1 on, and
`bichal_1_20` those of 1.20 too. `26.4` is in neither yet: a mod adds it with `extra_versions = ["26.4"]`.

```toml
[stonecutter]
profile = "bichal"
exclude_versions = ["26.1"]          # not ported yet
vcs_version = "1.21.1"               # the version the committed sources are written for

["1.21.10"]
minecraft_version_range = "[1.21.7,1.21.11)"
neo_version_range = "[21.7,21.11)"
game_versions = ["1.21.7", "1.21.8", "1.21.9", "1.21.10"]   # what the jar is published for
```

Claim only what [bichal compat](Checks-on-real-games.md#the-versions-a-jar-claims) passes on.

`extra_versions` adds versions to the profile, and `versions = [...]` replaces it. Any key of the matrix can be set in
the mod's block too, at the price of another download.

## 1.20.x

- NeoForge began on 1.20.1 as a copy of Forge that runs its mods. So that build is made for Forge
  (`bichal.forge-mod`), its jar has a `mods.toml`, and it is published for both. Forge runs the game under other names,
  and the jar is remapped to them as Fabric's is.
- Sources are written for NeoForge. `[stonecutter.replace.forge_*]` in the common TOML turns its packages into Forge's,
  and `new ResourceLocation(...)` stands in for the factory methods of 1.21. What else differs goes in a comment such as
  `//? if neoforge && <1.20.2 {`.
- A `neoforge.mods.toml` becomes the `mods.toml` those versions read, with the `mandatory` they ask of each dependency.
- NeoForge has a build for ModDevGradle from 20.4 on, so the one of 1.20.4 serves 1.20.2 and 1.20.3 as well.
- Up to 1.20.4 the game runs on Java 17, and so does the mod: Stonecutter leaves out what needs more
  (`[jvm.modules.<name>] min_java`).
- Forge brings no MixinExtras.

## Working on a few of them

| | |
|---|---|
| `./gradlew build -Pstonecutter.versions=1.21.10` | one run; it may name an excluded version |
| `bichal versions use 1.21.10` | this checkout: Gradle and the IDE configure, download and build only that (`--mod velox` for another one) |
| `bichal versions all` | every version again |
| `bichal versions` | per mod, what it builds, skips here and excludes, and what is downloaded |
| `bichal versions prefetch 26.1` | downloads and decompiles a version ahead of time |
| `bichal versions status`, `clean --yes` | how much it all takes, and removing the NeoForge builds no mod uses any more |

`use` writes `.bichal/versions`, which git and CI ignore. The version Stonecutter has active is always configured.

## Adding or bumping one

1. `bichal versions neoforge` and `bichal versions fabric` list what is published, next to what the matrix has. The
   *Versions* workflow does the same from GitHub.
2. Change its `["<version>"]` block in `common.stonecutter.properties.toml`, and the profile for a new one.
3. Try it before any mod claims it: *Actions → Mods*, action `build`, with that version. It may be one the mod still
   excludes, and such a run never publishes.
