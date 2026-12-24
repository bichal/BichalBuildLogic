# The bichal tool

`./bichal` on Linux and macOS, `bichal` on Windows. It needs Python 3.11, and `markdown-it-py` only to publish.

`MOD` is a path, or a key of `mods.toml` with a checkout next to this repository (or in `BICHAL_MODS_DIR`). Without one,
it is the current directory.

| Command | Does |
|---|---|
| `bichal mods` | lists the mods, their checkouts and whether they are in sync |
| `bichal new DIR --id ID` | writes a new mod: TOML, build script, main class, README, changelog and the shared files |
| `bichal sync [MOD...]` | writes the [shared files](Shared-files-and-licenses.md) into them (`--all`, `--diff`) |
| `bichal check [MOD...]` | reports what `sync` would change, and exits with 1 if anything |
| `bichal vendor [MOD...]` | fetches the [third-party sources](Native-libraries.md#third-party-sources) |
| `bichal versions ...` | [Minecraft versions](Minecraft-versions.md): what is built, a few of them only, the cache |
| `bichal release MOD --push` | checks the changelog, the tree and the shared files, then pushes the tag `v<version>`, which CI [publishes](Publishing.md). `--beta` or `--alpha`: the next [beta or alpha](Publishing.md#alphas-and-betas) of that version |
| `bichal publish ...` | [the publisher](Publishing.md#trying-it-without-publishing) |
| `bichal wiki MOD --to DIR` | writes `docs/wiki` into a checkout of its GitHub wiki; without `--to`, checks its links |
| `bichal compat plan\|run` | [the versions a jar claims](Checks-on-real-games.md#other-versions-a-jar-claims), on the real thing |
| `bichal secrets` | copies the tokens of `.env` to GitHub (`--org`, `--dry-run`) |
| `bichal token-check` | can the sync tokens read, push and tag every mod that uses them? Changes nothing |
| `bichal doctor` | checks Python, git, gh, java, the tokens and the checkouts |
| `bichal ci ...`, `bichal maven-index` | steps of [the workflows](CI.md) |

## Tokens and settings

Copy `.env.example` to `.env`, which git ignores, and fill in what you use. It explains how to make each token.

| Name | For |
|---|---|
| `MODRINTH_TOKEN`, `CURSEFORGE_TOKEN` | publishing; `bichal secrets` gives them to every mod |
| `BICHAL_SYNC_TOKEN` | the *Mods* workflow, which reads and pushes the mods; only this repository gets it |
| `PANZER_SYNC_TOKEN` | the same for the mods whose `mods.toml` entry says `token = "PANZER_SYNC_TOKEN"`, of another organization |
| `GH_TOKEN` | GitHub releases made from your machine, instead of `gh auth login` |
| `BICHAL_MODS_DIR` | where the checkouts of the mods are |

`.env` is read from the current directory and from this repository, and `bichal publish` also reads the mod's. A real
environment variable wins over it.

## The list of mods

`mods.toml` has an entry per mod: its repository, and when they apply `folder` (the name of its checkout), `private`,
`token` and `ignored` (left out of "all").
