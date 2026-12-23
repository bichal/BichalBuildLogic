"""Offline tests for what runs real games, with shell scripts in the games' place."""
import tempfile
import unittest
from pathlib import Path

import bichal_compat
import bichal_game
import bichal_join
import bichal_mspt
from bichal_game import Client, Server
from bichal_mod import BUILD_LOGIC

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


class Clients(GameTest):
    def test_project(self):
        client = Client.neoforge(self.root / "a", "21.0.167", 21, ["narrator:0"], jvm_args=["-Dx=$y"])
        build = (self.root / "a" / "build.gradle.kts").read_text()
        self.assertIn('version = "21.0.167"', build)
        self.assertIn('jvmArguments.addAll(listOf<String>("-Dx=\\$y"))', build)
        self.assertNotIn("{{", build)
        self.assertEqual((client.game / "options.txt").read_text(), "narrator:0\n")
        self.assertTrue((client.root / "gradlew").is_file())
        self.assertIn('neoFormVersion = "1.21.1-1"',
                      (Client.neoforge(self.root / "b", "1.21.1-1", 21, [], vanilla=True).root / "build.gradle.kts").read_text())

    def test_loom_only_remaps_obfuscated_versions(self):
        def build(minecraft: str) -> str:
            return (Client.fabric(self.root / minecraft, minecraft, "0.17.0", 21, []).root / "build.gradle.kts").read_text()
        self.assertIn("fabric-loom-remap", build("1.21.1"))
        self.assertIn("officialMojangMappings", build("1.21.1"))
        self.assertNotIn("remap", build("26.1"))
        self.assertNotIn("mappings(", build("26.1"))

    def test_the_wrapper_is_there(self):
        self.assertTrue((BUILD_LOGIC / "gradlew").is_file())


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
            root = self.root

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
