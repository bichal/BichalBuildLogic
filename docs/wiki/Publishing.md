# Publishing

`publishing/bichal_publish.py` releases every mod on GitHub, Modrinth and CurseForge, and writes its description on them.
[CI](CI.md) runs it.

## One description, three sites

A mod's **`README.md` is its only description**. Write it for players first;
wrap anything that only belongs on GitHub (building, releasing, repository
layout) in:

```markdown
<!-- publish:off -->
## Building
...
<!-- publish:on -->
```

For each site the publisher then:

| | GitHub | Modrinth | CurseForge |
|---|---|---|---|
| Source | `README.md` as is | README minus `publish:off` blocks | same, rendered to HTML |
| Relative links/images | work | made absolute (GitHub blob/raw URLs) | made absolute |
| Links to a dependency's GitHub repo | kept | its Modrinth page | its CurseForge page (CurseForge forbids links to other download sites) |
| Layout HTML (`<div align>`, `style=`) | partly | partly | unwrapped/dropped; table alignment kept |
| Updated by | git | `mod-description.yml` on the tag of each release (README pushes only render it) | `bichal publish curseforge`, and paste: see below |

The summary, the line under the name in lists of projects, is `[mod] description`: the same one the game shows in its list of
mods. Modrinth gets it with the description, and has room for 255 characters. On CurseForge and GitHub it is changed by hand.

CurseForge has no API for descriptions ([asked for](https://curseforge.ideas.aha.io/ideas/CF-I-6366)), and its
[terms](https://overwolf.com/legal/client/terms) (7.2) forbid "any robot, spider, crawler, scraper, or other automated means to
access" the platform otherwise. So nothing here signs in as you: a program that did would put the account, and its mods, at risk.
What is left takes a few seconds, and `bichal release` says when it is needed (the README is not that of the last release):

```bash
bichal publish curseforge --mod ../Celeris   # the HTML is in the clipboard, and the editor opens: source code, paste, save
```

Pictures need nothing: they are links to those of the `main` branch.

Things that render differently somewhere are reported as warnings
(`describe`/`check`): `style=` attributes, `<details>`, `<iframe>`, HTML inside
table rows, headings deeper than `####`.

## Release

On a `v*` tag, the mod's CI (`mod-ci.yml`) builds its jars and calls `mod-release.yml`:

- **GitHub release**: universal jar per Minecraft range, the per-system jars from
  `[publish] platforms` (`windows`, `linux`, `macos`: only that OS's natives; `java`:
  none), sources jars, `SHA256SUMS.txt`, and the changelog with a "which file" table.
- **Modrinth**: the universal jar per Minecraft range and loader, game versions,
  dependencies by project id, featured flag moved to the new version.
- **CurseForge**: the same jar, with display name `<version> <range>` (e.g. `0.2.2 1.21–1.21.6`),
  Minecraft versions, loader, `Java 17`/`21`/`25` and `Client`/`Server` tags all
  resolved against CurseForge's list first (an unknown one fails the release instead of
  being dropped), and dependencies by slug.

The build of Minecraft 1.20.1 is for Forge and NeoForge, and says so on both sites.

Version numbers follow `<version>-<range label>` (`0.2.0-1.21.(0-6)`, `0.2.0-1.21.1`), with `-fabric` at the end for
Fabric, whose files also depend on Fabric API.

A jar missing from what `[publish] platforms` promises stops the release before anything is uploaded. If one site fails,
the others still get theirs, and the mod's *Publish release* workflow finishes the job: it uploads the files of the GitHub
release to the site chosen. Re-running is safe for GitHub (assets replaced) and Modrinth (existing versions skipped).
CurseForge cannot say what it has, so choose it only if that upload failed.

## Alphas and betas

`[mod] version` is the version being worked on. Before it is finished, let people try it as often as you like, from the
same commit or a later one:

```bash
bichal release celeris --beta          # says what it would tag: v0.5.0-beta.1, then v0.5.0-beta.2, ...
bichal release celeris --beta --push   # tags it, and CI publishes it as a beta
bichal release celeris --alpha --push  # v0.5.0-alpha.1
bichal release celeris --push          # v0.5.0, when it is ready
```

Or *Actions → Mods*, action `release`, with `channel` at `beta` or `alpha`. There is nothing to edit or commit: the CI of
the tag gives its checkout the version of the tag.

| | Release | Alpha, beta |
|---|---|---|
| Modrinth, CurseForge | release | alpha or beta: launchers only offer it to those who ask for them |
| Featured on Modrinth | yes, instead of the one before | no, and the last release stays so |
| GitHub | latest release | pre-release |
| Maven repository | `<release>` and `<latest>` | `<latest>` only |
| Changelog | `docs/changelogs/<version>.md` | its own if there is one (`0.5.0-beta.1.md`), else that of the version; under a warning either way |
| Description in the game's list of mods | `[mod] description` | the same, after `BETA:` or `ALPHA:` and the warning |
| Description and summary on Modrinth, wiki | updated | left as they are |
| Dependencies with `ci_build_from_source` | refused: release them first | the last alpha or beta of them in their `maven` |

The warnings are in `[trial_warnings]` of `common.stonecutter.properties.toml`, one for betas and a sterner one for alphas.
A mod that declares the table has its own. On GitHub they are in a yellow box, and that of an alpha in a red one.

So when Tessera needs a Celeris that is not released yet, a beta of Celeris goes first (`bichal release` says so if there
is none), and the beta of Tessera takes it. It is in Celeris's Maven repository as soon as its CI ends, whatever the
sites take to approve the file. The CI writes its version as the dependency's `version` and as the start of its
`version_range`: for both loaders `0.5.0-beta.1` comes before `0.5.0`, so `"[0.5.0,)"` would not accept it.

## Configuration (`mod.stonecutter.properties.toml`)

```toml
[publish]
modrinth_id = "sQphaM3I"
curseforge_id = "1722411"
curseforge_slug = "celeris"          # optional, for links
platforms = ["windows", "linux", "macos", "java"]
client_side = "required"             # Modrinth sides; default from [mod] side
server_side = "required"

[publish.dependencies.celeris]
type = "required"
modrinth = "sQphaM3I"
curseforge = "celeris"               # CurseForge relations use the project slug
github = "bichal/Celeris"            # README links to it become the site's page

["1.21.1"]
game_versions = ["1.21", "1.21.1"]   # what this jar is published for
```

`minecraft_version_range` may start before `game_versions`, for a mod whose own build covers versions that are split
elsewhere: it loads there, but the sites offer another file for them.

Secrets: `MODRINTH_TOKEN`, `CURSEFORGE_TOKEN` (repository or organization
secrets, which each mod's ci.yml passes by name, never with `secrets: inherit`;
`bichal secrets` sets them from `.env`).
A site without a project id is skipped, and so is one whose token the repository does not have.

## Trying it without publishing

```bash
pip install markdown-it-py
./bichal publish preview --mod ../Celeris --out /tmp/celeris-preview
# open /tmp/celeris-preview/preview.html: Modrinth page, CurseForge page, GitHub release, upload table
./bichal publish publish --mod ../Celeris --dry-run --offline
```

In CI every push does the same and uploads the preview as the `release-preview` artifact.
