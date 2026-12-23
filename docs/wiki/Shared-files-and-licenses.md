# Shared files and licenses

## Shared files

`shared/manifest.toml` lists what every mod repository carries. `bichal sync` writes it, so change it here and not in a
mod.

| In each mod | Comes from |
|---|---|
| `gradlew`, `gradlew.bat`, `gradle/wrapper/` | this repository's own |
| `settings.gradle.kts`, `stonecutter.gradle.kts`, `gradle.properties`, `.gitattributes` | `shared/mod/` (the active version in `stonecutter.gradle.kts` stays the mod's) |
| `.github/workflows/ci.yml`, `descriptions.yml`, `publish.yml` | `shared/mod/`; they only call [the workflows here](CI.md), at the commit of the sync |
| `.gitignore` | the block between the markers; the rest is the mod's |
| `LICENSE`, `LICENSE-AGPL`, `LICENSE-CC`, `NOTICE` | [the licenses](#licenses) |
| the `<!-- bichal:license -->` and `<!-- bichal:footer -->` blocks of the README | the same |

It also deletes the files a mod used to have a copy of, which the manifest lists too.

A push to `main` that changes any of this checks every mod and reports what differs, and so does the CI of each mod.
Nothing is written until you ask for it: `bichal sync` in a checkout, or *Actions → Mods* with the action `sync`, which
commits to the `main` of each mod chosen. Every sync also moves the mod's CI to the current commit of this repository.

## Licenses

The common TOML says which licenses every mod has, and a mod may declare a whole `[legal]` table of its own:

```toml
[legal]
holder = "Bichal"
code = "AGPL-3.0-only"
assets = "CC-BY-NC-SA-4.0"
```

A mod lists the third-party code in its jar:

```toml
[legal.third_party]
components = ["zstd"]
```

From them `bichal sync` writes `LICENSE` (a summary), the full text of each license, `NOTICE` (the notice and license of
every component, as BSD and MIT require of binaries) and the blocks of the README. The build packs them in `META-INF/`
of every jar.

`legal/catalog.toml` has the licenses and components there are. A new one is an entry there and its text in `legal/`.
