"""Offline tests for bichal_publish (python -m unittest discover publishing)."""
import contextlib
import hashlib
import io
import json
import os
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import bichal_publish as pp

TOML = textwrap.dedent('''
    [mod]
    id = "demo"
    name = "Demo"
    version = "1.2.0"
    side = "CLIENT"
    issues = "https://github.com/bichal/Demo/issues"

    [stonecutter]
    versions = ["1.21.1", "26.1"]
    vcs_version = "1.21.1"

    [publish]
    modrinth_id = "AAAA"
    curseforge_id = "123"
    curseforge_slug = "demo"
    platforms = ["windows", "linux", "java"]

    [publish.dependencies.celeris]
    type = "required"
    modrinth = "sQphaM3I"
    curseforge = "celeris"
    github = "bichal/Celeris"

    ["1.21.1"]
    minecraft_version = "1.21.1"
    game_versions = ["1.21", "1.21.1"]

    ["26.1"]
    minecraft_version = "26.1"
    game_versions = ["26.1", "26.2"]
''')

README = textwrap.dedent('''
    ![Banner](./docs/media/banner.png)

    **Demo** does things. See [the license](LICENSE) and [docs](https://example.com).
    Requires [Celeris](https://github.com/bichal/Celeris).

    <div align="center">
    <img alt="Shot" src="docs/media/shot.png" style="width:50%">
    </div>

    | Feature | Note |
    |:---|:---:|
    | Fast | yes |

    <!-- publish:off -->
    ## Building
    ./gradlew build
    <!-- publish:on -->

    ## Requirements
    Java 21.

    <!-- bichal:footer -->
    Made by **Bichal**
    <!-- /bichal:footer -->
''')


def make_mod(tmp: Path) -> Path:
    (tmp / "mod.stonecutter.properties.toml").write_text(TOML)
    (tmp / "README.md").write_text(README)
    (tmp / "docs" / "changelogs").mkdir(parents=True)
    (tmp / "docs" / "changelogs" / "1.2.0.md").write_text("# Changelog\n\n* Thing\n")
    libs = tmp / "build" / "libs" / "1.2.0"
    libs.mkdir(parents=True)
    for build in ("1.21.1", "26.1"):
        for suffix in ("", "-sources", "-windows", "-linux", "-java", "-dev"):
            with zipfile.ZipFile(libs / f"demo-1.2.0+{build}{suffix}.jar", "w") as z:
                z.writestr("x.txt", build + suffix)
    return tmp


class FakeCurseForge(pp.CurseForgeVersions):
    def __init__(self):
        types = [{"id": 1, "slug": "minecraft-1-21"}, {"id": 2, "slug": "modloader"},
                 {"id": 3, "slug": "java"}, {"id": 4, "slug": "environment"}]
        versions = [{"id": 10, "name": "1.21", "gameVersionTypeID": 1}, {"id": 11, "name": "1.21.1", "gameVersionTypeID": 1},
                    {"id": 20, "name": "NeoForge", "gameVersionTypeID": 2}, {"id": 30, "name": "Java 21", "gameVersionTypeID": 3},
                    {"id": 31, "name": "Java 25", "gameVersionTypeID": 3}, {"id": 40, "name": "Client", "gameVersionTypeID": 4},
                    {"id": 41, "name": "Server", "gameVersionTypeID": 4}]
        super().__init__(versions, types)


class Labels(unittest.TestCase):
    def test_range_label(self):
        self.assertEqual(pp.range_label(["1.21", "1.21.1", "1.21.6"]), "1.21.(0-6)")
        self.assertEqual(pp.range_label(["1.21.7", "1.21.10"]), "1.21.(7-10)")
        self.assertEqual(pp.range_label(["26.1", "26.3"]), "26.(1-3)")
        self.assertEqual(pp.range_label(["1.21.11"]), "1.21.11")

    def test_java(self):
        self.assertEqual(pp.java_for("1.21.1"), 21)
        self.assertEqual(pp.java_for("26.1"), 25)


