"""Real Minecraft servers and clients for the checks that need one: `bichal compat`,
bichal_join.py and bichal_mspt.py.

Everything is installed under a work directory the caller owns. A game may be started through a
script (run.sh, xvfb-run), which starts Java: it gets a process group of its own, so that
stopping it stops the game and not only the script. The clients are bichal_launcher's.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

from bichal_mod import BichalError, java_env, open_url

NEOFORGED_MAVEN = "https://maven.neoforged.net/releases/net/neoforged"
FORGE_MAVEN = "https://maven.minecraftforge.net/net/minecraftforge"
FABRIC_MAVEN = "https://maven.fabricmc.net"
FABRIC_META = "https://meta.fabricmc.net/v2/versions"
FABRIC = "fabric-"  # before the version of its loader
VERSION_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"

START_TIMEOUT = 60 * 10  # a first start downloads libraries and makes a world
INSTALL_TIMEOUT = 60 * 15
CRASH_REPORT = "---- Minecraft Crash Report ----"
# What a client says that will not get any further, though its window stays open.
CLIENT_FATAL = ("Failed to start FML", CRASH_REPORT, "ModLoadingException", "Incompatible mods found", "Mod resolution failed")

# --------------------------------------------------------------------------- downloads


def fetch_json(url: str) -> object:
    try:
        with open_url(url) as response:
            return json.load(response)
    except (OSError, ValueError) as e:
        raise BichalError(f"cannot read {url}: {e}") from e


def download(url: str, target: Path) -> Path:
    """`url` as `target`, unless it is there. An interrupted download leaves nothing under that name."""
    if target.is_file():
        return target
    partial = target.with_name(target.name + ".part")
    try:
        with open_url(url) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out)
    except OSError as e:
        partial.unlink(missing_ok=True)
        raise BichalError(f"cannot download {url}: {e}") from e
    return partial.replace(target)


# --------------------------------------------------------------------------- processes


def kill_tree(proc: subprocess.Popen) -> None:
    """Stops `proc` and everything it started (it must be the leader of its process group)."""
    if os.name == "nt":
        # Windows has neither killpg nor SIGKILL. An exited JVM has already given up its pid.
        if proc.poll() is None:
            try:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], timeout=20, capture_output=True)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if proc.poll() is None:
                proc.kill()
            proc.wait(20)
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            continue
        # The script is gone; the game it started may still be saving.
        with contextlib.suppress(ProcessLookupError):
            deadline = time.monotonic() + 5
            while sig == signal.SIGTERM and time.monotonic() < deadline:
                os.killpg(proc.pid, 0)
                time.sleep(0.1)


def run_logged(command: list[str], cwd: Path, env: dict, log: Path, timeout: float) -> int | None:
    """Runs a game to its end with its output in `log`; its exit code, or None when it had to be stopped, because
    its time was over or it stayed at the screen that says why it could not load."""
    with log.open("w", encoding="utf-8") as console:
        proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=console,
                                stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    return proc.wait(min(5.0, max(0.0, deadline - time.monotonic())))
                if any(marker in read_log(log) for marker in CLIENT_FATAL):
                    return None
            return None
        finally:
            kill_tree(proc)


def read_log(log: Path) -> str:
    return log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""


def crash_reports(game: Path) -> list[Path]:
    return sorted((game / "crash-reports").glob("*.txt"))


def failure_lines(game: Path, log: Path) -> list[str]:
    """Why a game stopped: each exception of its crash report (or console) with its first frames, then the console's end."""
    source = (crash_reports(game) or [log])[-1]
    causes, frames = [], 0
    for line in read_log(source).splitlines():
        if re.search(r"Exception|Error:|Caused by|Description:|FAILED during", line):
            causes.append(line)
            frames = 6
        elif frames and line.lstrip().startswith("at "):
            causes.append(line)
            frames -= 1
        else:
            frames = 0
        if len(causes) >= 45:
            break
    return [f"({source.name})", *causes, "...", *read_log(log).splitlines()[-10:]]


# --------------------------------------------------------------------------- servers


