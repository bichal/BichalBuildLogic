"""`bichal versions`: which Minecraft versions each mod builds, and the local
download cache they share.

Every mod takes its versions from the common TOML's profile, with the same
Minecraft and NeoForge builds, so each version is downloaded and decompiled
once per machine (in the Gradle user home) whatever the number of mods. On top
of that, a checkout can work on a few versions only (`use`): Gradle then
registers just those, so neither the build nor an IDE sync touches the others.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from bichal_mod import BUILD_LOGIC, COMMON_TOML, FABRIC, NEOFORGE, Mod, BichalError, is_forge, java_for, open_url, read_toml, version_order

LOCAL_FILE = Path(".bichal") / "versions"


def gradle_home() -> Path:
    return Path(os.environ.get("GRADLE_USER_HOME") or Path.home() / ".gradle")


def matrix(build_logic: Path = BUILD_LOGIC) -> list[dict]:
    """The common TOML's version blocks that a profile has, oldest first."""
    common = read_toml(build_logic / COMMON_TOML)
    versions = []
    for profile in common.get("stonecutter", {}).get("profiles", {}).values():
        versions += [v for v in profile.get("versions", []) if v not in versions]
    rows = []
    for v in sorted(versions, key=version_order):
        block = common.get(v, {})
        mc = block.get("minecraft_version", v)
        rows.append({"version": v, "minecraft": mc, "neoforge": block.get("neo_version", "?"),
                     "java": java_for(mc)})
    return rows


def neoforge_cache() -> dict[str, Path]:
    """The NeoForge versions Gradle downloaded, and Forge ones, and the directory it keeps each in."""
    files = gradle_home() / "caches" / "modules-2" / "files-2.1"
    found = [p for loader in ("net.minecraftforge/forge", "net.neoforged/neoforge") for p in (files / loader).glob("*/")]
    return {p.name: p for p in sorted(found, key=lambda p: version_order(p.name))}


# --------------------------------------------------------------------------- per mod


def local_subset(mod: Mod) -> list[str] | None:
    path = mod.root / LOCAL_FILE
    if not path.is_file():
        return None
    values = []
    for line in path.read_text(encoding="utf-8").splitlines():
        values += [v.strip() for v in line.split("#")[0].split(",") if v.strip()]
    return values or None