class Description(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = pp.load_config(make_mod(Path(self.tmp.name)))

    def tearDown(self):
        self.tmp.cleanup()

    def test_published_markdown(self):
        md = pp.published_markdown(README, self.cfg)
        self.assertNotIn("Building", md)
        self.assertIn("https://raw.githubusercontent.com/bichal/Demo/main/docs/media/banner.png", md)
        self.assertIn("https://raw.githubusercontent.com/bichal/Demo/main/docs/media/shot.png", md)
        self.assertIn("[the license](https://github.com/bichal/Demo/blob/main/LICENSE)", md)
        self.assertIn("[docs](https://example.com)", md)

    def test_bichal_markers_dropped_content_kept(self):
        md = pp.published_markdown(README, self.cfg)
        self.assertNotIn("bichal:footer", md)
        self.assertIn("Made by **Bichal**", md)

    def test_publish_only_blocks_per_site(self):
        readme = ("<!-- publish:only modrinth -->\n[Modrinth](https://modrinth.com/mod/x)\n<!-- /publish:only -->\n"
                  "<!-- publish:only curseforge -->\n[CurseForge](https://www.curseforge.com/minecraft/mc-mods/x)\n<!-- /publish:only -->\n"
                  "Text stays.\n")
        mr = pp.published_markdown(readme, self.cfg, "modrinth")
        cf = pp.published_markdown(readme, self.cfg, "curseforge")
        self.assertIn("[Modrinth]", mr)
        self.assertNotIn("CurseForge", mr)
        self.assertIn("[CurseForge]", cf)
        self.assertNotIn("Modrinth", cf)
        self.assertIn("Text stays.", mr)
        self.assertIn("Text stays.", cf)

    def test_dependency_links_per_site(self):
        self.assertIn("[Celeris](https://modrinth.com/mod/sQphaM3I)", pp.published_markdown(README, self.cfg, "modrinth"))
        self.assertIn("[Celeris](https://www.curseforge.com/minecraft/mc-mods/celeris)",
                      pp.published_markdown(README, self.cfg, "curseforge"))

    def test_range_must_match_game_versions(self):
        root = Path(self.tmp.name)
        bad = (root / "mod.stonecutter.properties.toml").read_text().replace(
            'game_versions = ["1.21", "1.21.1"]', 'game_versions = ["1.21", "1.21.1"]\nminecraft_version_range = "[1.21.1,1.21.2)"')
        (root / "mod.stonecutter.properties.toml").write_text(bad)
        with self.assertRaises(pp.PublishError):
            pp.load_config(root)

    def test_curseforge_html(self):
        h = pp.curseforge_html(pp.published_markdown(README, self.cfg))
        self.assertNotIn("<div", h)
        self.assertNotIn("width:50%", h)
        self.assertIn('<img alt="Shot" src="https://raw.githubusercontent.com/bichal/Demo/main/docs/media/shot.png"/>', h)
        self.assertIn('<th style="text-align:center">', h)
        self.assertIn('rel="noopener nofollow"', h)
        self.assertIn("<table>", h)

    def test_lint(self):
        warnings = pp.lint_readme(README)
        self.assertTrue(any("style=" in w for w in warnings))


class Plan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = make_mod(Path(self.tmp.name))
        self.cfg = pp.load_config(root)
        self.plan = pp.build_plan(self.cfg, root / "build" / "libs", "v1.2.0")

    def tearDown(self):
        self.tmp.cleanup()

    def test_files(self):
        f = self.plan["files"][0]
        self.assertEqual(f["version_number"], "1.2.0-1.21.(0-1)")
        self.assertEqual(f["display_name"], "1.2.0 1.21–1.21.1")
        self.assertTrue(f["universal"].endswith("demo-1.2.0+1.21.1.jar"))
        self.assertEqual(sorted(f["platforms"]), ["java", "linux", "windows"])
        self.assertTrue(f["sources"].endswith("-sources.jar"))
        self.assertEqual(self.plan["files"][1]["java"], 25)

    def test_check_offline(self):
        self.assertEqual(pp.check_plan(self.plan, sites=[]), [])
        Path(self.plan["files"][0]["platforms"]["linux"]).unlink()
        root = self.cfg.root
        self.assertEqual(pp.check_plan(pp.build_plan(self.cfg, root / "build" / "libs", "v1.2.0"), sites=[]),
                         ["no linux jar built for 1.21.1"])
        bad = dict(self.plan, tag="v9.9.9")
        self.assertTrue(any("does not match" in e for e in pp.check_plan(bad, sites=[])))

    def test_a_range_may_start_before_what_is_published(self):
        toml = self.cfg.root / "mod.stonecutter.properties.toml"
        block = '["1.21.1"]\n'
        for start, fine in ("1.20.5", True), ("1.21", True), ("1.21.1", False):
            toml.write_text(TOML.replace(block, f'{block}minecraft_version_range = "[{start},1.21.2)"\n'))
            if fine:
                pp.load_config(self.cfg.root)
            else:
                with self.assertRaisesRegex(pp.PublishError, "starts at 1.21.1, after game_versions"):
                    pp.load_config(self.cfg.root)

    def test_offered_downloads(self):
        root = self.cfg.root
        with zipfile.ZipFile(root / "build" / "libs" / "1.2.0" / "demo-1.2.0+26.1.jar", "a") as z:
            z.writestr("META-INF/demo.required-mods.properties", textwrap.dedent(f"""\
                celeris.name=Celeris
                celeris.size=7
                celeris.linux.size=7
                celeris.sha256={hashlib.sha256(b"celeris").hexdigest()}
                celeris.url=https://example.com/celeris.jar
                celeris.linux.sha256={hashlib.sha256(b"celeris").hexdigest()}
                celeris.linux.url=https://example.com/celeris-linux.jar
                """))
        plan = pp.build_plan(self.cfg, root / "build" / "libs", "v1.2.0")
        self.assertEqual([list(f["downloads"]) for f in plan["files"]], [[], ["celeris", "celeris.linux"]])
        for answer, problem in ({"return_value": b"celeris"}, None), ({"return_value": b"other"}, "is not the celeris that 26.1"), \
                ({"side_effect": pp.PublishError("HTTP 404")}, "26.1 offers to download celeris: HTTP 404"):
            with mock.patch.object(pp, "http_bytes", **answer):
                errors = pp.check_plan(plan, sites=["github"])
            self.assertEqual(len(errors), 2 if problem else 0)
            self.assertIn(problem or "", "".join(errors))
        self.assertEqual(pp.check_plan(plan, sites=[]), [])
        self.cfg.offered = ["celeris"]
        self.assertEqual(pp.check_plan(pp.build_plan(self.cfg, root / "build" / "libs", "v1.2.0"), sites=[]),
                         ["the jar for 1.21.1 does not say where to download celeris"])
        # Until that version is out, there is nothing to look for.
        self.cfg.unreleased = ["celeris"]
        self.assertEqual(pp.build_plan(self.cfg, root / "build" / "libs", "v1.2.0")["files"][1]["downloads"], {})
        self.assertEqual(pp.check_plan(pp.build_plan(self.cfg, root / "build" / "libs", "v1.2.0"), sites=[]), [])

    def test_sides(self):
        self.assertEqual(self.plan["mod"]["client_side"], "required")
        self.assertEqual(self.plan["mod"]["server_side"], "unsupported")
        self.assertEqual(self.plan["curseforge"]["environments"], ["Client"])

    def test_modrinth_payload(self):
        data = pp.modrinth_payload(self.plan, self.plan["files"][0])
        self.assertEqual(data["dependencies"], [{"project_id": "sQphaM3I", "dependency_type": "required"}])
        self.assertEqual(data["loaders"], ["neoforge"])
        self.assertEqual(data["version_type"], "release")

    def test_curseforge_ids_and_payload(self):
        errors = []
        cf = FakeCurseForge()
        ids = cf.ids(self.plan["files"][0], self.plan, errors)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(ids), [10, 11, 20, 30, 40])
        payload = pp.curseforge_payload(self.plan, self.plan["files"][0], ids)
        self.assertEqual(payload["relations"], {"projects": [{"slug": "celeris", "type": "requiredDependency"}]})
        self.assertEqual(payload["changelogType"], "markdown")
        # 26.x is unknown to this fake CurseForge: reported, never silently dropped.
        cf.ids(self.plan["files"][1], self.plan, errors)
        self.assertTrue(any("'26.1'" in e for e in errors))

    def test_github_body_and_preview(self):
        body = pp.github_release_body(self.plan)
        self.assertIn("demo-1.2.0+1.21.1-windows.jar", body)
        self.assertIn("https://www.curseforge.com/minecraft/mc-mods/demo", body)
        page = pp.preview_html(self.plan, pp.published_markdown(README, self.cfg), "<p>cf</p>")
        self.assertIn("release preview (not published)", page)
        self.assertNotIn("-dev.jar", json.dumps(self.plan))

    def test_dry_run_publish(self):
        out = Path(self.tmp.name) / "out"
        rc = pp.main(["publish", "--mod", self.tmp.name, "--tag", "v1.2.0", "--out", str(out),
                      "--dry-run", "--offline"])
        self.assertEqual(rc, 0)
        self.assertIn("demo-1.2.0+26.1-java.jar", (out / "SHA256SUMS.txt").read_text())
        self.assertFalse(Path("SHA256SUMS.txt").exists(), "nothing is written outside --out")
        self.assertTrue((out / "preview.html").exists())
        self.assertIn("modrinth: create 1.2.0 1.21–1.21.1", (out / "publish.log").read_text())

    def test_existing_release_gets_empty_title_and_notes(self):
        out = Path(self.tmp.name) / "out-gh"
        out.mkdir()
        calls = []

        class Done:
            def __init__(self, stdout=""):
                self.returncode, self.stdout = 0, stdout

        def run(cmd, **kwargs):
            calls.append(cmd)
            return Done(json.dumps({"name": "", "body": "Kept"})) if cmd[2] == "view" else Done()

        saved = pp.subprocess.run
        pp.subprocess.run = run
        try:
            pp.publish_github(self.plan, False, lambda line: None, out)
        finally:
            pp.subprocess.run = saved
        edit = [c for c in calls if c[2] == "edit"]
        repo = ["--repo", self.plan["mod"]["github"]]
        self.assertEqual(edit, [["gh", "release", "edit", "v1.2.0", *repo, "--title", "Demo 1.2.0"]])
        self.assertTrue(all(c[4:6] == repo for c in calls), calls)
        self.assertEqual(calls[-1][:4], ["gh", "release", "upload", "v1.2.0"])

    def test_missing_site_token_skips_that_site(self):
        out = Path(self.tmp.name) / "out-real"
        calls = []
        saved = pp.TARGETS["github"], {k: os.environ.pop(k, None) for k in pp.SITE_TOKENS.values()}
        pp.TARGETS["github"] = lambda plan, dry, log, out: calls.append("github")
        try:
            rc = pp.main(["publish", "--mod", self.tmp.name, "--tag", "v1.2.0", "--out", str(out), "--offline"])
        finally:
            pp.TARGETS["github"] = saved[0]
            for k, v in saved[1].items():
                if v is not None:
                    os.environ[k] = v
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["github"])
        log = (out / "publish.log").read_text()
        self.assertIn("modrinth: MODRINTH_TOKEN is not available to this repository, skipped", log)
        self.assertIn("targets=curseforge", log)


