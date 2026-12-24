"""`bichal compat`: checks a mod's release jars on every Minecraft version they
claim (``game_versions`` in its ["<version>"] blocks), on a real dedicated server
of each version and of each loader the jar is for.

One jar per build serves several Minecraft versions (e.g. the 1.21.1 build for
1.21 - 1.21.6). Instead of trusting that, ``compat`` installs the server of every
claimed version, puts the built jar (and its dependencies' jars) in ``mods/`` and
runs the mod's own check, configured in its TOML:

    [compat]
    jvm_args = ["-Dvelox.parity=true"]   # what makes the mod run its check
    report = "velox-parity.txt"          # written in the server directory; first line ends with PASS
    timeout_minutes = 15
    server_properties = ["level-type=minecraft\\:flat", ...]

Without `report` (a library such as Celeris, with no check of its own) the run
is a smoke test: the server must start with the jar ("Done"), then stop cleanly.

A client-only mod (`side = "client"`) is run in a real game client instead
(bichal_launcher.Client), under Xvfb when there is no display. Its check must stop
the client and write `report` in the game directory:

    [compat]
    side = "client"
    jvm_args = ["-Dtessera.selftest=true", "-Xmx2G"]
    report = "tessera-selftest.txt"
    client_options = ["onboardAccessibility:false", "narrator:0"]   # options.txt

The jars' own ranges of versions of Minecraft and the loader are widened for the run (that
claim is exactly what is being checked). A version whose jar fails to load,
crashes, does not stop or reports FAIL must not be claimed: a report that says
PASS does not make up for a game that then crashed or hung.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tomllib
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import bichal_game
import bichal_launcher
import bichal_versions
from bichal_mod import FABRIC, MOD_TOML, NEOFORGE, BichalError, Mod, java_env, java_for


def plan(mod: Mod, loaders: dict[str, dict[str, list[str]]], only: list[str] | None = None) -> list[dict]:
    """Per build: the Minecraft versions it claims, each with the loaders to run it on (bichal_versions.newest_loaders).

    `loader` is what bichal_game.install_server takes; `fabric_api`, the version of it that goes along."""
    if not mod.config.get("compat"):
        print(f"{mod.name}: no [compat] table, nothing to check")
        return []
    builds = []
    for name, version, loader in mod.builds:
        if only and version not in only:
            continue
        targets = []
        fabric_loader = bichal_versions.fabric_loader(mod.config, version) if loader == FABRIC else ""
        for mc in mod.config.get(version, {}).get("game_versions", [version]):
            if mc not in loaders[loader]:
                raise BichalError(f"{mod.name} {name}: claims {mc}, which has no {'Fabric API' if loader == FABRIC else 'NeoForge'}")
            for found in loaders[loader][mc]:
                on = {"loader": found, "fabric_api": ""} if loader == NEOFORGE \
                    else {"loader": bichal_game.FABRIC + fabric_loader, "fabric_api": found}
                targets.append({"minecraft": mc, **on, "java": java_for(mc)})
        builds.append({"build": name, "version": version, "targets": targets})
    return builds


def mod_jar(mod: Mod, build: dict) -> Path:
    jar = mod.root / "build" / "libs" / mod.version / f"{mod.id}-{mod.version}+{build['build']}.jar"
    if not jar.is_file():
        raise BichalError(f"{jar} not built (./gradlew buildAndCollect -Pstonecutter.versions={build['version']})")
    return jar


def dependency_config(dep: dict) -> dict:
    """The dependency's own TOML at the release the mod uses, or on its main branch when that one is not
    released yet (`ci_build_from_source`)."""
    url = f"https://api.github.com/repos/{dep['repo']}/contents/{MOD_TOML}"
    token = os.environ.get("GH_TOKEN", "").strip()
    for ref in (f"?ref=v{dep['version']}", ""):
        request = urllib.request.Request(url + ref, headers={"Accept": "application/vnd.github.raw"})
        if token:
            request.add_header("Authorization", f"token {token}")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return tomllib.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404 and ref:
                continue
            raise BichalError(f"{dep['repo']}: cannot read its {MOD_TOML}: HTTP {e.code}") from e
        except (OSError, ValueError) as e:
            raise BichalError(f"{dep['repo']}: cannot read its {MOD_TOML}: {e}") from e


def dependency_build(dep: dict, version: str, minecraft: str) -> str:
    """The dependency's build that claims `minecraft`, else the mod's build version.

    A player on 1.21.6 installs the dependency file made for 1.21.6, which need not
    be the one built alongside this jar (Celeris's 1.21.1 build, not its 1.21.10 one).
    """
    if not dep.get("repo"):
        return version
    for build, block in dependency_config(dep).items():
        if isinstance(block, dict) and minecraft in block.get("game_versions", []):
            return build
    return version


def dependency_jars(mod: Mod, build: dict, minecraft: str, work: Path) -> list[Path]:
    """Required mods' jars for `minecraft`: mavenLocal first (built from source), then their Maven repository."""
    jars, version = [], build["version"]
    of_loader = build["build"].removeprefix(version)  # "-fabric", or nothing
    for dep_id, dep in mod.depends_on.items():
        artifact = dep.get("artifact")
        if not artifact:
            continue
        # {mc} is the dependency's build that claims this Minecraft version.
        theirs = dependency_build(dep, version, minecraft) + of_loader
        group, name = artifact.split(":")[0], artifact.split(":")[1].replace("{mc}", theirs)
        rel = Path(*group.split(".")) / name / dep["version"] / f"{name}-{dep['version']}.jar"
        local = Path.home() / ".m2" / "repository" / rel
        if local.is_file():
            jars.append(local)
            continue
        if not dep.get("maven"):
            raise BichalError(f"{dep_id}: {rel.name} is not in mavenLocal, and [depends_on.{dep_id}] names no maven")
        jars.append(bichal_game.download(f"{dep['maven'].rstrip('/')}/{rel.as_posix()}", work / rel.name))
    return jars


_DEPENDENCY = re.compile(r"(\[\[dependencies\.[^\]]+\]\])(.*?)(?=\n\[|\Z)", re.S)


def widen_ranges(mods_toml: str) -> str:
    """Accept any version of Minecraft and the loader: the claim under test."""
    def fix(m: re.Match) -> str:
        body = m.group(2)
        if re.search(r'modId\s*=\s*"(minecraft|neoforge|forge)"', body):
            body = re.sub(r'versionRange\s*=\s*"[^"]*"', 'versionRange = "[0,)"', body)
        return m.group(1) + body
    return _DEPENDENCY.sub(fix, mods_toml)


def copy_widened(jar: Path, target: Path) -> None:
    with zipfile.ZipFile(jar) as src, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                data = widen_ranges(data.decode("utf-8")).encode("utf-8")
            elif info.filename == "fabric.mod.json":
                metadata = json.loads(data)
                metadata["depends"]["minecraft"] = "*"
                data = json.dumps(metadata).encode("utf-8")
            out.writestr(info, data)


def put_jars(mod: Mod, build: dict, minecraft: str, work: Path, mods: Path) -> None:
    """The mod's jar and its dependencies' in `mods`, accepting any Minecraft version."""
    mods.mkdir(parents=True, exist_ok=True)
    for jar in [mod_jar(mod, build), *dependency_jars(mod, build, minecraft, work)]:
        copy_widened(jar, mods / jar.name)


def verdict(report: Path, what: str, exit_code: int | None, game: Path, log: Path) -> tuple[bool, list[str]]:
    """Whether the mod's check passed: its report says PASS and the game then stopped by itself, without a crash."""
    if not report.is_file():
        return False, [f"no {report.name}: the {what} did not finish the check", *bichal_game.failure_lines(game, log)]
    lines = report.read_text(encoding="utf-8").splitlines()
    if not lines or not lines[0].rstrip().endswith("PASS"):
        return False, lines
    if exit_code is None:
        return False, [f"the {what} did not stop after the check", *lines]
    if exit_code != 0 or bichal_game.crash_reports(game):
        return False, [f"the {what} crashed (exit code {exit_code}) although its check passed", *lines,
                       *bichal_game.failure_lines(game, log)]
    return True, lines


def run(mod: Mod, build: dict, target: dict, work: Path) -> tuple[bool, list[str]]:
    """Runs the mod's check on `target`, in `work`; (passed, report lines)."""
    cfg = mod.config["compat"]
    if cfg.get("side") == "client":
        return run_client(mod, build, target, work)
    mc, loader = target["minecraft"], target["loader"]
    server = work / f"server-{mc}-{loader}"
    shutil.rmtree(server, ignore_errors=True)
    env = java_env(target["java"])
    command = bichal_game.install_server(server, mc, loader, target["fabric_api"], target["java"], work, cfg.get("jvm_args", []))
    bichal_game.write_server_files(server, cfg.get("server_properties", []))
    put_jars(mod, build, mc, work, server / "mods")

    timeout = 60 * int(cfg.get("timeout_minutes", 15))
    if not cfg.get("report"):
        return smoke(bichal_game.Server(server, env, command), timeout)
    log = server / bichal_game.Server.LOG
    code = bichal_game.run_logged(command, server, env, log, timeout)
    return verdict(server / cfg["report"], "server", code, server, log)


def run_client(mod: Mod, build: dict, target: dict, work: Path) -> tuple[bool, list[str]]:
    """The mod's check in a game client of `target`."""
    cfg = mod.config["compat"]
    if not cfg.get("report"):
        raise BichalError(f"{mod.name}: a client compat run needs [compat] report")
    mc, loader = target["minecraft"], target["loader"]
    root = work / f"client-{mc}-{loader}"
    shutil.rmtree(root, ignore_errors=True)
    client = bichal_launcher.Client.of(root, work, mc, loader, target["java"], cfg.get("client_options", []),
                                       jvm_args=cfg.get("jvm_args", []))
    if target["fabric_api"]:
        bichal_game.put_mods(client.game / "mods", [bichal_game.fabric_api_jar(target["fabric_api"], work)])
    put_jars(mod, build, mc, work, client.game / "mods")
    log = client.game / "client-console.log"
    code = bichal_game.run_logged(client.command(), client.game, client.env(), log, 60 * int(cfg.get("timeout_minutes", 20)))
    passed, lines = verdict(client.game / cfg["report"], "client", code, client.game, log)
    return passed, lines if passed else [*lines, *mod_log_lines(mod, log)]


def mod_log_lines(mod: Mod, log: Path, limit: int = 40) -> list[str]:
    """The mod's own WARN/ERROR lines in a console log, each with the exception lines that follow it."""
    out, follow = [], 0
    for line in bichal_game.read_log(log).splitlines():
        if mod.name in line and re.search(r"/(WARN|ERROR)\]", line):
            out.append(line)
            follow = 8
        elif follow and (line.startswith(("\t", " ")) or re.match(r"[\w.$]+(Exception|Error)", line)):
            out.append(line)
            follow -= 1
        else:
            follow = 0
        if len(out) >= limit:
            break
    return out


def smoke(server: bichal_game.Server, timeout: int) -> tuple[bool, list[str]]:
    """Starts the server and stops it once it is up; passes if it got there and exited cleanly."""
    with server:
        started = server.start(timeout)
        code = server.stop()
    crashed = bool(bichal_game.crash_reports(server.root)) or any(
        marker in line for line in server.lines
        for marker in (bichal_game.CRASH_REPORT, "Exception in server tick loop"))
    ok = started and code == 0 and not crashed
    detail = [f"server {'started' if started else 'never started'}, "
              + (f"exit code {code}" if code is not None else "did not stop") + (", crash report" if crashed else "")]
    return ok, detail if ok else [*detail, *bichal_game.failure_lines(server.root, server.log)]


def run_all(mod: Mod, build: dict, work: Path) -> tuple[bool, list[str]]:
    ok, summary = True, []
    for target in build["targets"]:
        try:
            passed, lines = run(mod, build, target, work)
        except BichalError as e:  # reported as this version's failure: the others still run
            passed, lines = False, [f"error: {e}"]
        ok &= passed
        head = f"{mod.name} {build['build']} jar on Minecraft {target['minecraft']} ({target['loader']}): " \
               + ("PASS" if passed else "FAIL")
        shown = lines[:70]
        summary += [head, *(f"    {line}" for line in shown)]
        print("\n".join(summary[-(1 + len(shown)):]), flush=True)
    return ok, summary


def plan_json(mod: Mod, only: list[str] | None = None) -> str:
    return json.dumps(plan(mod, bichal_versions.newest_loaders(), only))
