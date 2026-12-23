#!/usr/bin/env python3
"""Can a player get into the server? Each scenario starts a dedicated server with some
jars in its mods/, then a real game client with other jars, which joins it through
Quick Play. The server log decides: the player joined, or the connection was refused
(and why).

    python3 tools/bichal_join.py --minecraft 1.21.1 --neoforge 21.1.248 --java 21 \\
        --work build/join --scenarios scenarios.json
    python3 tools/bichal_join.py ... --suite 1.21.1    (join-test.yml: ours, `suite` below)

scenarios.json is a list of
    {"name": "...", "expect": "join" | "refused",
     "server_loader": "neoforge" | "fabric" | "vanilla", "server": ["a.jar", ...], "server_log": ["..."],
     "client_loader": "neoforge" | "fabric" | "vanilla", "client": ["b.jar", ...], "client_log": ["..."]}

"vanilla" is Minecraft and nothing else, without mods: Mojang's own server jar, and a
client of --neoform. "fabric" is Fabric Loader (--fabric-loader) with Fabric API
(--fabric-api) added to the scenario's jars. "server_log" and "client_log" are strings
that log must have (e.g. a mod's startup line), or the scenario fails.

A scenario passes when the outcome is the expected one; "refused" scenarios are
controls that show the check can fail (e.g. a mod with a required network
channel on one side only).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import bichal_game
from bichal_game import Client, Server
from bichal_mod import BichalError, java_env

PORT = 25565
JOINED = re.compile(r"joined the game|logged in with entity id")
REFUSED = re.compile(r"lost connection|Disconnecting|disconnect|negotiation|incompatible", re.I)
CLIENT_FATAL = ("Failed to start FML", bichal_game.CRASH_REPORT, "ModLoadingException",
                "Incompatible mods found", "Mod resolution failed")
SERVER_PROPERTIES = [
    "online-mode=false", "enforce-secure-profile=false", f"server-port={PORT}",
    "level-type=minecraft\\:flat", "spawn-npcs=false", "spawn-animals=false", "spawn-monsters=false",
    "generate-structures=false", "view-distance=4", "simulation-distance=4",
]
CLIENT_OPTIONS = ["onboardAccessibility:false", "narrator:0", "pauseOnLostFocus:false"]


def suite(version: str, checkouts: Path, neoform: str, fabric_api: str, work: Path) -> list[dict]:
    """What has to hold between our mods and everybody else's games, with the jars the `celeris`, `velox` and
    `tessera` checkouts in `checkouts` built for `version`.

    The controls use Celeris 0.2.0 alone, whose network channel was required: Velox and Tessera need a later one.
    """
    def jar(mod: str, build: str = version) -> str:
        found = list((checkouts / mod / "build" / "libs").glob(f"*/{mod}-*+{build}.jar"))
        if len(found) != 1:
            raise BichalError(f"expected one {mod} jar for {build} in {checkouts / mod}, found {len(found)}")
        return str(found[0].resolve())

    celeris, velox, tessera = jar("celeris"), jar("velox"), jar("tessera")
    old = str(bichal_game.download(
        f"https://bichal.github.io/Celeris/maven/net/bichal/mods/celeris-{version}/0.2.0/celeris-{version}-0.2.0.jar",
        work / f"celeris-0.2.0+{version}.jar"))
    scenarios = [
        {"name": "Velox server, client without mods", "server": [celeris, velox], "expect": "join"},
        {"name": "server without mods, Tessera client", "client": [celeris, tessera], "expect": "join"},
        {"name": "vanilla server, Tessera client", "server_loader": "vanilla", "client": [celeris, tessera],
         "expect": "join"},
        {"name": "Velox server, Tessera client", "server": [celeris, velox], "client": [celeris, tessera],
         "expect": "join"},
        {"name": "control: Celeris 0.2.0 server, client without mods", "server": [old], "expect": "refused"},
        {"name": "control: server without mods, Celeris 0.2.0 client", "client": [old], "expect": "refused"},
        {"name": "control: vanilla server, Celeris 0.2.0 client", "server_loader": "vanilla", "client": [old],
         "expect": "refused"},
    ]
    if neoform:
        scenarios += [
            {"name": "Velox server, vanilla client", "server": [celeris, velox], "client_loader": "vanilla",
             "expect": "join"},
            {"name": "control: Celeris 0.2.0 server, vanilla client", "server": [old], "client_loader": "vanilla",
             "expect": "refused"},
        ]
    if fabric_api:
        fabric, started = jar("celeris", f"{version}-fabric"), ["Celeris engine working"]
        on_server = {"server_loader": "fabric", "server": [fabric], "server_log": started}
        on_client = {"client_loader": "fabric", "client": [fabric], "client_log": started}
        scenarios += [
            {"name": "Fabric server with Celeris, Fabric client with Celeris", **on_server, **on_client, "expect": "join"},
            {"name": "Velox server, Fabric client with Celeris", "server": [celeris, velox], **on_client, "expect": "join"},
        ]
        if neoform:
            scenarios.append({"name": "Fabric server with Celeris, vanilla client", **on_server,
                              "client_loader": "vanilla", "expect": "join"})
    return scenarios


def make_server(s: dict, args, root: Path, work: Path) -> Server:
    loader, jars, env = s.get("server_loader", "neoforge"), s.get("server", []), java_env(args.java)
    shutil.rmtree(root, ignore_errors=True)
    if loader == "vanilla":
        if jars:
            raise BichalError("a vanilla server takes no mods")
        command = bichal_game.install_vanilla_server(root, args.minecraft, work)
    elif loader == "fabric":
        command = bichal_game.install_fabric_server(root, args.minecraft, args.fabric_loader, work)
        bichal_game.put_mods(root / "mods", [*jars, bichal_game.fabric_api_jar(args.fabric_api, work)])
    else:
        command = bichal_game.install_neoforge_server(root, args.neoforge, env, work)
        bichal_game.put_mods(root / "mods", jars)
    bichal_game.write_server_files(root, SERVER_PROPERTIES)
    return Server(root, env, command)


def make_client(s: dict, args, work: Path) -> Client:
    """The client of a scenario. One project per loader: it is set up once and joins again with other mods."""
    loader, jars = s.get("client_loader", "neoforge"), s.get("client", [])
    root, java = work / f"client-{loader}", args.java
    start = {"options": CLIENT_OPTIONS, "jvm_args": ["-Xmx2G"],
             "program_args": ["--quickPlayMultiplayer", f"localhost:{PORT}"]}
    if loader == "vanilla":
        if jars:
            raise BichalError("a vanilla client takes no mods")
        if not args.neoform:
            raise BichalError("a vanilla client needs --neoform")
        client = Client.neoforge(root, args.neoform, java, vanilla=True, **start)
    elif loader == "fabric":
        client = Client.fabric(root, args.minecraft, args.fabric_loader, java, **start)
        jars = [*jars, bichal_game.fabric_api_jar(args.fabric_api, work)]
    else:
        client = Client.neoforge(root, args.neoforge, java, **start)
    bichal_game.put_mods(client.game / "mods", jars)
    shutil.rmtree(client.game / "logs", ignore_errors=True)
    return client


def outcome_of(line: str) -> str | None:
    """What a line of the server's log says about the player: "join", "refused" or nothing."""
    if JOINED.search(line):
        return "join"
    return "refused" if re.search(r"/(INFO|WARN|ERROR)\]", line) and REFUSED.search(line) else None