def active(mod: Mod) -> str | None:
    script = mod.root / "stonecutter.gradle.kts"
    if not script.is_file():
        return None
    m = re.search(r'^stonecutter active "([^"]+)"', script.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def gradlew(mod: Mod, *tasks: str) -> None:
    script = mod.root / ("gradlew.bat" if os.name == "nt" else "gradlew")
    if not script.is_file():
        raise BichalError(f"{mod.name}: no Gradle wrapper (run `bichal sync` first)")
    command = [str(script), *tasks, "--console=plain"]
    if os.name != "nt":
        command.insert(0, "sh")
    print(f"{mod.name}: {' '.join(['gradlew', *tasks])}")
    result = subprocess.run(command, cwd=mod.root)
    if result.returncode != 0:
        raise BichalError(f"{mod.name}: Gradle failed ({' '.join(tasks)})")


def use(mod: Mod, versions: list[str], switch: bool = True) -> str:
    unknown = [v for v in versions if v not in mod.available_versions]
    if unknown:
        raise BichalError(f"{mod.name} cannot build {unknown}; it can build {mod.available_versions}")
    first = versions[0] if NEOFORGE in mod.loaders_of(versions[0]) else f"{versions[0]}-{FABRIC}"
    if switch and active(mod) != first:
        # Stonecutter rewrites the sources for the new active version; it needs
        # every version registered for that, so the subset is written after.
        (mod.root / LOCAL_FILE).unlink(missing_ok=True)
        gradlew(mod, f"-Pstonecutter.versions={','.join(versions)}", f"Set active project to {first}")
    (mod.root / LOCAL_FILE).parent.mkdir(exist_ok=True)
    (mod.root / LOCAL_FILE).write_text(",".join(versions) + "\n", encoding="utf-8")
    return f"{mod.name}: works on {', '.join(versions)} (active {active(mod)}); `bichal versions all` restores every version"


def use_all(mod: Mod, reset: bool = True) -> str:
    (mod.root / LOCAL_FILE).unlink(missing_ok=True)
    vcs = mod.config.get("stonecutter", {}).get("vcs_version")
    if reset and vcs and active(mod) != vcs:
        gradlew(mod, "Reset active project")
    return f"{mod.name}: builds every version again ({', '.join(mod.stonecutter_versions)}), active {active(mod)}"


def prefetch(mods: list[Mod], versions: list[str] | None) -> list[str]:
    """Downloads and decompiles each version once, through the first mod that
    builds it for NeoForge; the other mods then find it in the shared Gradle cache."""
    wanted = versions or [row["version"] for row in matrix()]
    done, report = set(), []
    for mod in mods:
        mine = [v for v in wanted if v in mod.available_versions and v not in done and NEOFORGE in mod.loaders_of(v)]
        if not mine:
            continue
        gradlew(mod, f"-Pstonecutter.versions={','.join(mine)}",
                *[f":{v}:createMinecraftArtifacts" for v in mine])
        done.update(mine)
        report.append(f"{mod.name}: prepared {', '.join(mine)}")
    missing = [v for v in wanted if v not in done]
    if missing:
        report.append(f"no mod builds {', '.join(missing)} for NeoForge")
    return report


def dir_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def stale_neoforge() -> list[str]:
    used = {row["neoforge"] for row in matrix()}
    return [v for v in neoforge_cache() if v not in used]


def clean(stale: list[str], dry_run: bool) -> list[str]:
    report = []
    for v in stale:
        path = neoforge_cache()[v]
        report.append(f"{'would remove' if dry_run else 'removed'} NeoForge {v} ({human(dir_size(path))})")
        if not dry_run:
            shutil.rmtree(path, ignore_errors=True)
    return report


@dataclasses.dataclass
class Row:
    version: str
    minecraft: str
    neoforge: str
    java: int
    cached: bool
    mods: dict[str, str]  # mod name -> "builds" / "excluded" / "local" / "-"


def table(mods: list[Mod]) -> list[Row]:
    rows, downloaded = [], neoforge_cache()
    for m in matrix():
        states = {}
        for mod in mods:
            subset = local_subset(mod)
            v = m["version"]
            if v not in mod.available_versions:
                state = "-"
            elif subset is not None:
                state = "local" if v in subset or v == active(mod) else "skipped"
            else:
                state = "builds" if v in mod.stonecutter_versions else "excluded"
            states[mod.name] = state
        rows.append(Row(m["version"], m["minecraft"], m["neoforge"], m["java"], m["neoforge"] in downloaded, states))
    return rows


# --------------------------------------------------------------------------- NeoForge releases

NEOFORGE_METADATA = "https://maven.neoforged.net/releases/net/neoforged/neoforge/maven-metadata.xml"
NEOFORGE_OF_FORGE_METADATA = "https://maven.neoforged.net/releases/net/neoforged/forge/maven-metadata.xml"  # 1.20.1's
FORGE_METADATA = "https://maven.minecraftforge.net/net/minecraftforge/forge/maven-metadata.xml"


def minecraft_of(neoforge: str) -> str:
    """NeoForge's numbering: 21.4.x is Minecraft 1.21.4 (21.0.x: 1.21), 26.1.0.x is 26.1, 26.1.1.x is 26.1.1."""
    nums = [int(n) for n in re.findall(r"\d+", neoforge.split("-")[0])] + [0, 0]
    if nums[0] >= 26:
        return f"{nums[0]}.{nums[1]}" + (f".{nums[2]}" if nums[2] else "")
    return f"1.{nums[0]}" + (f".{nums[1]}" if nums[1] else "")


@dataclasses.dataclass
class Release:
    minecraft: str
    latest: str
    stable: str | None
    count: int


def neoforge_releases(metadata_xml: str) -> list[Release]:
    """Per Minecraft version (oldest first): the newest NeoForge build and the newest non-beta one."""
    groups: dict[str, list[str]] = {}
    for version in re.findall(r"<version>([^<]+)</version>", metadata_xml):
        groups.setdefault(minecraft_of(version), []).append(version)
    releases = []
    for mc in sorted(groups, key=version_order):
        versions = sorted(groups[mc], key=version_order)
        stable = [v for v in versions if "-" not in v]
        releases.append(Release(mc, versions[-1], stable[-1] if stable else None, len(versions)))
    return releases


def newest_loaders() -> dict[str, dict[str, list[str]]]:
    """What a player of each Minecraft version may have, for the builds of each loader: the newest NeoForge, which on
    1.20.1 and before is Forge, and NeoForge's own on 1.20.1; and Fabric API. As bichal_game.loader_installer names them."""
    neoforge = {r.minecraft: [r.stable or r.latest] for r in neoforge_releases(fetch(NEOFORGE_METADATA))}
    for prefix, xml in (("", fetch(FORGE_METADATA)), ("neoforge-", fetch(NEOFORGE_OF_FORGE_METADATA))):
        newest = {}
        for version in sorted(re.findall(r"<version>([^<]+)</version>", xml), key=version_order):
            minecraft = version.partition("-")[0]
            if is_forge(minecraft):
                newest[minecraft] = prefix + version
        for minecraft, version in newest.items():
            neoforge.setdefault(minecraft, []).append(version)
    return {NEOFORGE: neoforge, FABRIC: {mc: v[-1:] for mc, v in fabric_api_releases(fetch(FABRIC_API_METADATA)).items()}}


def fetch(url: str) -> str:
    try:
        with open_url(url) as response:
            return response.read().decode("utf-8")
    except OSError as e:
        raise BichalError(f"cannot read {url}: {e}") from e


def neoforge_table(since: str | None = None, metadata_xml: str | None = None) -> list[str]:
    """`bichal versions neoforge`: one line per Minecraft version from `since` (default 1.20) on."""
    in_matrix = {row["minecraft"]: row["neoforge"] for row in matrix()}
    floor = version_order(since or "1.20")
    lines = [f"{'minecraft':10} {'builds':>6}  {'newest':22} {'newest stable':16} matrix"]
    for r in neoforge_releases(metadata_xml if metadata_xml is not None else fetch(NEOFORGE_METADATA)):
        if version_order(r.minecraft) < floor:
            continue
        used = in_matrix.get(r.minecraft)
        note = "" if used is None else used + ("" if used in (r.latest, r.stable) else " (newer available)")
        lines.append(f"{r.minecraft:10} {r.count:>6}  {r.latest:22} {r.stable or '-':16} {note}".rstrip())
    return lines


# --------------------------------------------------------------------------- Fabric releases

FABRIC_API_METADATA = "https://maven.fabricmc.net/net/fabricmc/fabric-api/fabric-api/maven-metadata.xml"
FABRIC_LOADER_META = "https://meta.fabricmc.net/v2/versions/loader"
FABRIC_LOOM_METADATA = "https://maven.fabricmc.net/net/fabricmc/fabric-loom/maven-metadata.xml"


def fabric_api_releases(metadata_xml: str) -> dict[str, list[str]]:
    """Fabric API builds per Minecraft version (oldest build first): versions read
    `<api>+<minecraft>`, e.g. 0.116.7+1.21.1."""
    groups: dict[str, list[str]] = {}
    for version in re.findall(r"<version>([^<]+)</version>", metadata_xml):
        api, _, minecraft = version.partition("+")
        if minecraft and re.fullmatch(r"\d+(\.\d+)+", minecraft):
            groups.setdefault(minecraft, []).append(version)
    return {mc: sorted(v, key=lambda x: version_order(x.partition("+")[0])) for mc, v in groups.items()}


def fabric_table(since: str | None = None, api_xml: str | None = None, loader_json: str | None = None,
                 loom_xml: str | None = None) -> list[str]:
    """`bichal versions fabric`: newest Fabric API per Minecraft version from `since`
    (default 1.20) on, plus the newest stable Fabric Loader and Loom."""
    floor = version_order(since or "1.20")
    api = fabric_api_releases(api_xml if api_xml is not None else fetch(FABRIC_API_METADATA))
    loaders = json.loads(loader_json if loader_json is not None else fetch(FABRIC_LOADER_META))
    stable_loader = next((l["version"] for l in loaders if l.get("stable")), loaders[0]["version"] if loaders else "-")
    looms = [v for v in re.findall(r"<version>([^<]+)</version>",
                                   loom_xml if loom_xml is not None else fetch(FABRIC_LOOM_METADATA))
             if "SNAPSHOT" not in v]
    loom = sorted(looms, key=version_order)[-1] if looms else "-"
    lines = [f"fabric loader (newest stable): {stable_loader}", f"fabric loom (newest): {loom}",
             f"{'minecraft':10} {'builds':>6}  fabric api (newest)"]
    for mc in sorted(api, key=version_order):
        if version_order(mc) < floor:
            continue
        lines.append(f"{mc:10} {len(api[mc]):>6}  {api[mc][-1]}")
    return lines


# --------------------------------------------------------------------------- what a run on real games needs

def fabric_loader(config: dict, version: str) -> str:
    """The Fabric Loader the build for `version` is made with."""
    return config.get(version, {}).get("fabric_loader_version") or config["fabric"]["loader_version"]


def targets(versions: list[str]) -> list[dict]:
    """The builds `versions` names, for the workflows that run real games (join-test.yml, perf-test.yml): everything
    their tools are told about the version."""
    common = read_toml(BUILD_LOGIC / COMMON_TOML)
    known = {row["version"]: row for row in matrix()}
    unknown = [v for v in versions if v not in known]
    if unknown:
        raise BichalError(f"{unknown} are not in the version matrix {list(known)}")
    return [{**known[v], "fabric_loader": fabric_loader(common, v),
             "fabric_api": common[v].get("fabric_api_version", "")} for v in versions]
