"""A game client as a player has it: Mojang's files and a loader's own installer, put together and
started the way the launcher does. No sound is downloaded: there is nobody to hear it.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import platform
import re
import shutil
import zipfile
from pathlib import Path

import bichal_game
from bichal_mod import BichalError, java_env

ASSETS = "https://resources.download.minecraft.net"
LIBRARIES = "https://libraries.minecraft.net/"


class Client:
    """A client installed in `root`, whose game directory is `root/run`. The files of the game itself are shared
    by the clients of one `work` directory."""

    def __init__(self, root: Path, work: Path, version: str, java: int, options: list[str],
                 jvm_args: list[str] = (), program_args: list[str] = ()):
        self.root, self.game, self.java = root, root / "run", java
        self.store, self.version = work / "minecraft", version
        self.jvm_args, self.program_args = list(jvm_args), list(program_args)
        (self.game / "config").mkdir(parents=True, exist_ok=True)
        (self.game / "options.txt").write_text("\n".join(options) + "\n", encoding="utf-8")
        # FML's early loading window is flaky under Xvfb (an NPE reading its own config in
        # GlDebug on 21.7/21.8 runs); it is not what is being checked.
        (self.game / "config" / "fml.toml").write_text("earlyWindowControl = false\n", encoding="utf-8")
        self.profile = complete(self.store, version)

    @classmethod
    def of(cls, root: Path, work: Path, minecraft: str, loader: str, java: int, options: list[str], **start) -> "Client":
        """The client of any loader, named as in bichal_game.install_server."""
        if loader.startswith(bichal_game.FABRIC):
            return cls.fabric(root, work, minecraft, loader.removeprefix(bichal_game.FABRIC), java, options, **start)
        return cls.neoforge(root, work, loader, java, options, **start)

    @classmethod
    def vanilla(cls, root: Path, work: Path, minecraft: str, java: int, options: list[str], **start) -> "Client":
        """Minecraft and nothing else."""
        return cls(root, work, minecraft, java, options, **start)

    @classmethod
    def neoforge(cls, root: Path, work: Path, loader: str, java: int, options: list[str], **start) -> "Client":
        """`loader`: what bichal_game.loader_installer takes."""
        return cls(root, work, install(work / "minecraft", loader, java, work), java, options, **start)

    @classmethod
    def fabric(cls, root: Path, work: Path, minecraft: str, loader: str, java: int, options: list[str], **start) -> "Client":
        version = f"fabric-loader-{loader}-{minecraft}"
        write_profile(work / "minecraft", version,
                      bichal_game.fetch_json(f"{bichal_game.FABRIC_META}/loader/{minecraft}/{loader}/profile/json"))
        return cls(root, work, version, java, options, **start)

    def command(self) -> list[str]:
        command = [*launch_command(self.profile, self.store, self.version, self.game, self.jvm_args), *self.program_args]
        if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            command = ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", *command]
        return command

    def env(self) -> dict[str, str]:
        env = java_env(self.java)
        # 26.3+ opens its window through SDL3, whose GLX visual matching finds nothing on
        # Xvfb + Mesa; EGL (what Mesa offers there anyway) works. GLFW-era versions ignore it.
        if platform.system() == "Linux":
            env.setdefault("SDL_VIDEO_FORCE_EGL", "1")
        return env


# --------------------------------------------------------------------------- installing


def profile_path(store: Path, version: str) -> Path:
    return store / "versions" / version / f"{version}.json"


def write_profile(store: Path, version: str, profile: object) -> None:
    path = profile_path(store, version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile), encoding="utf-8")


def install(store: Path, loader: str, java: int, work: Path) -> str:
    """Runs the installer of a (Neo)Forge version; the name its profile has."""
    installer = bichal_game.loader_installer(loader, work)
    with zipfile.ZipFile(installer) as jar:
        version = json.loads(jar.read("install_profile.json"))["version"]
    done = profile_path(store, version).with_name("installed")
    if not done.is_file():
        store.mkdir(parents=True, exist_ok=True)
        (store / "launcher_profiles.json").write_text('{"profiles": {}}', encoding="utf-8")  # it adds itself to it
        bichal_game.run_installer(installer, "--installClient", store, java_env(java))
        done.touch()
    return version


def allowed(rules: list[dict]) -> bool:
    """Whether the launcher's rules let something in on this system. Nothing that needs a feature (a demo, a window size) is."""
    here = {"Linux": "linux", "Windows": "windows", "Darwin": "osx"}.get(platform.system(), "")
    machine = platform.machine().lower().replace("amd64", "x86_64")
    allow = not rules
    for rule in rules:
        system = rule.get("os", {})
        if system.get("name", here) == here and system.get("arch", "") in ("", machine) \
                and "version" not in system and not rule.get("features"):
            allow = rule["action"] == "allow"
    return allow


