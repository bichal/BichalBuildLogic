"""Real Minecraft servers and clients for the checks that need one: `bichal compat`,
bichal_join.py and bichal_mspt.py.

Everything is installed under a work directory the caller owns. A game is started through a
script (run.sh, gradlew), which starts Java: it gets a process group of its own, so that
stopping it stops the game and not only the script.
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
import urllib.request
from pathlib import Path

from bichal_mod import BUILD_LOGIC, BichalError, catalog_version, java_env, obfuscated

NEOFORGE_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/neoforge"
FABRIC_MAVEN = "https://maven.fabricmc.net"
FABRIC_META = "https://meta.fabricmc.net/v2/versions"
VERSION_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"

START_TIMEOUT = 60 * 10  # a first start downloads libraries and makes a world
CRASH_REPORT = "---- Minecraft Crash Report ----"

# --------------------------------------------------------------------------- downloads


def fetch_json(url: str) -> object:
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return json.load(response)
    except (OSError, ValueError) as e:
        raise BichalError(f"cannot read {url}: {e}") from e


def download(url: str, target: Path) -> Path:
    """`url` as `target`, unless it is there. An interrupted download leaves nothing under that name."""
    if target.is_file():
        return target
    partial = target.with_name(target.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out)
    except OSError as e:
        partial.unlink(missing_ok=True)
        raise BichalError(f"cannot download {url}: {e}") from e
    return partial.replace(target)


# --------------------------------------------------------------------------- processes


def kill_tree(proc: subprocess.Popen) -> None:
    """Stops `proc` and everything it started (it must be the leader of its process group)."""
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
    """Runs `command` to its end with its output in `log`; its exit code, or None when it had to be stopped."""
    with log.open("w", encoding="utf-8") as console:
        proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=console,
                                stderr=subprocess.STDOUT, start_new_session=True)
        try:
            return proc.wait(timeout)
        except subprocess.TimeoutExpired:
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


def install_neoforge_server(root: Path, neoforge: str, env: dict, work: Path, heap: str = "2G") -> list[str]:
    """NeoForge's dedicated server in `root`; the command that starts it."""
    installer = download(f"{NEOFORGE_MAVEN}/{neoforge}/neoforge-{neoforge}-installer.jar",
                         work / f"neoforge-{neoforge}-installer.jar")
    root.mkdir(parents=True, exist_ok=True)
    out = subprocess.run(["java", "-jar", str(installer), "--installServer", str(root)],
                         cwd=root, env=env, capture_output=True, text=True)
    if out.returncode != 0:
        raise BichalError(f"NeoForge {neoforge} installer failed:\n{out.stdout[-2000:]}{out.stderr[-2000:]}")
    add_jvm_args(root, f"-Xmx{heap}")
    return ["bash", "run.sh", "nogui"]


def add_jvm_args(root: Path, *args: str) -> None:
    """More JVM arguments for an installed NeoForge server (the last of two that disagree wins)."""
    with (root / "user_jvm_args.txt").open("a", encoding="utf-8") as f:
        f.write("\n" + "\n".join(args) + "\n")


def install_vanilla_server(root: Path, minecraft: str, work: Path) -> list[str]:
    """Mojang's server jar for `minecraft`, from the launcher's version manifest."""
    jar = work / f"minecraft-server-{minecraft}.jar"
    if not jar.is_file():
        entry = next((v for v in fetch_json(VERSION_MANIFEST)["versions"] if v["id"] == minecraft), None)
        if entry is None:
            raise BichalError(f"Minecraft {minecraft} is not in Mojang's version manifest")
        download(fetch_json(entry["url"])["downloads"]["server"]["url"], jar)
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
    return ["java", "-Xmx2G", "-jar", "fabric-server-launch.jar", "nogui"]


def fabric_api_jar(version: str, work: Path) -> Path:
    return download(f"{FABRIC_MAVEN}/net/fabricmc/fabric-api/fabric-api/{version}/fabric-api-{version}.jar",
                    work / f"fabric-api-{version}.jar")