class Server:
    """A dedicated server installed in `root`, its console mirrored to `server-console.log` and kept in `lines`.

    Use it in a `with` block: whatever happens there, no server stays behind.
    """

    LOG = "server-console.log"

    def __init__(self, root: Path, env: dict, command: list[str]):
        self.root, self.env, self.command = root, env, command
        self.lines: list[str] = []
        self.up = threading.Event()
        self.proc: subprocess.Popen | None = None
        self.reader: threading.Thread | None = None

    def __enter__(self) -> "Server":
        return self

    def __exit__(self, *_) -> None:
        self.kill()

    @property
    def log(self) -> Path:
        return self.root / self.LOG

    def start(self, timeout: float = START_TIMEOUT) -> bool:
        """Whether the server got as far as accepting players."""
        self.proc = subprocess.Popen(self.command, cwd=self.root, env=self.env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", start_new_session=True)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.up.wait(1):
                return True
            if not self.running():
                return False  # it stopped before it was up (e.g. a mod refused to load)
        return False

    def _read(self) -> None:
        with self.log.open("w", encoding="utf-8") as log:
            for line in self.proc.stdout:
                log.write(line)
                log.flush()
                self.lines.append(line.rstrip())
                if "Done (" in line and "For help" in line:
                    self.up.set()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def send(self, *commands: str) -> None:
        self.proc.stdin.write("".join(f"{command}\n" for command in commands))
        self.proc.stdin.flush()

    def stop(self, timeout: float = 120) -> int | None:
        """Asks the server to stop, and makes it stop if it does not; its exit code, None when it had to be killed."""
        try:
            if self.running() and self.up.is_set():
                self.send("stop")
                self.proc.wait(timeout)
        except (OSError, subprocess.TimeoutExpired):
            pass  # it is going, or it never will by itself
        code = self.proc.poll()
        self.kill()
        return code

    def kill(self) -> None:
        if self.proc is None:
            return
        kill_tree(self.proc)
        self.reader.join(20)
        self.proc.stdout.close()
        with contextlib.suppress(OSError):  # commands it never read
            self.proc.stdin.close()


def loader_installer(loader: str, work: Path) -> Path:
    """The installer of a loader: "21.1.248" is NeoForge; "1.20.1-47.4.10", with Minecraft's version before it, Forge;
    and "neoforge-1.20.1-47.1.106" the NeoForge of 1.20.1, whose numbers say no more than Forge's."""
    if loader.startswith("neoforge-"):
        maven, name, version = NEOFORGED_MAVEN, "forge", loader.removeprefix("neoforge-")
    elif loader.startswith("1."):
        maven, name, version = FORGE_MAVEN, "forge", loader
    else:
        maven, name, version = NEOFORGED_MAVEN, "neoforge", loader
    return download(f"{maven}/{name}/{version}/{name}-{version}-installer.jar", work / f"{loader}-installer.jar")


def run_installer(installer: Path, option: str, target: Path, env: dict) -> None:
    """Runs a loader's installer for `target`."""
    command = ["java", "-jar", str(installer.resolve()), option, str(target.resolve())]
    try:
        out = subprocess.run(command, cwd=target, env=env, capture_output=True, text=True, timeout=INSTALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise BichalError(f"{installer.name} did not finish in {INSTALL_TIMEOUT} s") from None
    if out.returncode != 0:
        raise BichalError(f"{installer.name} failed:\n{out.stdout[-2000:]}{out.stderr[-2000:]}")


def install_neoforge_server(root: Path, loader: str, env: dict, work: Path) -> list[str]:
    """The dedicated server of a NeoForge or Forge version (loader_installer) in `root`; the command that starts it."""
    root.mkdir(parents=True, exist_ok=True)
    run_installer(loader_installer(loader, work), "--installServer", root, env)
    add_jvm_args(root, "-Xmx3G")
    return ["bash", "run.sh", "nogui"]


def add_jvm_args(root: Path, *args: str) -> None:
    """More JVM arguments for an installed NeoForge server (the last of two that disagree wins)."""
    with (root / "user_jvm_args.txt").open("a", encoding="utf-8") as f:
        f.write("\n" + "\n".join(args) + "\n")


def minecraft_url(minecraft: str) -> str:
    """What the launcher knows of a Minecraft version: its libraries, its assets, its jars."""
    entry = next((v for v in fetch_json(VERSION_MANIFEST)["versions"] if v["id"] == minecraft), None)
    if entry is None:
        raise BichalError(f"Minecraft {minecraft} is not in Mojang's version manifest")
    return entry["url"]


def install_vanilla_server(root: Path, minecraft: str, work: Path) -> list[str]:
    """Mojang's server jar for `minecraft`."""
    jar = work / f"minecraft-server-{minecraft}.jar"
    if not jar.is_file():
        download(fetch_json(minecraft_url(minecraft))["downloads"]["server"]["url"], jar)
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(jar, root / "server.jar")
    return ["java", "-Xmx2G", "-jar", "server.jar", "nogui"]


def install_fabric_server(root: Path, minecraft: str, loader: str, work: Path) -> list[str]:
    """Fabric's server launcher for `minecraft` + `loader`: on first start it downloads
    Mojang's server jar and the loader's libraries, then runs the game."""
    jar = work / f"fabric-server-{minecraft}-{loader}.jar"
    if not jar.is_file():
        installer = next(i["version"] for i in fetch_json(f"{FABRIC_META}/installer") if i.get("stable"))
        download(f"{FABRIC_META}/loader/{minecraft}/{loader}/{installer}/server/jar", jar)
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(jar, root / "fabric-server-launch.jar")
    return ["java", "-Xmx3G", "-jar", "fabric-server-launch.jar", "nogui"]


def fabric_api_jar(version: str, work: Path) -> Path:
    return download(f"{FABRIC_MAVEN}/net/fabricmc/fabric-api/fabric-api/{version}/fabric-api-{version}.jar",
                    work / f"fabric-api-{version}.jar")


def install_server(root: Path, minecraft: str, loader: str, fabric_api: str, java: int, work: Path, jvm_args: list[str]) -> list[str]:
    """The server of any loader in `root` ("fabric-<version>", with `fabric_api` in its mods, or what loader_installer takes)."""
    if loader.startswith(FABRIC):
        java_command, *rest = install_fabric_server(root, minecraft, loader.removeprefix(FABRIC), work)
        put_mods(root / "mods", [fabric_api_jar(fabric_api, work)])
        return [java_command, *jvm_args, *rest]
    command = install_neoforge_server(root, loader, java_env(java), work)
    add_jvm_args(root, *jvm_args)
    return command


def write_server_files(root: Path, properties: list[str]) -> None:
    (root / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    (root / "server.properties").write_text("\n".join(properties) + "\n", encoding="utf-8")


def put_mods(mods: Path, jars: list) -> None:
    """Exactly `jars` in the directory `mods`."""
    shutil.rmtree(mods, ignore_errors=True)
    mods.mkdir(parents=True)
    for jar in jars:
        shutil.copy2(jar, mods / Path(jar).name)
