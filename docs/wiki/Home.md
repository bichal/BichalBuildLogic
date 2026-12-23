# Bichal Build Logic

Everything the NeoForge and Fabric mods of bichal share: the Gradle build, the licenses, the CI pipeline, the release
publisher and the files every mod repository carries. Something that changes here changes for every mod.

A mod's repository keeps its sources, a `mod.stonecutter.properties.toml` that describes it, and a `build.gradle.kts`
with whatever only that mod does.

| Page | About |
|---|---|
| [Using it in a mod](Using-it-in-a-mod.md) | the plugins, the mod's TOML, Fabric, runs, dependencies on other mods, JVM modules |
| [Minecraft versions](Minecraft-versions.md) | the version matrix, what a mod claims, working on a few versions |
| [Native libraries](Native-libraries.md) | C and C++ libraries in the jar, their third-party sources, the JNI check |
| [The bichal tool](The-bichal-tool.md) | the command line, its tokens and settings |
| [Shared files and licenses](Shared-files-and-licenses.md) | what `bichal sync` keeps the same in every repository |
| [CI](CI.md) | what runs on each push, and the workflows of this repository |
| [Checks on real games](Checks-on-real-games.md) | real servers and clients: claimed versions, joining, tick times |
| [Publishing](Publishing.md) | GitHub releases, Modrinth and CurseForge |

## What is where

| Path | Holds |
|---|---|
| `src/main/kotlin/*.gradle.kts` | the convention plugins a mod applies |
| `src/main/kotlin/net/bichal/gradle/` | what they are made of |
| `common.stonecutter.properties.toml` | the configuration every mod starts from: licenses, version matrix, Fabric Loader |
| `gradle/libs.versions.toml` | versions of the Gradle plugins and libraries |
| `mods.toml` | the mods built on this repository |
| `shared/` | the files every mod carries (`manifest.toml` lists them) and the template of a new mod |
| `legal/` | license texts and the catalog of third-party components |
| `tools/`, `bichal`, `bichal.cmd` | the `bichal` tool |
| `publishing/` | the release publisher |
| `.github/workflows/`, `.github/actions/` | the pipeline of every mod, and the workflows of this repository |

## Working on this repository

```bash
./gradlew build                                  # the plugins and their tests (Gradle needs Java 25)
python3 -m unittest discover -b -s tools         # the bichal tool
python3 -m unittest discover -b -s publishing    # the publisher (needs markdown-it-py)
```

A mod includes the checkout next to it, so a change is live in its next local build. Its CI uses the commit the last
`bichal sync` pinned.

A `v*` tag publishes the plugins to `https://bichal.github.io/BichalBuildLogic/maven`. These pages live in `docs/wiki`,
and a push to `main` publishes them here.