def write_server_files(root: Path, properties: list[str]) -> None:
    (root / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    (root / "server.properties").write_text("\n".join(properties) + "\n", encoding="utf-8")


def put_mods(mods: Path, jars: list) -> None:
    """Exactly `jars` in the directory `mods`."""
    shutil.rmtree(mods, ignore_errors=True)
    mods.mkdir(parents=True)
    for jar in jars:
        shutil.copy2(jar, mods / Path(jar).name)


# --------------------------------------------------------------------------- clients

_SETTINGS = """pluginManagement {
    repositories {
        gradlePluginPortal()
        maven("https://maven.neoforged.net/releases/")
        maven("https://maven.fabricmc.net/")
    }
}
rootProject.name = "game-client"
"""

_NEOFORGE_BUILD = """plugins {{ id("net.neoforged.moddev") version "{moddev}" }}
java {{ toolchain {{ languageVersion = JavaLanguageVersion.of({java}) }} }}
neoForge {{
    {game}
    runs {{
        create("client") {{
            client()
            gameDirectory = file("run")
            jvmArguments.addAll({jvm_args})
            programArguments.addAll({program_args})
        }}
    }}
}}
"""

_FABRIC_BUILD = """plugins {{ id("{plugin}") version "{loom}" }}
java {{ toolchain {{ languageVersion = JavaLanguageVersion.of({java}) }} }}
dependencies {{
    minecraft("com.mojang:minecraft:{minecraft}")
    {mappings}
    {configuration}("net.fabricmc:fabric-loader:{loader}")
}}
loom {{
    runs {{
        named("client") {{
            runDir("run")
            vmArgs({jvm_args})
            programArgs({program_args})
        }}
    }}
}}
"""


def _kotlin_list(values: list[str]) -> str:
    # A JSON string is a Kotlin one but for `$`, which starts a template.
    return "listOf<String>(" + ", ".join(json.dumps(v).replace("$", "\\$") for v in values) + ")"


class Client:
    """A throwaway Gradle project in `root` whose `runClient` is a game client, with its game directory in `root/run`.

    NeoForge and vanilla clients are ModDevGradle runs, Fabric ones Loom's, which remaps the release jars in
    `run/mods` to the names of the development game when it starts.
    """

    def __init__(self, root: Path, build: str, options: list[str], gradle_java: int):
        self.root, self.game, self.gradle_java = root, root / "run", gradle_java
        self.game.mkdir(parents=True, exist_ok=True)
        if not (root / "gradlew").is_file():
            shutil.copy2(BUILD_LOGIC / "gradlew", root / "gradlew")
            shutil.copytree(BUILD_LOGIC / "gradle", root / "gradle")
        (root / "settings.gradle.kts").write_text(_SETTINGS, encoding="utf-8")
        (root / "build.gradle.kts").write_text(build, encoding="utf-8")
        (self.game / "options.txt").write_text("\n".join(options) + "\n", encoding="utf-8")
        # FML's early loading window is flaky under Xvfb (an NPE reading its own config in
        # GlDebug on 21.7/21.8 runs); it is not what is being checked.
        (self.game / "config").mkdir(exist_ok=True)
        (self.game / "config" / "fml.toml").write_text("earlyWindowControl = false\n", encoding="utf-8")

    @classmethod
    def neoforge(cls, root: Path, version: str, java: int, options: list[str], jvm_args: list[str] = (),
                 program_args: list[str] = (), vanilla: bool = False) -> "Client":
        """`version`: of NeoForge or, for a `vanilla` client (Minecraft and nothing else), of NeoForm."""
        return cls(root, _NEOFORGE_BUILD.format(
            moddev=catalog_version("moddev"), java=java,
            game=f'{"neoFormVersion" if vanilla else "version"} = "{version}"',
            jvm_args=_kotlin_list(list(jvm_args)), program_args=_kotlin_list(list(program_args))), options, 21)

    @classmethod
    def fabric(cls, root: Path, minecraft: str, loader: str, java: int, options: list[str], jvm_args: list[str] = (),
               program_args: list[str] = ()) -> "Client":
        remap = obfuscated(minecraft)
        return cls(root, _FABRIC_BUILD.format(
            plugin="net.fabricmc.fabric-loom-remap" if remap else "net.fabricmc.fabric-loom",
            loom=catalog_version("loom"), java=java, minecraft=minecraft, loader=loader,
            mappings="mappings(loom.officialMojangMappings())" if remap else "",
            configuration="modImplementation" if remap else "implementation",
            jvm_args=_kotlin_list(list(jvm_args)), program_args=_kotlin_list(list(program_args))),
            options, 25)  # Loom 1.18 itself needs Gradle on Java 25

    def command(self) -> list[str]:
        command = ["bash", "gradlew", "runClient", "--no-daemon", "--console=plain", "--no-watch-fs"]
        jdks = ",".join(k for k in ("JAVA_HOME_21_X64", "JAVA_HOME_25_X64") if k in os.environ)
        if jdks:
            command.append(f"-Dorg.gradle.java.installations.fromEnv={jdks}")
        if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            command = ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", *command]
        return command

    def env(self) -> dict[str, str]:
        env = java_env(self.gradle_java)
        # 26.3+ opens its window through SDL3, whose GLX visual matching finds nothing on
        # Xvfb + Mesa; EGL (what Mesa offers there anyway) works. GLFW-era versions ignore it.
        env.setdefault("SDL_VIDEO_FORCE_EGL", "1")
        return env