class Modrinth(unittest.TestCase):
    """Publishing to Modrinth, with the site replaced."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = make_mod(Path(self.tmp.name))
        self.plan = pp.build_plan(pp.load_config(root), root / "build" / "libs", "v1.2.0")
        self.existing, self.calls = [], []

    def tearDown(self):
        self.tmp.cleanup()

    def publish(self):
        def http_json(method, url, token=None, body=None, headers=None):
            if method == "GET":
                return self.existing
            self.calls.append((method, url.rsplit("/", 1)[-1], body))

        def http_multipart(url, fields, files, headers):
            self.calls.append(("POST", json.loads(fields["data"])["version_number"], None))

        with mock.patch.object(pp, "http_json", http_json), mock.patch.object(pp, "http_multipart", http_multipart), \
                mock.patch.dict(os.environ, {"MODRINTH_TOKEN": "t"}):
            pp.publish_modrinth(self.plan, False, lambda line: None, Path(self.tmp.name))
        return self.calls

    @staticmethod
    def version(number, id_, games, day, featured=True):
        return {"version_number": number, "id": id_, "featured": featured, "game_versions": games,
                "loaders": ["neoforge"], "date_published": f"2026-01-{day:02}T10:00:00.000000Z"}

    def test_a_retried_release_finishes_unfeaturing(self):
        self.existing = [self.version("1.2.0-1.21.(0-1)", "new", ["1.21", "1.21.1"], 3),
                         self.version("1.1.0-1.21.1", "old", ["1.21.1"], 2),
                         self.version("1.0.0-1.21.1", "older", ["1.21.1"], 1, featured=False)]
        self.assertEqual(self.publish(), [("PATCH", "old", {"featured": False}), ("POST", "1.2.0-26.(1-2)", None)])

    def test_the_project_gets_the_mods_summary_with_its_description(self):
        root = Path(self.tmp.name)
        toml = root / "mod.stonecutter.properties.toml"
        with mock.patch.object(pp, "http_json", lambda method, url, token, body: self.calls.append((method, url.rsplit("/", 1)[-1], body))), \
                mock.patch.dict(os.environ, {"MODRINTH_TOKEN": "t"}):
            pp.sync_modrinth(pp.load_config(root), "body", False, lambda line: None)
            toml.write_text(toml.read_text().replace('name = "Demo"', 'name = "Demo"\ndescription = "Does things."'))
            pp.sync_modrinth(pp.load_config(root), "body", False, lambda line: None)
        self.assertEqual([call[:2] for call in self.calls], [("PATCH", "AAAA")] * 2)
        self.assertNotIn("description", self.calls[0][2])  # nothing to say: the one on the site stays
        self.assertEqual((self.calls[1][2]["body"], self.calls[1][2]["description"]), ("body", "Does things."))

    def test_a_retried_release_leaves_a_newer_one_featured(self):
        self.existing = [self.version("1.3.0-1.21.1", "newer", ["1.21.1"], 4),
                         self.version("1.2.0-1.21.(0-1)", "this", ["1.21", "1.21.1"], 3)]
        self.assertEqual(self.publish(), [("POST", "1.2.0-26.(1-2)", None)])


    def test_a_beta_is_not_featured_and_leaves_the_release_so(self):
        root = Path(self.tmp.name)
        toml = root / "mod.stonecutter.properties.toml"
        toml.write_text(toml.read_text().replace('version = "1.2.0"', 'version = "1.2.0-beta.1"'))
        libs = root / "build" / "libs"
        (libs / "1.2.0").rename(libs / "1.2.0-beta.1")
        for jar in (libs / "1.2.0-beta.1").iterdir():
            jar.rename(jar.with_name(jar.name.replace("1.2.0", "1.2.0-beta.1")))
        self.plan = pp.build_plan(pp.load_config(root), libs, "v1.2.0-beta.1")
        self.assertEqual(self.plan["mod"]["release_type"], "beta")
        payload = pp.modrinth_payload(self.plan, self.plan["files"][0])
        self.assertTrue(payload["changelog"].startswith("> ⚠️ **Beta 1 of 1.2.0.** "), payload["changelog"])
        self.assertTrue(payload["changelog"].endswith("\n\n# Changelog\n\n* Thing\n"))
        self.assertTrue(pp.github_release_body(self.plan).startswith("> [!WARNING]\n> **Beta 1 of 1.2.0.** "))
        self.plan["mod"]["release_type"] = "alpha"
        self.assertTrue(pp.github_release_body(self.plan).startswith("> [!CAUTION]\n> "))
        self.assertEqual((payload["version_type"], payload["featured"]), ("beta", False))
        self.existing = [self.version("1.1.0-1.21.1", "old", ["1.21.1"], 2)]
        self.assertEqual([call[0] for call in self.publish()], ["POST", "POST"])


class Paste(unittest.TestCase):
    def test_curseforge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_mod(Path(tmp))
            for there, said in (("wl-copy", "in the clipboard"), (None, "no clipboard here: copy ")):
                with mock.patch.object(pp.shutil, "which", side_effect=lambda name: there if name == there else None), \
                        mock.patch.object(pp.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                        mock.patch.object(pp.webbrowser, "open") as opened, contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(pp.main(["curseforge", "--mod", str(root), "--out", str(root / "out")]), 0)
                self.assertIn(said, out.getvalue())
                self.assertIn("/projects/123/", opened.call_args.args[0])
                if there:
                    self.assertEqual(run.call_args.kwargs["input"], (root / "out" / "curseforge.html").read_bytes())
                else:
                    run.assert_not_called()


class Errors(unittest.TestCase):
    def test_a_site_that_does_not_answer(self):
        for error in (TimeoutError("timed out"), pp.urllib.error.URLError("refused"), pp.http.client.IncompleteRead(b"")):
            with mock.patch.object(pp.urllib.request, "urlopen", side_effect=error), self.assertRaises(pp.PublishError):
                pp.http_multipart("https://example.com", {"a": "b"}, {}, {})

    def test_the_log_survives_a_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            make_mod(Path(tmp))

            def fail(*_):
                raise pp.PublishError("no")

            with mock.patch.dict(pp.TARGETS, {"github": fail}):
                rc = pp.main(["publish", "--mod", tmp, "--out", str(out), "--targets", "github", "--offline"])
            self.assertEqual(rc, 1)
            self.assertIn("github: no", (out / "publish.log").read_text())

    def test_check_only_asks_the_sites_it_publishes_to(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_mod(Path(tmp))
            with mock.patch.object(pp, "http_json", side_effect=AssertionError("asked a site")):
                self.assertEqual(pp.main(["check", "--mod", tmp, "--out", f"{tmp}/out", "--targets", "github"]), 0)
            with self.assertRaises(SystemExit):
                pp.main(["check", "--mod", tmp, "--out", f"{tmp}/out", "--targets", "modrnth"])


class ForgePlan(unittest.TestCase):
    """The NeoForge build of Minecraft 1.20.1, which is one for Forge: a file for both."""

    def test_both_loaders_on_the_sites(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_mod(Path(tmp))
            toml = root / "mod.stonecutter.properties.toml"
            toml.write_text(toml.read_text().replace("1.21.1", "1.20.1").replace('"1.21"', '"1.20"')
                            .replace('vcs_version = "1.20.1"', 'vcs_version = "1.20.1"\nloaders = ["neoforge", "fabric"]'))
            plan = pp.build_plan(pp.load_config(root), root / "build" / "libs", "v1.2.0")
        forge = plan["files"][0]
        self.assertEqual((forge["build"], forge["java"]), ("1.20.1", 17))
        self.assertEqual((forge["display_name"], forge["version_number"]), ("1.2.0 1.20–1.20.1 Forge", "1.2.0-1.20.(0-1)"))
        self.assertEqual(pp.LOADERS[forge["loader"]]["modrinth"], ["forge", "neoforge"])
        errors = []
        FakeCurseForge().ids(forge, plan, errors)
        self.assertIn("CurseForge has no modloader version 'Forge' (1.20.1)", errors)
        self.assertNotIn("CurseForge has no modloader version 'NeoForge' (1.20.1)", errors)


class FabricPlan(unittest.TestCase):
    """[stonecutter] loaders = ["neoforge", "fabric"]: one file per loader and build."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = make_mod(Path(self.tmp.name))
        toml = root / "mod.stonecutter.properties.toml"
        toml.write_text(toml.read_text().replace('vcs_version = "1.21.1"', 'vcs_version = "1.21.1"\nloaders = ["neoforge", "fabric"]'))
        libs = root / "build" / "libs" / "1.2.0"
        for build in ("1.21.1", "26.1"):
            for suffix in ("", "-sources", "-windows", "-linux", "-java"):
                with zipfile.ZipFile(libs / f"demo-1.2.0+{build}-fabric{suffix}.jar", "w") as z:
                    z.writestr("x.txt", build + suffix)
        self.cfg = pp.load_config(root)
        self.plan = pp.build_plan(self.cfg, root / "build" / "libs", "v1.2.0")

    def tearDown(self):
        self.tmp.cleanup()

    def test_files_per_loader(self):
        files = {f["build"]: f for f in self.plan["files"]}
        self.assertEqual(sorted(files), ["1.21.1", "1.21.1-fabric", "26.1", "26.1-fabric"])
        neo, fabric = files["1.21.1"], files["1.21.1-fabric"]
        self.assertEqual(neo["version_number"], "1.2.0-1.21.(0-1)")  # unchanged from NeoForge-only releases
        self.assertEqual(fabric["version_number"], "1.2.0-1.21.(0-1)-fabric")
        self.assertEqual(fabric["display_name"], "1.2.0 1.21–1.21.1 Fabric")
        self.assertTrue(neo["universal"].endswith("demo-1.2.0+1.21.1.jar"))
        self.assertTrue(fabric["universal"].endswith("demo-1.2.0+1.21.1-fabric.jar"))
        self.assertTrue(fabric["sources"].endswith("demo-1.2.0+1.21.1-fabric-sources.jar"))
        self.assertEqual(list(fabric["platforms"]), ["windows", "linux", "java"])
        self.assertEqual(pp.check_plan(self.plan, sites=[]), [])

    def test_a_version_without_neoforge(self):
        toml = self.cfg.root / "mod.stonecutter.properties.toml"
        toml.write_text(toml.read_text().replace("loaders = [", 'fabric_only = ["26.1"]\nloaders = ['))
        self.assertEqual([b.name for b in pp.load_config(self.cfg.root).builds], ["1.21.1", "1.21.1-fabric", "26.1-fabric"])

    def test_sites_get_the_loader_and_fabric_api(self):
        fabric = next(f for f in self.plan["files"] if f["build"] == "1.21.1-fabric")
        data = pp.modrinth_payload(self.plan, fabric)
        self.assertEqual(data["loaders"], ["fabric"])
        self.assertIn({"project_id": "P7dR8mSH", "dependency_type": "required"}, data["dependencies"])
        neo = pp.modrinth_payload(self.plan, self.plan["files"][0])
        self.assertEqual(neo["loaders"], ["neoforge"])
        self.assertNotIn("P7dR8mSH", json.dumps(neo))
        payload = pp.curseforge_payload(self.plan, fabric, [])
        self.assertIn({"slug": "fabric-api", "type": "requiredDependency"}, payload["relations"]["projects"])
        errors = []
        FakeCurseForge().ids(fabric, self.plan, errors)
        self.assertIn("CurseForge has no modloader version 'Fabric' (1.21.1-fabric)", errors)


if __name__ == "__main__":
    unittest.main()