def library_file(library: dict) -> tuple[str, str]:
    """Where a library goes and where it comes from ("" when only an installer can make it)."""
    artifact = library.get("downloads", {}).get("artifact")
    if artifact:
        return artifact["path"], artifact["url"]
    group, name, version, *classifier = library["name"].split(":")
    path = f"{group.replace('.', '/')}/{name}/{version}/{'-'.join([name, version, *classifier])}.jar"
    return path, library.get("url", LIBRARIES).rstrip("/") + "/" + path


def merge(profile: dict, base: dict) -> dict:
    """A loader's profile on top of the game's: its libraries come first, and win over other versions of the same."""
    def key(library: dict) -> tuple:
        group, name, _, *classifier = library["name"].split(":")
        return group, name, *classifier
    mine = {key(library) for library in profile["libraries"]}
    arguments = {kind: base["arguments"].get(kind, []) + profile.get("arguments", {}).get(kind, []) for kind in ("jvm", "game")}
    return {**base, "mainClass": profile["mainClass"], "arguments": arguments,
            "libraries": profile["libraries"] + [library for library in base["libraries"] if key(library) not in mine]}


def complete(store: Path, version: str) -> dict:
    """The whole profile of an installed `version`, with every file it names in `store`."""
    path = profile_path(store, version)
    profile = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    base = bichal_game.fetch_json(bichal_game.minecraft_url(profile.get("inheritsFrom", version)))
    # An installer leaves the game's own profile there as well.
    profile = merge(profile, base) if "inheritsFrom" in profile else base
    files = {}
    for library in profile["libraries"]:
        if allowed(library.get("rules", [])):
            target, url = library_file(library)
            if url:
                files[store / "libraries" / target] = url
    index = base["assetIndex"]
    index_file = store / "assets" / "indexes" / f"{index['id']}.json"
    fetch_all({**files, index_file: index["url"],
               store / "versions" / version / f"{version}.jar": base["downloads"]["client"]["url"]})
    objects = json.loads(index_file.read_text(encoding="utf-8"))["objects"]
    hashes = {o["hash"] for name, o in objects.items() if not name.startswith("minecraft/sounds/")}
    fetch_all({store / "assets" / "objects" / h[:2] / h: f"{ASSETS}/{h[:2]}/{h}" for h in hashes})
    return profile


def fetch_all(files: dict[Path, str]) -> None:
    missing = {target: url for target, url in files.items() if not target.is_file()}
    for folder in {target.parent for target in missing}:
        folder.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        list(pool.map(lambda file: bichal_game.download(file[1], file[0]), missing.items()))


# --------------------------------------------------------------------------- starting


def launch_command(profile: dict, store: Path, version: str, game: Path, jvm_args: list[str]) -> list[str]:
    libraries = store / "libraries"
    classpath = [str(libraries / library_file(library)[0]) for library in profile["libraries"]
                 if allowed(library.get("rules", []))]
    classpath.append(str(store / "versions" / version / f"{version}.jar"))
    values = {
        "library_directory": libraries, "classpath_separator": os.pathsep, "classpath": os.pathsep.join(dict.fromkeys(classpath)),
        "natives_directory": store / "natives", "launcher_name": "bichal", "launcher_version": "1",
        "version_name": version, "version_type": "release", "game_directory": game,
        "assets_root": store / "assets", "assets_index_name": profile["assetIndex"]["id"],
        "auth_player_name": "Player", "auth_uuid": "0" * 32, "auth_access_token": "0", "auth_xuid": "0",
        "clientid": "0", "user_type": "legacy",
    }

    def arguments(kind: str) -> list[str]:
        out = []
        for argument in profile["arguments"][kind]:
            if isinstance(argument, dict):
                if not allowed(argument["rules"]):
                    continue
                argument = argument["value"]
            out += [argument] if isinstance(argument, str) else argument
        return [re.sub(r"\$\{(\w+)}", lambda m: str(values[m[1]]), argument) for argument in out]

    return ["java", *arguments("jvm"), *jvm_args, profile["mainClass"], *arguments("game")]
