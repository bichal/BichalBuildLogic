# CI

## Of a mod

A mod's `ci.yml` calls `mod-ci.yml`, which reads what to do from the mod's TOML:

| Job | Does |
|---|---|
| plan | what to build and on which machines. Stops if compiled files are committed, and warns if the [shared files](Shared-files-and-licenses.md) are out of date. The tag of [an alpha or beta](Publishing.md#alphas-and-betas) gives the checkout its version, here and in the jobs below |
| natives | [each native library](Native-libraries.md) on each platform, with its tests. Not run if the sources are those of a build of `main` |
| build | every Minecraft version with its tests, which must find the native libraries, then a look inside every jar: natives, licenses, sources |
| maven | on a tag, with `[publish] maven_pages = true`: the mod's Maven repository, on its `gh-pages` branch |
| release | [publishes](Publishing.md) on a `v*` tag. On any other push, a dry run that leaves the pages it would write in the `release-preview` artifact |

Commits that only change documentation do not run it. What Gradle downloads is cached by the versions, plugins and
Gradle it needs.

`descriptions.yml` renders the README for the sites, and updates Modrinth's on a tag. `publish.yml`, run by hand, uploads
the files of an existing release again to a site that failed.

## Of this repository

| Workflow | Runs | Does |
|---|---|---|
| `publish.yml` | on every push | builds and tests; on `main`, publishes these pages; on a `v*` tag, publishes the plugins |
| `mods.yml` | by hand, and to check on a push | one action for the mods chosen: `check`, `sync`, `build`, `compat`, `release`, `wiki` or `token` |
| `versions.yml` | by hand | the versions NeoForge and Fabric have published |
| `join-test.yml`, `perf-test.yml` | by hand | [checks on real games](Checks-on-real-games.md) |
| `mod-*.yml` | when called | the pipeline of the mods |

In `mods.yml`, `mods` takes keys of `mods.toml` and `exclude` leaves some out. `build` runs the whole pipeline of a mod
against the current commit, without publishing. `release` tags the version in each mod's TOML, and its `docs/wiki` goes to
its GitHub wiki; with `channel` at `beta` or `alpha` it tags the next one of that version, and leaves the wiki alone.
`wiki` does only that. GitHub only gives a wiki its repository once someone writes its first page, so
that one is made by hand.

## Steps they share

`.github/actions/` has the steps several workflows need: the JDKs and Gradle's caches (`gradle-env`), a screen for game
clients (`virtual-display`), dependencies built from their sources (`source-dependencies`), the Maven repository
(`maven-pages`) and the wiki (`publish-wiki`). Anything with more logic than that is a command of `bichal ci`, which can
be tested without pushing.
