"""Offline tests for what runs real games, with shell scripts in the games' place."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import bichal_compat
import bichal_game
import bichal_join
import bichal_launcher
import bichal_mspt
from bichal_game import Server
from bichal_mod import BichalError

DONE = """echo '[12:00:00] [Server thread/INFO]: Done (1.2s)! For help, type "help"'"""


class GameTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def server(self, script: str) -> Server:
        return Server(self.root, {"PATH": "/usr/bin:/bin"}, ["bash", "-c", script])

    def assertStopped(self, pid_file: str) -> None:
        pid = int((self.root / pid_file).read_text())
        stat = Path(f"/proc/{pid}/stat")
        self.assertTrue(not stat.is_file() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z", "still running")


class Servers(GameTest):
    def test_start_and_stop(self):
        with self.server(f"{DONE}; read -r line; echo \"got $line\"") as server:
            self.assertTrue(server.start(20))
            self.assertEqual(server.stop(), 0)
        self.assertEqual(server.lines[-1], "got stop")
        self.assertIn("got stop", server.log.read_text())

    def test_one_that_stops_before_it_is_up(self):
        with self.server("echo no; exit 3") as server:
            self.assertFalse(server.start(20))
            self.assertEqual(server.stop(), 3)

    def test_windows_cleanup_after_exit_and_on_timeout(self):
        game = mock.Mock(pid=123)
        with mock.patch.object(bichal_game.os, "name", "nt"), mock.patch.object(bichal_game.subprocess, "run") as run:
            game.poll.return_value = 0
            bichal_game.kill_tree(game)
            run.assert_not_called()
            game.poll.side_effect = [None, 1]
            bichal_game.kill_tree(game)
            self.assertEqual(run.call_args.args[0], ["taskkill", "/PID", "123", "/T", "/F"])
            game.wait.assert_called_once()
            game.kill.assert_not_called()

    def test_nothing_stays_behind(self):
        with self.assertRaises(RuntimeError), self.server(f"sleep 300 & echo $! > game.pid; {DONE}; wait") as server:
            self.assertTrue(server.start(20))
            raise RuntimeError("the check broke")
        self.assertStopped("game.pid")

    def test_a_game_past_its_time_is_stopped_with_its_script(self):
        log = self.root / "log"
        script = "sleep 300 & echo $! > game.pid; echo up; wait"
        self.assertIsNone(bichal_game.run_logged(["bash", "-c", script], self.root, {"PATH": "/usr/bin:/bin"}, log, 1))
        self.assertStopped("game.pid")
        self.assertEqual(bichal_game.run_logged(["bash", "-c", "exit 4"], self.root, {}, log, 20), 4)


class Launcher(GameTest):
    """What bichal_launcher makes of the profiles, with the downloads left out."""

    GAME = {
        "mainClass": "net.minecraft.client.main.Main", "assetIndex": {"id": "5", "url": "u/5.json"},
        "downloads": {"client": {"url": "u/client.jar"}},
        "libraries": [
            {"name": "org.ow2.asm:asm:9.3", "downloads": {"artifact": {"path": "asm-9.3.jar", "url": "u/asm-9.3.jar"}}},
            {"name": "org.lwjgl:lwjgl:3.3.1:natives-linux", "rules": [{"action": "allow", "os": {"name": "linux"}}],
             "downloads": {"artifact": {"path": "lwjgl-linux.jar", "url": "u/lwjgl-linux.jar"}}},
            {"name": "org.lwjgl:lwjgl:3.3.1:natives-macos", "rules": [{"action": "allow", "os": {"name": "osx"}}],
             "downloads": {"artifact": {"path": "lwjgl-macos.jar", "url": "u/lwjgl-macos.jar"}}}],
        "arguments": {
            "jvm": [{"rules": [{"action": "allow", "os": {"name": "osx"}}], "value": ["-XstartOnFirstThread"]}, "-cp", "${classpath}"],
            "game": ["--gameDir", "${game_directory}", "--assetIndex", "${assets_index_name}",
                     {"rules": [{"action": "allow", "features": {"is_demo_user": True}}], "value": "--demo"}]}}
    FABRIC = {
        "inheritsFrom": "1.20.1", "mainClass": "net.fabricmc.Knot", "arguments": {"jvm": ["-DFabric"], "game": []},
        "libraries": [{"name": "org.ow2.asm:asm:9.7", "url": "https://maven.example/"}]}

    def test_minecraft_alone_where_an_installer_left_its_profile(self):
        bichal_launcher.write_profile(self.root / "work" / "minecraft", "1.20.1", self.GAME)
        client, _ = self.client(lambda root, work: bichal_launcher.Client.vanilla(root, work, "1.20.1", 17, []))
        self.assertEqual(client.command().count("--gameDir"), 1)

    def test_installing_again_after_a_failure(self):
        installer = self.root / "installer.jar"
        with zipfile.ZipFile(installer, "w") as jar:
            jar.writestr("install_profile.json", '{"version": "neoforge-20.4.253"}')
        outcomes = iter([BichalError("no network"), None])
        runs = []

        def run_installer(_, option: str, store: Path, env: dict) -> None:
            runs.append(option)
            bichal_launcher.write_profile(store, "neoforge-20.4.253", self.FABRIC)
            if failure := next(outcomes):
                raise failure

        def install() -> str:
            return bichal_launcher.install(self.root / "store", "20.4.253", 17, self.root)

        with mock.patch.multiple(bichal_game, loader_installer=lambda *_: installer, run_installer=run_installer), \
                mock.patch.object(bichal_launcher, "java_env", lambda _: {}):
            with self.assertRaises(BichalError):
                install()
            self.assertEqual([install(), install()], ["neoforge-20.4.253"] * 2)
        self.assertEqual(runs, ["--installClient"] * 2)

    def client(self, make) -> tuple[bichal_launcher.Client, dict]:
        fetched = {}

        def download(url: str, target: Path) -> Path:
            fetched[target.name] = url
            target.write_text('{"objects": {"minecraft/sounds/a.ogg": {"hash": "aa1"}, "minecraft/lang/es_es.json": {"hash": "bb2"}}}')
            return target

        with mock.patch.multiple(bichal_game, download=download, minecraft_url=lambda mc: mc,
                                 fetch_json=lambda url: self.FABRIC if "loader" in url else self.GAME):
            return make(self.root / "client", self.root / "work"), fetched

    def test_minecraft_alone(self):
        client, fetched = self.client(lambda root, work: bichal_launcher.Client.vanilla(root, work, "1.20.1", 17, ["narrator:0"]))
        self.assertEqual(set(fetched), {"5.json", "1.20.1.jar", "asm-9.3.jar", "lwjgl-linux.jar", "bb2"})
        self.assertEqual((client.game / "options.txt").read_text(), "narrator:0\n")
        command = " ".join(client.command())
        self.assertIn(f"net.minecraft.client.main.Main --gameDir {client.game} --assetIndex 5", command)
        for absent in ("--demo", "XstartOnFirstThread", "macos", "${"):
            self.assertNotIn(absent, command)

    def test_the_files_of_each_system(self):
        def allowed(system: str, machine: str, **on) -> bool:
            with mock.patch.multiple(bichal_launcher.platform, system=lambda: system, machine=lambda: machine):
                return bichal_launcher.allowed([{"action": "allow", "os": on}])

        systems = {"Linux": "linux", "Windows": "windows", "Darwin": "osx"}
        for system in systems:
            self.assertEqual([name for name in systems.values() if allowed(system, "x86_64", name=name)], [systems[system]])
        self.assertTrue(allowed("Windows", "AMD64", arch="x86_64"))
        self.assertFalse(allowed("Windows", "AMD64", arch="x86"))

    def test_a_loader_on_top(self):
        client, fetched = self.client(lambda root, work: bichal_launcher.Client.of(
            root, work, "1.20.1", "fabric-0.19.5", 17, [], jvm_args=["-Dx=$y"], program_args=["--quickPlayMultiplayer", "localhost"]))
        self.assertEqual(fetched["asm-9.7.jar"], "https://maven.example/org/ow2/asm/asm/9.7/asm-9.7.jar")
        self.assertNotIn("asm-9.3.jar", fetched)
        command = client.command()
        main = command.index("net.fabricmc.Knot")
        self.assertEqual(command[main - 2:main], ["-DFabric", "-Dx=$y"])
        self.assertEqual(command[-2:], ["--quickPlayMultiplayer", "localhost"])
        self.assertIn("fabric-loader-0.19.5-1.20.1.jar", " ".join(command))

    def test_installers(self):
        with mock.patch.object(bichal_game, "download", lambda url, target: url.removeprefix("https://maven.")):
            self.assertEqual(
                [bichal_game.loader_installer(loader, self.root) for loader in ("21.1.248", "1.20.1-47.4.32", "neoforge-1.20.1-47.1.106")],
                ["neoforged.net/releases/net/neoforged/neoforge/21.1.248/neoforge-21.1.248-installer.jar",
                 "minecraftforge.net/net/minecraftforge/forge/1.20.1-47.4.32/forge-1.20.1-47.4.32-installer.jar",
                 "neoforged.net/releases/net/neoforged/forge/1.20.1-47.1.106/forge-1.20.1-47.1.106-installer.jar"])


class Compat(GameTest):
    def verdict(self, report: str | None, code: int | None, crashed: bool = False) -> tuple[bool, list[str]]:
        log, path = self.root / "log", self.root / "report.txt"
        log.write_text("java.lang.IllegalStateException: boom\n\tat a.B.c(B.java:1)\n")
        if report is not None:
            path.write_text(report)
        if crashed:
            (self.root / "crash-reports").mkdir()
            (self.root / "crash-reports" / "crash-1.txt").write_text("Description: Ticking entity\n")
        return bichal_compat.verdict(path, "server", code, self.root, log)

    def test_a_pass_needs_a_clean_end(self):
        self.assertEqual(self.verdict("demo PASS\nall good\n", 0), (True, ["demo PASS", "all good"]))
        for code, crashed, why in ((None, False, "did not stop"), (1, False, "exit code 1"), (0, True, "crashed")):
            passed, lines = self.verdict("demo PASS\n", code, crashed)
            self.assertFalse(passed)
            self.assertIn(why, lines[0])

    def test_failures(self):
        self.assertEqual(self.verdict("demo FAIL\nwhy\n", 0), (False, ["demo FAIL", "why"]))
        (self.root / "report.txt").unlink()
        passed, lines = self.verdict(None, 1)
        self.assertFalse(passed)
        self.assertIn("java.lang.IllegalStateException: boom", lines)

    def test_smoke(self):
        self.assertEqual(bichal_compat.smoke(self.server(f"{DONE}; read -r line"), 20)[0], True)
        ok, lines = bichal_compat.smoke(self.server("echo no; exit 1"), 20)
        self.assertFalse(ok)
        self.assertEqual(lines[0], "server never started, exit code 1")
        self.assertFalse(bichal_compat.smoke(self.server(f"{DONE}; read -r line; exit 1"), 20)[0])


class Join(GameTest):
    def test_outcome(self):
        info = "[12:00:00] [Server thread/INFO] [minecraft/MinecraftServer]: "
        self.assertEqual(bichal_join.outcome_of(info + "Dev joined the game"), "join")
        self.assertEqual(bichal_join.outcome_of(info + "Dev lost connection: Incompatible client!"), "refused")
        self.assertIsNone(bichal_join.outcome_of(info + "UUID of player Dev is 1"))
        self.assertIsNone(bichal_join.outcome_of("  - incompatible with nothing"))

    def test_the_client_joins(self):
        class Fake:
            game = self.root

            def __init__(self, script: str):
                self.script = script

            def command(self):
                return ["bash", "-c", self.script]

            def env(self):
                return {"PATH": "/usr/bin:/bin"}

        joined = "echo '[12:00:01] [Server thread/INFO]: Dev joined the game'"
        with self.server(f"{DONE}; until [ -e knock ]; do sleep 0.1; done; {joined}; read -r line") as server:
            self.assertTrue(server.start(20))
            log = self.root / "client.log"
            self.assertEqual(bichal_join.join(server, Fake("exit 1"), log, 20), ("client exited", []))
            self.assertEqual(bichal_join.join(server, Fake("echo ModLoadingException; sleep 60"), log, 20)[0],
                             "client failed to start")
            self.assertEqual(bichal_join.join(server, Fake("echo $$ > game.pid; touch knock; sleep 300"), log, 20),
                             ("join", []))
        self.assertStopped("game.pid")


class Mspt(GameTest):
    def test_a_measurement_without_an_answer_is_an_error(self):
        script = f"{DONE}; read -r line; echo \"[INFO]: Sprint completed with 100 ticks per second, or 2,50 ms per tick\"; read -r line"
        with self.server(script) as server:
            self.assertTrue(server.start(20))
            console = bichal_mspt.Console(server)
            self.assertEqual(console.sprint(100), 2.5)
            with self.assertRaisesRegex(bichal_mspt.NotMeasured, "stopped"):
                console.sprint(100)


if __name__ == "__main__":
    unittest.main()
