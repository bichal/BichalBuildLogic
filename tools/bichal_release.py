"""What `bichal release` tags: a mod's [mod] version, or an alpha or a beta of it.

[mod] version is the version being worked on. The tag v<version> releases it; v<version>-beta.<n> and
v<version>-alpha.<n> let people try it before that, as often as needed and without a commit: the CI of such a tag
puts its version in the TOML of the checkout (`bichal ci tag-version`) before anything reads it.

What a mod needs from another that is not released either (`ci_build_from_source`) works the same way: an alpha or beta
takes the last alpha or beta of it, which has the native libraries of every system. A build of its sources in the CI of
this mod only has those of Linux.
"""
from __future__ import annotations

import re
import urllib.error
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

from bichal_mod import MOD_TOML, BichalError, Mod, version_order

RELEASE, BETA, ALPHA = "release", "beta", "alpha"
CHANNELS = (RELEASE, BETA, ALPHA)
_TRIAL = re.compile(r"(?P<version>.+)-(?P<channel>alpha|beta)\.(?P<number>\d+)")


def channel(version: str) -> str:
    """How the sites call a version: "release", "beta" or "alpha"."""
    v = version.lower()
    if "alpha" in v:
        return ALPHA
    return BETA if "beta" in v or "rc" in v or "pre" in v else RELEASE


def trial_of(version: str) -> str | None:
    """The version that an alpha or beta made by `bichal release` is of; None for any other."""
    m = _TRIAL.fullmatch(version)
    return m["version"] if m else None


def next_version(mod: Mod, wanted: str, tags: set[str]) -> str:
    """The version to tag: [mod] version, or the next alpha or beta of it after those in `tags`."""
    if f"v{mod.version}" in tags:
        raise BichalError(f"{mod.name} {mod.version} is out already: give [mod] version the next one")
    if wanted == RELEASE:
        return mod.version
    if channel(mod.version) != RELEASE:
        raise BichalError(f"[mod] version is {mod.version}, which is no finished version: `--{wanted}` counts them itself, "
                          "from the version they lead to")
    prefix = f"v{mod.version}-{wanted}."
    numbers = [int(tag[len(prefix):]) for tag in tags if tag.startswith(prefix) and tag[len(prefix):].isdigit()]
    return f"{mod.version}-{wanted}.{max(numbers, default=0) + 1}"


def changelog(root: Path, version: str) -> Path | None:
    """docs/changelogs/<version>.md. An alpha or beta without one has that of the version it is of."""
    files = [root / "docs" / "changelogs" / f"{name}.md" for name in (version, trial_of(version)) if name]
    return next((f for f in files if f.is_file()), None)


def changelog_text(root: Path, version: str) -> str:
    """The changelog as the sites get it; "" without one."""
    file = changelog(root, version)
    return file.read_text(encoding="utf-8").strip() + "\n" if file else ""


def trial_warning(mod: Mod, version: str, issues_url: str = "") -> str:
    """What goes over the changelog of an alpha or beta, from [trial_warnings]; "" for any other version."""
    m = _TRIAL.fullmatch(version)
    if not m:
        return ""
    if not (text := mod.config.get("trial_warnings", {}).get(m["channel"])):
        raise BichalError(f"[trial_warnings] {m['channel']} is missing: what players are told about {version}")
    report = f" [Tell us if something is wrong]({issues_url})." if issues_url else ""
    return f"**{m['channel'].capitalize()} {m['number']} of {m['version']}.** {text}{report}"


def unreleased(mod: Mod) -> dict[str, dict]:
    """The mods it needs a version of that is not out yet. One without a Maven repository has nowhere else to come from."""
    return {dep_id: dep for dep_id, dep in mod.depends_on.items() if dep.get("ci_build_from_source") and dep.get("maven")}


def newest_trial(mod: Mod, dep: dict) -> str | None:
    """The last alpha or beta of the version it needs of a dependency, in the dependency's Maven repository."""
    group, name = dep["artifact"].split(":")[:2]
    name = name.replace("{mc}", mod.stonecutter_versions[0])
    url = f"{dep['maven'].rstrip('/')}/{group.replace('.', '/')}/{name}/maven-metadata.xml"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            listed = [node.text or "" for node in ElementTree.fromstring(response.read()).iterfind("versioning/versions/version")]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise BichalError(f"{url}: HTTP {e.code}") from e
    except (OSError, ElementTree.ParseError) as e:
        raise BichalError(f"{url}: {e}") from e
    return max((v for v in listed if trial_of(v) == dep["version"]), key=version_order, default=None)


def problems(mod: Mod, version: str) -> list[str]:
    """What keeps `version` from being published."""
    found = []
    if not changelog(mod.root, version):
        found.append(f"docs/changelogs/{version}.md does not exist")
    for dep_id, dep in unreleased(mod).items():
        if channel(version) == RELEASE:
            found.append(f"it needs {dep_id} {dep['version']}, which [depends_on.{dep_id}] ci_build_from_source says is not "
                         f"released: release that first, then remove the line")
        elif not newest_trial(mod, dep):
            found.append(f"it needs {dep_id} {dep['version']}, which has no alpha or beta in {dep['maven']} yet: "
                         f"`bichal release {dep_id} --beta --push` first")
    return found


def last_release(tags: set[str]) -> str | None:
    """The newest tag of `tags` that is of a finished version."""
    return max((t for t in tags if re.fullmatch(r"v\d[\d.]*", t)), key=version_order, default=None)


def set_values(file: Path, values: dict[tuple[str, str], str]) -> None:
    """Writes values, by table and key, over those a TOML file has."""
    lines, left, table = file.read_text(encoding="utf-8").splitlines(keepends=True), dict(values), ""
    for i, line in enumerate(lines):
        if header := re.match(r"\s*\[+\s*([^\]]+?)\s*\]", line):
            table = header[1]
        elif (key := re.match(r"\s*([\w-]+)\s*=", line)) and (table, key[1]) in left:
            value = left.pop((table, key[1]))
            lines[i] = re.sub(r"=\s*(\"[^\"]*\"|'[^']*'|[^\s#]+)", lambda _: f"= {value}", line, count=1)
    if left:
        raise BichalError(f"{file.name}: no {', '.join(f'[{table}] {key}' for table, key in left)}")
    file.write_text("".join(lines), encoding="utf-8")


def apply_tag(mod: Mod, tag: str) -> str:
    """Gives the checkout the version of `tag`, [mod] version or an alpha or beta of it, and an alpha or beta those it needs."""
    version = tag.removeprefix("v")
    if version == mod.version:
        return version
    if trial_of(version) != mod.version:
        raise BichalError(f"tag {tag} is neither v{mod.version} ([mod] version) nor an alpha or beta of it, "
                          f"such as v{mod.version}-beta.1")
    values = {("mod", "version"): f'"{version}"'}
    for dep_id, dep in unreleased(mod).items():
        if trial := newest_trial(mod, dep):
            table = f"depends_on.{dep_id}"
            values |= {(table, "version"): f'"{trial}"', (table, "version_range"): f'"[{trial},)"',
                       (table, "ci_build_from_source"): "false"}
    set_values(mod.root / MOD_TOML, values)
    return version