def join(server: Server, client: Client, log: Path, timeout: float) -> tuple[str, list[str]]:
    """Starts `client` against a running `server` and watches the server's log: the outcome and why."""
    seen = len(server.lines)  # only what happens once the client is on its way
    with log.open("w", encoding="utf-8") as console:
        game = subprocess.Popen(client.command(), cwd=client.root, env=client.env(), stdout=console,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                gone = game.poll() is not None
                lines = server.lines[seen:]
                seen += len(lines)  # and not len(server.lines): the reader may have added some since
                for line in lines:
                    if outcome := outcome_of(line):
                        return outcome, [] if outcome == "join" else ["server: " + line.split("]: ", 1)[-1]]
                if any(marker in bichal_game.read_log(log) for marker in CLIENT_FATAL):
                    return "client failed to start", []
                if gone:
                    return "client exited", []
                time.sleep(2)
            return "timeout", []
        finally:
            bichal_game.kill_tree(game)


def run_scenario(s: dict, args, work: Path) -> tuple[bool, list[str]]:
    name = re.sub(r"[^\w.-]+", "-", s["name"])
    if "fabric" in (s.get("server_loader"), s.get("client_loader")) and not (args.fabric_loader and args.fabric_api):
        raise BichalError("Fabric scenarios need --fabric-loader and --fabric-api")
    detail = [f"{side}: {s.get(f'{side}_loader', 'neoforge')}, mods: "
              + (", ".join(Path(j).name for j in s.get(side, [])) or "none") for side in ("server", "client")]
    client, log = make_client(s, args, work), work / f"client-{name}.log"
    with make_server(s, args, work / f"server-{name}", work) as server:
        if not server.start():
            return False, [*detail, "the server never finished starting", *server.lines[-15:]]
        outcome, why = join(server, client, log, 60 * args.timeout_minutes)
    detail = [f"outcome: {outcome} (expected {s['expect']})", *detail, *why]
    if outcome not in ("join", "refused"):
        detail += bichal_game.read_log(log).splitlines()[-25:]
    ok = outcome == s["expect"]
    for side, text in (("server", "\n".join(server.lines)), ("client", bichal_game.read_log(log))):
        for wanted in s.get(f"{side}_log", []):
            if wanted not in text:
                ok = False
                detail.append(f"{side} log lacks: {wanted}")
    return ok, detail


def server_arguments(doc: str) -> argparse.ArgumentParser:
    """A parser with the Minecraft, NeoForge and Java options every server tool needs."""
    p = argparse.ArgumentParser(description=doc.split("\n\n")[0])
    p.add_argument("--minecraft", required=True)
    p.add_argument("--neoforge", required=True)
    p.add_argument("--java", type=int, required=True)
    p.add_argument("--work", required=True, type=Path)
    p.add_argument("--summary", type=Path, help="append the results to this file (GitHub step summary)")
    return p


def main(argv: list[str] | None = None) -> int:
    p = server_arguments(__doc__)
    p.add_argument("--neoform", default="", help="NeoForm version for vanilla clients")
    p.add_argument("--fabric-loader", default="", help="Fabric Loader version for Fabric scenarios")
    p.add_argument("--fabric-api", default="", help="Fabric API version for Fabric scenarios")
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--scenarios", type=Path)
    what.add_argument("--suite", metavar="VERSION", help="our mods' own scenarios, for this build version")
    p.add_argument("--checkouts", type=Path, default=Path("."), help="with --suite: the directory of the built mods")
    p.add_argument("--timeout-minutes", type=int, default=12, help="per client, from its launch")
    args = p.parse_args(argv)
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    scenarios = json.loads(args.scenarios.read_text(encoding="utf-8")) if args.scenarios else \
        suite(args.suite, args.checkouts, args.neoform, args.fabric_api, work)
    ok, summary = True, [f"## Join test: Minecraft {args.minecraft} (NeoForge {args.neoforge})", ""]
    for s in scenarios:
        try:
            passed, lines = run_scenario(s, args, work)
        except Exception as e:  # noqa: BLE001 - reported as the scenario's failure: the others still run
            passed, lines = False, [f"error: {e}"]
        ok &= passed
        block = [f"{'PASS' if passed else 'FAIL'} {s['name']}", *(f"    {line}" for line in lines)]
        print("\n".join(block), flush=True)
        summary += ["```", *block, "```"]
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as f:
            f.write("\n".join(summary) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
