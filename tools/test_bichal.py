"""Offline tests for the bichal tool (python3 -m unittest discover -s tools)."""
import argparse
import contextlib
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import bichal
import bichal_ci
import bichal_compat
import bichal_maven
import bichal_release
import bichal_sync
import bichal_vendor
import bichal_versions
import bichal_wiki
from bichal_legal import Legal
from bichal_mod import BUILD_LOGIC, BichalError, catalog_version, load_mod, merge_tables, parse_dotenv, version_order

MOD_TOML = textwrap.dedent('''
    [mod]
    id = "demo"
    name = "Demo"
    group = "net.bichal.mods"
    package = "net.bichal.mods.demo"
    version = "1.0.0"
    issues = "https://github.com/bichal/Demo/issues"

    [natives.demo_native]
    cmake_dir = "native"
    platforms = ["windows-x86_64", "linux-x86_64", "linux-aarch64", "macos-aarch64"]
    ci_linux_script = "native/build-linux.sh"

    [natives.zstd]
    platforms = ["linux-x86_64", "windows-x86_64"]
    jar_name_linux = "libzstd.so.1"

    [legal.third_party]
    components = ["zstd"]

    [depends_on.celeris]
    version = "0.2.0"
    artifact = "net.bichal.mods:celeris-{mc}"
    repo = "bichal/Celeris"
    ci_build_from_source = true

    [publish]
    platforms = ["windows", "linux", "java"]

    [stonecutter]
    versions = ["1.21.1", "26.1"]
    vcs_version = "1.21.1"

    ["26.1"]
    minecraft_version = "26.1"
''')

README = textwrap.dedent('''
    # Demo

    <!-- publish:off -->
    <!-- bichal:license -->
    old license text
    <!-- /bichal:license -->
    <!-- publish:on -->

    <!-- bichal:footer -->
    <!-- /bichal:footer -->
''')


def make_mod(tmp: Path) -> Path:
    root = tmp / "Demo"
    root.mkdir()
    (root / "mod.stonecutter.properties.toml").write_text(MOD_TOML)
    (root / "README.md").write_text(README)
    (root / ".gitignore").write_text("build/\n# repomix output\nrepomix*\n\n*.log\n")
    (root / "stonecutter.gradle.kts").write_text('plugins {}\n\nstonecutter active "26.1"\n')
    (root / "src/main/resources").mkdir(parents=True)
    (root / "src/main/resources/LICENSE").write_text("old copy")
    return root


class DotEnv(unittest.TestCase):
    def test_parse(self):
        values = parse_dotenv('# c\nexport A=1\nB="two words"\nC=3 # note\nbad line\nD=\n')
        self.assertEqual(values, {"A": "1", "B": "two words", "C": "3", "D": ""})


class Merge(unittest.TestCase):
    def test_tables_replace_whole_but_subtables_merge(self):
        common = {"legal": {"holder": "P", "code": "X"}, "plugins": {"a": "1"}}
        mod = {"legal": {"third_party": {"components": ["zstd"]}}, "plugins": {"b": "2"}}
        merged = merge_tables(common, mod)
        self.assertEqual(merged["legal"], {"holder": "P", "code": "X", "third_party": {"components": ["zstd"]}})
        self.assertEqual(merged["plugins"], {"b": "2"})


    def test_version_blocks_merge_key_by_key(self):
        common = {"1.21.1": {"minecraft_version": "1.21.1", "neo_version": "21.1.248"},
                  "plugins": {"a": "1"}}
        mod = {"1.21.1": {"neo_version_range": "[21.1,21.2)", "neo_version": "21.1.300"}}
        merged = merge_tables(common, mod)
        self.assertEqual(merged["1.21.1"], {"minecraft_version": "1.21.1", "neo_version": "21.1.300",
                                            "neo_version_range": "[21.1,21.2)"})
        # nested tables named like a version still replace whole
        nested = merge_tables({"o": {"1.0": {"a": 1, "b": 2}}}, {"o": {"1.0": {"a": 3}}})
        self.assertEqual(nested["o"]["1.0"], {"a": 3})


class ModFixture(unittest.TestCase):
    """A fresh demo mod per test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_mod(Path(self.tmp.name))
        self.mod = load_mod(self.root)

    def tearDown(self):
        self.tmp.cleanup()


class Sync(ModFixture):

    def test_legal_files(self):
        files = Legal(self.mod).files()
        self.assertIn("DEMO LICENSING", files["LICENSE"])
        self.assertIn("Copyright (c) Bichal", files["LICENSE"])
        self.assertIn("Zstandard (zstd) (BSD-3-Clause)", files["LICENSE"])
        self.assertTrue(files["LICENSE-AGPL"].startswith("GNU AFFERO GENERAL PUBLIC LICENSE"))
        self.assertIn("Attribution-NonCommercial-ShareAlike", files["LICENSE-CC"])
        self.assertIn("Redistributions in binary form", files["NOTICE"])

    def test_unknown_component_is_an_error(self):
        toml = self.root / "mod.stonecutter.properties.toml"
        toml.write_text(toml.read_text().replace('components = ["zstd"]', 'components = ["nope"]'))
        with self.assertRaises(BichalError):
            Legal(load_mod(self.root))

    def test_shared_workflows_are_pinned_to_a_commit(self):
        bichal_sync.apply(bichal_sync.plan(self.mod))
        for name in ("ci.yml", "descriptions.yml"):
            text = (self.root / ".github" / "workflows" / name).read_text()
            self.assertNotIn(bichal_sync.PIN_MARK, text)
            self.assertNotIn("@main", text)
            self.assertNotIn("secrets: inherit", text)
            self.assertRegex(text, r"BichalBuildLogic/\.github/workflows/mod-[a-z]+\.yml@[0-9a-f]{40} # bichal-build-logic")

    def test_plan_and_apply(self):
        plan = bichal_sync.plan(self.mod)
        paths = {c.path: c.action for c in plan.changes}
        self.assertEqual(paths["src/main/resources/LICENSE"], "delete")
        self.assertEqual(paths["settings.gradle.kts"], "create")
        self.assertEqual(paths["gradlew"], "create")
        bichal_sync.apply(plan)
        self.assertEqual(bichal_sync.plan(load_mod(self.root)).changes, [])
        self.assertTrue(os.access(self.root / "gradlew", os.X_OK))
        self.assertIn('stonecutter active "26.1"', (self.root / "stonecutter.gradle.kts").read_text())
        self.assertIn("bichal.stonecutter", (self.root / "stonecutter.gradle.kts").read_text())
        readme = (self.root / "README.md").read_text()
        self.assertNotIn("old license text", readme)
        self.assertIn("| Zstandard (zstd) (bundled) |", readme)
        self.assertIn("Made by **Bichal**", readme)
        ignore = (self.root / ".gitignore").read_text()
        self.assertTrue(ignore.startswith(bichal_sync.GITIGNORE_BEGIN))
        self.assertEqual(ignore.count("repomix*"), 1)
        self.assertNotIn("# repomix output", ignore)
        self.assertIn("*.log", ignore)
        self.assertTrue((self.root / ".github/workflows/ci.yml").is_file())

    def test_missing_readme_block_is_a_note(self):
        (self.root / "README.md").write_text("# Demo\n")
        notes = bichal_sync.plan(load_mod(self.root)).notes
        self.assertTrue(any("bichal:license" in n for n in notes))

    def test_keep_lines(self):
        out = bichal_sync.keep_lines('a\nstonecutter active "1.21.1"\n', 'x\nstonecutter active "26.1"\n',
                                     ["^stonecutter active "])
        self.assertEqual(out, 'a\nstonecutter active "26.1"\n')


class Ci(ModFixture):

    def test_plan(self):
        plan = bichal_ci.plan(self.mod)
        matrix = json.loads(plan["natives"])["include"]
        keys = sorted(e["key"] for e in matrix)
        self.assertEqual(keys, ["linux", "macos-aarch64", "windows-x86_64"])
        linux = next(e for e in matrix if e["key"] == "linux")
        self.assertEqual(linux["script"], "native/build-linux.sh")
        self.assertIn("natives/linux/aarch64/libdemo_native.so", linux["outputs"])
        win = next(e for e in matrix if e["key"] == "windows-x86_64")
        self.assertEqual((win["runner"], win["file"]), ("windows-latest", "demo_native.dll"))
        self.assertEqual(win["cmake_args"], "")
        # Built on an Intel machine, for the other kind.
        mac = next(e for e in matrix if e["key"] == "macos-aarch64")
        self.assertEqual((mac["runner"], mac["file"]), ("macos-15-intel", "libdemo_native.dylib"))
        self.assertIn("-DCMAKE_OSX_ARCHITECTURES=arm64", mac["cmake_args"])
        self.assertEqual(plan["java"], "21\n25")
        self.assertEqual(json.loads(plan["source-deps"]), [{"id": "celeris", "repo": "bichal/Celeris", "versions": "1.21.1,26.1"}])
        self.assertEqual(plan["has-natives"], "true")

    def test_natives_key_follows_native_sources(self):
        key = bichal_ci.plan(self.mod)["natives-key"]
        self.assertTrue(key.startswith("natives-demo-"))
        self.assertEqual(key, bichal_ci.plan(load_mod(self.root))["natives-key"])
        cmake_dir = self.root / next(s["cmake_dir"] for s in self.mod.natives.values() if s.get("cmake_dir"))
        cmake_dir.mkdir(parents=True, exist_ok=True)
        (cmake_dir / "build").mkdir(exist_ok=True)
        (cmake_dir / "build" / "junk.o").write_text("ignored")
        self.assertEqual(key, bichal_ci.plan(load_mod(self.root))["natives-key"], "build output is not a source")
        (cmake_dir / "kernel.c").write_text("int x;")
        self.assertNotEqual(key, bichal_ci.plan(load_mod(self.root))["natives-key"])

    def test_natives_key_follows_the_promised_glibc(self):
        key = bichal_ci.plan(self.mod)["natives-key"]
        self.mod.natives["demo_native"]["glibc"] = "2.17"
        self.assertNotEqual(key, bichal_ci.plan(self.mod)["natives-key"], "a build made before was not checked against it")

    def upstream(self) -> tuple[str, str]:
        """A local git repository standing in for a third-party library: (url, commit)."""
        repo = self.root.parent / "upstream"
        (repo / "Source").mkdir(parents=True)
        (repo / "Source" / "lib_a.cpp").write_text("int a;\n")
        (repo / "Source" / "lib_cli_main.cpp").write_text("int main;\n")
        (repo / "Source" / "lib.h").write_text("#pragma once\n")
        (repo / "LICENSE.txt").write_text("Apache\n")
        for cmd in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)
        commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
                                text=True).stdout.strip()
        return str(repo), commit

    def vendored_mod(self, extra: str = ""):
        url, commit = self.upstream()
        toml = self.root / "mod.stonecutter.properties.toml"
        toml.write_text(toml.read_text() + textwrap.dedent(f'''
            [vendor.lib]
            git = "{url}"
            commit = "{commit}"
            dest = "native/vendor/lib"
            copy = ["Source/*.cpp", "Source/*.h"]
            skip = ["*_cli_*"]
            rename = {{ "LICENSE.txt" = "LICENSE" }}
            {extra}
        '''))
        return load_mod(self.root)

    def test_vendor_copies_flat_skips_and_is_idempotent(self):
        mod = self.vendored_mod()
        self.assertEqual(bichal_vendor.vendor(mod, check=True), 1)
        self.assertEqual(bichal_vendor.vendor(mod), 0)
        dest = self.root / "native/vendor/lib"
        self.assertEqual(sorted(p.name for p in dest.iterdir() if p.name != bichal_vendor.MARKER),
                         ["LICENSE", "lib.h", "lib_a.cpp"])
        self.assertEqual(bichal_vendor.vendor(mod, check=True), 0)
        (dest / "lib_a.cpp").write_text("changed")
        self.assertFalse(bichal_vendor.apply(mod, "lib", mod.config["vendor"]["lib"]), "marker says current")
        self.assertTrue(bichal_vendor.apply(mod, "lib", mod.config["vendor"]["lib"], force=True))
        self.assertEqual((dest / "lib_a.cpp").read_text(), "int a;\n")

    def test_vendor_patch_and_pin_change_refetch(self):
        patch = self.root / "native" / "lib.patch"
        patch.parent.mkdir(parents=True, exist_ok=True)
        patch.write_text("--- a/lib_a.cpp\n+++ b/lib_a.cpp\n@@ -1 +1 @@\n-int a;\n+int b;\n")
        mod = self.vendored_mod('patches = ["native/lib.patch"]')
        bichal_vendor.vendor(mod)
        self.assertEqual((self.root / "native/vendor/lib/lib_a.cpp").read_text(), "int b;\n")
        before = bichal_vendor.fingerprint(mod, mod.config["vendor"]["lib"])
        patch.write_text(patch.read_text().replace("int b", "int c"))
        self.assertNotEqual(before, bichal_vendor.fingerprint(mod, mod.config["vendor"]["lib"]))
        self.assertEqual(bichal_vendor.vendor(load_mod(self.root), check=True), 1, "a changed patch is out of date")

    def test_vendor_reports_a_pattern_that_matches_nothing(self):
        mod = self.vendored_mod()
        spec = dict(mod.config["vendor"]["lib"], copy=["Nope/*.cpp"])
        with self.assertRaises(BichalError):
            bichal_vendor.apply(mod, "lib", spec, force=True)

    def test_vendor_refuses_two_files_with_one_name(self):
        source = self.root / "upstream"
        for folder in ("a", "b"):
            (source / folder).mkdir(parents=True)
            (source / folder / "same.h").write_text(folder)
        spec = {"commit": "0" * 40, "dest": "native/vendor/x", "copy": ["*/same.h"]}
        with self.assertRaisesRegex(BichalError, "same file"):
            bichal_vendor.select(source, spec)

    def test_vendor_changes_the_natives_cache_key(self):
        before = bichal_ci.plan(self.mod)["natives-key"]
        after = bichal_ci.plan(self.vendored_mod())["natives-key"]
        self.assertNotEqual(before, after)

    def write_jars(self, natives_in_universal: list[str]):
        libs = self.root / "build" / "libs" / "1.0.0"
        libs.mkdir(parents=True)
        legal = ["META-INF/LICENSE", "META-INF/LICENSE-AGPL", "META-INF/LICENSE-CC", "META-INF/NOTICE"]
        base = libs / "demo-1.0.0+1.21.1"

        def jar(path, entries):
            with zipfile.ZipFile(path, "w") as z:
                for e in entries:
                    z.writestr(e, "x")
        jar(f"{base}.jar", legal + natives_in_universal)
        jar(f"{base}-sources.jar", ["META-INF/LICENSE"])
        for os_name in ("windows", "linux"):
            jar(f"{base}-{os_name}.jar", legal + [n for n in natives_in_universal if n.startswith(f"natives/{os_name}-")])
        jar(f"{base}-java.jar", legal)
        return self.root / "build" / "libs"

    def test_verify_jars(self):
        everything = [bichal_ci.jar_entry(lib, spec, p) for lib, spec in self.mod.natives.items()
                      for p in spec["platforms"]]
        self.assertIn("natives/linux-x86_64/libzstd.so.1", everything)
        libs = self.write_jars(everything)
        errors, report = bichal_ci.verify_jars(self.mod, libs, strict=True)
        self.assertEqual(errors, [])
        self.assertEqual(len(report), 1)

    def test_verify_jars_reports_missing_native(self):
        libs = self.write_jars(["natives/linux-x86_64/libzstd.so.1"])
        errors, _ = bichal_ci.verify_jars(self.mod, libs, strict=True)
        self.assertTrue(any("windows-x86_64/zstd.dll" in e for e in errors))

    def test_verify_jars_looks_inside_the_per_system_jars(self):
        everything = [bichal_ci.jar_entry(lib, spec, p) for lib, spec in self.mod.natives.items()
                      for p in spec["platforms"]]
        base = self.write_jars(everything) / "1.0.0" / "demo-1.0.0+1.21.1"
        with zipfile.ZipFile(f"{base}-linux.jar", "w") as z:  # the directories are there, the libraries are not
            for entry in ("META-INF/LICENSE", "META-INF/LICENSE-AGPL", "META-INF/LICENSE-CC", "META-INF/NOTICE",
                          "natives/", "natives/linux-x86_64/"):
                z.writestr(entry, "")
        with zipfile.ZipFile(f"{base}-java.jar", "a") as z:
            z.writestr("natives/windows-x86_64/zstd.dll", "x")
        errors, _ = bichal_ci.verify_jars(self.mod, base.parent.parent, strict=False)
        self.assertIn("demo-1.0.0+1.21.1-linux.jar lacks natives/linux-x86_64/libzstd.so.1", errors)
        self.assertTrue(any("-java.jar has natives of other systems" in e for e in errors), errors)
        self.assertFalse(any("-windows.jar" in e for e in errors), errors)

    def test_committed_binaries_are_refused(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        library = self.root / "natives" / "linux" / "x86_64" / "libdemo_native.so"
        library.parent.mkdir(parents=True)
        library.write_bytes(b"x")
        self.assertEqual(bichal_ci.tracked_binaries(self.mod), [])  # there, but not committed
        model = self.root / "src" / "main" / "resources" / "assets" / "demo" / "models" / "gear.obj"
        model.parent.mkdir(parents=True)
        model.write_text("v 0 0 0")
        subprocess.run(["git", "-C", str(self.root), "add", "-f", "natives", "src"], check=True)
        self.assertEqual(bichal_ci.tracked_binaries(self.mod), ["natives/linux/x86_64/libdemo_native.so"])
        with self.assertRaisesRegex(BichalError, "libdemo_native.so"):
            bichal_ci.plan(self.mod)
        del self.mod.natives["demo_native"]["cmake_dir"]  # nothing builds it: the repository is where it comes from
        self.assertEqual(bichal_ci.tracked_binaries(self.mod), [])

    def test_glibc_floor(self):
        self.mod.natives["zstd"]["glibc"] = "2.14"
        library = self.root / "natives" / "linux" / "x86_64" / "libzstd.so"
        library.parent.mkdir(parents=True)
        library.write_bytes(b"x")
        listing = "0x0010: Name: GLIBC_2.2.5 Flags: none Version: 3\n0x0020: Name: GLIBC_%s Flags: none Version: 2\n"
        for needed, errors in (("2.14", []),
                               ("2.34", ["linux/x86_64/libzstd.so needs glibc 2.34, and [natives.zstd] promises 2.14"])):
            with mock.patch.object(bichal_ci.subprocess, "run", return_value=mock.Mock(stdout=listing % needed)):
                self.assertEqual(bichal_ci.glibc_errors(self.mod, self.root / "natives"), errors)


class Wiki(ModFixture):

    def page(self, name: str, text: str) -> None:
        folder = self.root / "docs" / "wiki"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")

    def test_links_between_pages_lose_their_extension(self):
        self.page("Home.md", "[a](Settings.md), [b](./Settings.md#the-screen), [c](Settings), [d](#here), "
                             "[e](https://example.com/x.md), ![i](https://example.com/i.png), `[f](Nope.md)`\n"
                             "```\n[g](Nope.md)\n```\n")
        self.page("Settings.md", "[Home!](Home.md)\n")
        self.assertEqual(bichal_wiki.pages(self.root), {
            "Home.md": "[a](Settings), [b](Settings#the-screen), [c](Settings), [d](#here), "
                       "[e](https://example.com/x.md), ![i](https://example.com/i.png), `[f](Nope.md)`\n"
                       "```\n[g](Nope.md)\n```\n",
            "Settings.md": "[Home!](Home)\n"})

    def test_a_link_to_no_page_is_an_error(self):
        self.page("Home.md", "[docs](../README.md)\n")
        with self.assertRaisesRegex(BichalError, "Home.md: ../README.md"):
            bichal_wiki.pages(self.root)
        self.page("Home.md", "![logo](../media/logo.png)\n")  # the wiki has no such file
        with self.assertRaisesRegex(BichalError, "Home.md: ../media/logo.png"):
            bichal_wiki.pages(self.root)

    def test_only_what_changed_is_written_and_nothing_is_removed(self):
        self.page("Home.md", "new\n")
        self.page("Same.md", "same\n")
        with tempfile.TemporaryDirectory() as folder:
            wiki = Path(folder)
            for name, text in (("Home.md", "old\n"), ("Same.md", "same\n"), ("Theirs.md", "by hand\n")):
                (wiki / name).write_text(text, encoding="utf-8")
            self.assertEqual(bichal_wiki.write(self.root, wiki), (["Home.md"], ["Theirs.md"]))
            self.assertEqual((wiki / "Home.md").read_text(encoding="utf-8"), "new\n")
            self.assertTrue((wiki / "Theirs.md").is_file())


class MavenIndex(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def publish(self, repository: str, artifact: str, version: str) -> Path:
        directory = self.root / repository / "net/bichal/mods" / artifact / version
        directory.mkdir(parents=True)
        (directory / f"{artifact}-{version}.pom").write_text("<project/>")
        return self.root / repository

    def test_versions_published_before_stay_in_the_index(self):
        for version in ("0.3.2", "0.3.1.1"):
            published = self.publish("published", "demo-1.21.1", version)
        new = self.publish("new", "demo-1.21.1", "0.10.0")
        self.assertEqual(bichal_maven.index(new, published), ["net/bichal/mods/demo-1.21.1: 0.3.1.1, 0.3.2, 0.10.0"])
        metadata = new / "net/bichal/mods/demo-1.21.1/maven-metadata.xml"
        text = metadata.read_text()
        self.assertEqual(bichal_maven.listed(metadata), ["0.3.1.1", "0.3.2", "0.10.0"])
        self.assertIn("<latest>0.10.0</latest>", text)
        self.assertIn("<groupId>net.bichal.mods</groupId>", text)
        self.assertEqual(metadata.with_name(metadata.name + ".sha256").read_text(),
                         hashlib.sha256(metadata.read_bytes()).hexdigest())
        self.assertEqual(bichal_maven.index(new, published), [], "written twice")

    def test_a_beta_is_the_latest_version_but_not_the_release(self):
        for version in ("0.4.0", "0.5.0-beta.1"):
            new = self.publish("new", "demo", version)
        bichal_maven.index(new)
        text = (new / "net/bichal/mods/demo/maven-metadata.xml").read_text()
        self.assertIn("<latest>0.5.0-beta.1</latest>", text)
        self.assertIn("<release>0.4.0</release>", text)

    def test_the_first_version_needs_no_repository(self):
        new = self.publish("new", "demo", "1.0.0")
        (self.root / "none").mkdir()
        self.assertEqual(bichal_maven.index(new, self.root / "none"), ["net/bichal/mods/demo: 1.0.0"])

    def test_nothing_to_index_is_an_error(self):
        with self.assertRaises(BichalError):
            bichal_maven.index(self.root)

    def test_order(self):
        expected = ["0.3.1.1", "0.3.2", "0.4.0-alpha", "0.4.0-beta.2", "0.4.0-beta.10", "0.4.0", "0.4.0.1", "0.10.0"]
        self.assertEqual(sorted(reversed(expected), key=version_order), expected)


class Releases(ModFixture):
    """Which version `bichal release` tags, and what CI makes of the tag."""

    def changelog(self, version: str, text: str):
        directory = self.root / "docs" / "changelogs"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{version}.md").write_text(text)

    def test_channels(self):
        self.assertEqual([bichal_release.channel(v) for v in ("1.0.0", "1.0.0-beta.2", "1.0.0-rc1", "1.0.0-alpha.1")],
                         ["release", "beta", "beta", "alpha"])

    def test_the_next_of_each_channel(self):
        tags = {"v0.9.0", "v0.9.0-beta.7", "v1.0.0-beta.2", "v1.0.0-beta.10", "v1.0.0-beta.x"}
        self.assertEqual([bichal_release.next_version(self.mod, channel, tags) for channel in bichal_release.CHANNELS],
                         ["1.0.0", "1.0.0-beta.11", "1.0.0-alpha.1"])

    def test_the_last_release(self):
        self.assertEqual(bichal_release.last_release({"v0.9.0", "v0.10.0", "v0.9.0.1", "v0.11.0-beta.1", "other"}), "v0.10.0")
        self.assertIsNone(bichal_release.last_release({"v0.1.0-alpha.1"}))

    def test_whether_the_description_is_another_since(self):
        def git(*args: str):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                            "-c", "tag.gpgsign=false", "-C", str(self.root), *args], check=True, capture_output=True)
        git("init", "-q")
        (self.root / "README.md").write_text("one")
        git("add", "README.md")
        git("commit", "-qm", "one")
        git("tag", "v0.9.0")
        self.assertFalse(bichal.description_changed(self.root, "v0.9.0"))
        self.assertTrue(bichal.description_changed(self.root, "v0.8.0"), "a tag that is not here")
        self.assertTrue(bichal.description_changed(self.root, None))
        (self.root / "README.md").write_text("two")
        git("commit", "-qam", "two")
        self.assertTrue(bichal.description_changed(self.root, "v0.9.0"))

    def test_a_tag_that_could_not_be_pushed_is_taken_back(self):
        def git(*args: str) -> str:
            return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout
        git("init", "-q")
        for key, value in {"user.name": "t", "user.email": "t@example.com", "commit.gpgsign": "false", "tag.gpgsign": "false",
                           "remote.origin.url": str(self.root / "nowhere")}.items():
            git("config", key, value)
        git("add", "-A")
        git("commit", "-qm", "one")
        args = argparse.Namespace(mods=[str(self.root)], channel="beta", push=True)
        with mock.patch.object(bichal_release, "problems", return_value=[]), \
                mock.patch.object(bichal.bichal_sync, "plan", return_value=mock.Mock(changes=[])), \
                self.assertRaisesRegex(BichalError, "git push origin v1.0.0-beta.1"):
            bichal.cmd_release(args)
        self.assertEqual(git("tag"), "")

    def test_nothing_more_of_a_version_that_is_out(self):
        for channel in bichal_release.CHANNELS:
            with self.assertRaisesRegex(BichalError, "1.0.0 is out already"):
                bichal_release.next_version(self.mod, channel, {"v1.0.0"})

    def test_a_beta_has_no_betas(self):
        self.mod.config["mod"]["version"] = "1.0.0-beta.1"
        with self.assertRaisesRegex(BichalError, "no finished version"):
            bichal_release.next_version(self.mod, "beta", set())

    def test_the_tag_gives_the_checkout_its_version(self):
        toml = self.root / "mod.stonecutter.properties.toml"
        before = toml.read_text()
        self.assertEqual(bichal_release.apply_tag(self.mod, "v1.0.0"), "1.0.0")
        self.assertEqual(toml.read_text(), before)
        self.assertEqual(bichal_release.apply_tag(self.mod, "v1.0.0-beta.3"), "1.0.0-beta.3")
        self.assertEqual(toml.read_text(), before.replace('version = "1.0.0"', 'version = "1.0.0-beta.3"'))
        self.assertEqual(load_mod(self.root).version, "1.0.0-beta.3")

    def test_a_tag_of_another_version_is_refused(self):
        for tag in ("v1.0.1", "v1.0.1-beta.1", "v1.0.0-beta", "v1.0.0-rc.1"):
            with self.assertRaisesRegex(BichalError, tag):
                bichal_release.apply_tag(self.mod, tag)

    def test_changelogs(self):
        self.assertEqual(bichal_release.changelog_text(self.root, "1.0.0-beta.1"), "")
        self.changelog("1.0.0", "* Everything\n")
        self.assertEqual(bichal_release.changelog_text(self.root, "1.0.0"), "* Everything\n")
        self.assertEqual(bichal_release.changelog_text(self.root, "1.0.0-beta.2"), "* Everything\n")
        self.changelog("1.0.0-beta.2", "* One thing\n")
        self.assertEqual(bichal_release.changelog_text(self.root, "1.0.0-beta.2"), "* One thing\n")

    def test_what_players_are_told_about_a_trial(self):
        self.assertEqual(bichal_release.trial_warning(self.mod, "1.0.0"), "")
        beta = bichal_release.trial_warning(self.mod, "1.0.0-beta.2", "https://example.com/issues")
        alpha = bichal_release.trial_warning(self.mod, "1.0.0-alpha.1")
        self.assertRegex(beta, r"^\*\*Beta 2 of 1\.0\.0\.\*\* .+\(https://example\.com/issues\)\.$")
        self.assertRegex(alpha, r"^\*\*Alpha 1 of 1\.0\.0\.\*\* .*Back up your worlds")
        self.mod.config["trial_warnings"] = {"beta": "x"}
        with self.assertRaisesRegex(BichalError, "alpha is missing"):
            bichal_release.trial_warning(self.mod, "1.0.0-alpha.1")

    def test_a_beta_takes_the_last_beta_of_what_it_needs(self):
        self.changelog("1.0.0", "x")
        self.assertEqual(bichal_release.problems(self.mod, "1.0.0"), [], "without a Maven repository there is no telling")
        maven = Path(self.tmp.name) / "maven"
        toml = self.root / "mod.stonecutter.properties.toml"
        toml.write_text(toml.read_text().replace(
            "ci_build_from_source = true", f'maven = "{maven.as_uri()}"\nversion_range = "[0.2.0,)"\nci_build_from_source = true  # not yet'))
        mod = load_mod(self.root)
        index = maven / "net/bichal/mods/celeris-1.21.1/maven-metadata.xml"
        index.parent.mkdir(parents=True)

        def published(*versions: str):
            index.write_text(bichal_maven.render("net/bichal/mods/celeris-1.21.1", list(versions), ""))
        published("0.1.0", "0.3.0-beta.1")
        self.assertRegex("".join(bichal_release.problems(mod, "1.0.0-beta.1")), "celeris 0.2.0.*release celeris --beta")
        published("0.1.0", "0.2.0-alpha.4", "0.2.0-beta.2", "0.2.0-beta.10", "0.3.0-beta.1")
        self.assertRegex("".join(bichal_release.problems(mod, "1.0.0")), "celeris 0.2.0.*not released")
        self.assertEqual(bichal_release.problems(mod, "1.0.0-beta.1"), [])
        bichal_release.apply_tag(mod, "v1.0.0-beta.1")
        celeris = load_mod(self.root).depends_on["celeris"]
        self.assertEqual((celeris["version"], celeris["version_range"], celeris["ci_build_from_source"]),
                         ("0.2.0-beta.10", "[0.2.0-beta.10,)", False))
        self.assertIn("ci_build_from_source = false  # not yet", toml.read_text())

    def test_from_the_command_line(self):
        remote = Path(self.tmp.name) / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)

        def git(*args):
            return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                                   "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout
        self.changelog("1.0.0", "x")
        with contextlib.redirect_stdout(io.StringIO()):
            bichal.main(["sync", str(self.root)])
        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", str(remote))
        git("add", "-A")
        git("commit", "-q", "-m", "x")
        git("tag", "v1.0.0-beta.1")
        git("push", "-q", "origin", "main", "v1.0.0-beta.1")
        git("tag", "-d", "v1.0.0-beta.1")  # only the remote has it
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(bichal.main(["release", str(self.root), "--beta"]), 0)
        self.assertIn("ready to tag v1.0.0-beta.2", out.getvalue())
        self.assertEqual(git("tag", "--list"), "", "only --push tags")


class Selection(unittest.TestCase):
    def test_keys_are_case_and_space_insensitive(self):
        self.assertEqual([m.key for m in bichal.select_mods(" Velox , CELERIS")], ["celeris", "velox"])
        self.assertEqual(len(bichal.select_mods("all")), len(bichal.select_mods("")))

    def test_unknown_key_is_an_error_with_exit_code_2(self):
        with self.assertRaises(BichalError):
            bichal.select_mods("nope")
        self.assertEqual(bichal.main(["mods", "--select", "nope"]), 2)

    def test_private_flag(self):
        self.assertTrue(next(m for m in bichal.select_mods("halo")).private)
        self.assertFalse(next(m for m in bichal.select_mods("velox")).private)

    def test_an_ignored_mod_is_only_there_by_name(self):
        ignored = [m.key for m in bichal.registry() if m.ignored]
        self.assertIn("dice_and_delish", ignored)
        self.assertFalse(set(ignored) & {m.key for m in bichal.select_mods("all")})
        self.assertEqual([m.key for m in bichal.select_mods(ignored[0])], [ignored[0]])

    def test_exclude_removes_keys_from_all_or_from_a_selection(self):
        everything = [m.key for m in bichal.select_mods("all")]
        without = [m.key for m in bichal.select_mods("all", "Celeris, tessera")]
        self.assertEqual(without, [k for k in everything if k not in ("celeris", "tessera")])
        self.assertEqual([m.key for m in bichal.select_mods("celeris,velox", "velox")], ["celeris"])

    def test_exclude_wins_over_select_and_can_leave_nothing(self):
        self.assertEqual(bichal.select_mods("celeris", "celeris"), [])

    def test_unknown_exclude_key_is_an_error_not_a_silent_no_op(self):
        with self.assertRaises(BichalError):
            bichal.select_mods("all", "celeriss")
        self.assertEqual(bichal.main(["mods", "--exclude", "nope"]), 2)

    def test_exclude_all_is_refused(self):
        with self.assertRaises(BichalError):
            bichal.select_mods("all", "all")

    def test_mods_listing_honours_exclude(self):
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(bichal.main(["mods", "--json", "--select", "celeris,tessera", "--exclude", "tessera"]), 0)
        self.assertEqual([m["key"] for m in json.loads(out.getvalue())], ["celeris"])


PROFILE_TOML = textwrap.dedent('''
    [mod]
    id = "prof"
    version = "1.0.0"

    [stonecutter]
    profile = "bichal"
    exclude_versions = ["1.21.11", "26.1"]
    vcs_version = "1.21.1"

    ["1.21.10"]
    minecraft_version_range = "[1.21.10,1.21.11)"
''')


class Versions(unittest.TestCase):
    """The shared version matrix and per-checkout subsets (bichal versions, ci plan --versions)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.root = tmp / "Prof"
        self.root.mkdir()
        (self.root / "mod.stonecutter.properties.toml").write_text(PROFILE_TOML)
        (self.root / "stonecutter.gradle.kts").write_text('stonecutter active "1.21.1"\n')
        self.mod = load_mod(self.root)
        self.home = tmp / "gradle-home"
        self.old_home = os.environ.get("GRADLE_USER_HOME")
        os.environ["GRADLE_USER_HOME"] = str(self.home)

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("GRADLE_USER_HOME", None)
        else:
            os.environ["GRADLE_USER_HOME"] = self.old_home
        self.tmp.cleanup()

    def neoforge_dir(self, version: str) -> Path:
        path = self.home / "caches/modules-2/files-2.1/net.neoforged/neoforge" / version
        path.mkdir(parents=True)
        (path / "x.jar").write_bytes(b"0" * 2048)
        return path

    def test_profile_and_excludes(self):
        profile = self.mod.config["stonecutter"]["profiles"]["bichal"]["versions"]
        self.assertEqual(self.mod.available_versions, [v for v in profile if not v.startswith("1.20")])
        self.assertEqual(self.mod.stonecutter_versions, [v for v in self.mod.available_versions if v not in ("1.21.11", "26.1")])
        # the mod's block adds its claim, the common block keeps the builds
        block = self.mod.config["1.21.10"]
        self.assertEqual(block["minecraft_version_range"], "[1.21.10,1.21.11)")
        self.assertIn(("1.21.10", block["neo_version"]), [(row["version"], row["neoforge"]) for row in bichal_versions.matrix()])

    def test_neoforge_releases(self):
        self.assertEqual([bichal_versions.minecraft_of(v) for v in
                          ("21.0.167", "21.1.248", "21.10.64", "26.1.0.19-beta", "26.1.1.3", "26.2.0.1-beta")],
                         ["1.21", "1.21.1", "1.21.10", "26.1", "26.1.1", "26.2"])
        xml = "".join(f"<version>{v}</version>" for v in
                      ("21.1.9", "21.1.10", "21.10.1-beta", "21.10.64", "26.1.0.2-beta", "26.1.0.19-beta", "21.2.1-beta"))
        rows = {r.minecraft: (r.latest, r.stable, r.count) for r in bichal_versions.neoforge_releases(xml)}
        self.assertEqual(rows, {"1.21.1": ("21.1.10", "21.1.10", 2), "1.21.2": ("21.2.1-beta", None, 1),
                                "1.21.10": ("21.10.64", "21.10.64", 2), "26.1": ("26.1.0.19-beta", None, 2)})
        self.assertEqual([r.minecraft for r in bichal_versions.neoforge_releases(xml)],
                         ["1.21.1", "1.21.2", "1.21.10", "26.1"])
        table = bichal_versions.neoforge_table("1.21.2", xml)
        self.assertEqual([line.split()[0] for line in table], ["minecraft", "1.21.2", "1.21.10", "26.1"])

    def test_newest_loaders(self):
        versions = {
            bichal_versions.NEOFORGE_METADATA: ("20.4.9", "20.4.10", "21.0.167", "21.1.9-beta"),
            bichal_versions.FORGE_METADATA: ("1.20.1-47.4.9", "1.20.1-47.4.32", "1.20-46.0.14", "1.20.2-48.1.0"),
            bichal_versions.NEOFORGE_OF_FORGE_METADATA: ("1.20.1-47.1.99", "1.20.1-47.1.106"),
            bichal_versions.FABRIC_API_METADATA: ("0.92.9+1.20.1", "0.92.13+1.20.1")}
        with mock.patch.object(bichal_versions, "fetch", lambda url: "".join(f"<version>{v}</version>" for v in versions[url])):
            self.assertEqual(bichal_versions.newest_loaders(), {
                "neoforge": {"1.20.4": ["20.4.10"], "1.21": ["21.0.167"], "1.21.1": ["21.1.9-beta"], "1.20": ["1.20-46.0.14"],
                             "1.20.1": ["1.20.1-47.4.32", "neoforge-1.20.1-47.1.106"]},  # and not Forge's 1.20.2
                "fabric": {"1.20.1": ["0.92.13+1.20.1"]}})

    def test_compat_plan_and_ranges(self):
        loaders = {"neoforge": {"1.21": ["21.0.167"], "1.21.1": ["21.1.248", "another"]}, "fabric": {"1.21": ["0.1+1.21"]}}
        self.mod.config["1.21.1"]["game_versions"] = ["1.21", "1.21.1"]
        self.assertEqual(bichal_compat.plan(self.mod, loaders, ["1.21.1"]), [])  # no [compat] table
        self.mod.config["compat"] = {"report": "r.txt"}
        self.assertEqual(bichal_compat.plan(self.mod, loaders, ["1.21.1"]), [{"build": "1.21.1", "version": "1.21.1", "targets": [
            {"minecraft": "1.21", "loader": "21.0.167", "fabric_api": "", "java": 21},
            {"minecraft": "1.21.1", "loader": "21.1.248", "fabric_api": "", "java": 21},
            {"minecraft": "1.21.1", "loader": "another", "fabric_api": "", "java": 21}]}])
        self.mod.config["1.21.1"]["game_versions"] = ["1.21.2"]
        with self.assertRaises(BichalError):
            bichal_compat.plan(self.mod, loaders, ["1.21.1"])
        self.mod.config["1.21.1"]["game_versions"] = ["1.21"]
        self.mod.config["fabric"]["loader_version"] = "0.19.5"
        self.mod.config["stonecutter"].update(loaders=["neoforge", "fabric"], fabric_only=["1.21.1"])
        self.assertEqual(bichal_compat.plan(self.mod, loaders, ["1.21.1"]), [
            {"build": "1.21.1-fabric", "version": "1.21.1", "targets": [
                {"minecraft": "1.21", "loader": "fabric-0.19.5", "fabric_api": "0.1+1.21", "java": 21}]}])
        self.mod.config["1.21.1"]["fabric_loader_version"] = "0.20.1"
        self.assertEqual(bichal_compat.plan(self.mod, loaders, ["1.21.1"])[0]["targets"][0]["loader"], "fabric-0.20.1")
        toml = ('[[dependencies.velox]]\nmodId = "neoforge"\nversionRange = "[21.1,21.2)"\n'
                '[[dependencies.velox]]\nmodId = "celeris"\nversionRange = "[0.2.0,)"\n'
                '[[dependencies.velox]]\nmodId = "minecraft"\nversionRange = "[1.21.1,1.21.2)"\n')
        widened = bichal_compat.widen_ranges(toml)
        self.assertEqual(widened.count('versionRange = "[0,)"'), 2)
        self.assertIn('versionRange = "[0.2.0,)"', widened)
        jar, copy = self.root / "a.jar", self.root / "b.jar"
        with zipfile.ZipFile(jar, "w") as z:
            z.writestr("fabric.mod.json", '{"depends": {"minecraft": ">=1.21 <1.21.5", "celeris": ">=0.2"}}')
            z.writestr("META-INF/mods.toml", toml)
        bichal_compat.copy_widened(jar, copy)
        with zipfile.ZipFile(copy) as z:
            self.assertEqual(json.loads(z.read("fabric.mod.json"))["depends"], {"minecraft": "*", "celeris": ">=0.2"})
            self.assertEqual(z.read("META-INF/mods.toml").decode(), widened)

    def test_a_client_check_needs_a_report(self):
        self.mod.config["compat"] = {"side": "client"}
        with self.assertRaises(BichalError):
            bichal_compat.run_client(self.mod, {"build": "1.21.1", "version": "1.21.1"},
                                     {"minecraft": "1.21", "loader": "21.0.167", "fabric_api": "", "java": 21}, Path(self.tmp.name))

    def test_compat_reads_the_dependency_at_its_release(self):
        toml = b'["1.21.10"]\ngame_versions = ["1.21.7", "1.21.10"]\n'
        dep = {"repo": "bichal/Celeris", "version": "0.4.0"}
        asked = []

        def urlopen(request, timeout):
            asked.append(request.full_url.rpartition("/")[2])
            if "?ref=" in request.full_url and self.unreleased:
                raise bichal_compat.urllib.error.HTTPError(request.full_url, 404, "", None, None)
            return io.BytesIO(toml)

        with mock.patch.object(bichal_compat.urllib.request, "urlopen", urlopen):
            self.unreleased = False
            self.assertEqual(bichal_compat.dependency_build(dep, "1.21.1", "1.21.7"), "1.21.10")
            self.assertEqual(bichal_compat.dependency_build(dep, "1.21.1", "1.21.4"), "1.21.1")
            self.unreleased = True
            self.assertEqual(bichal_compat.dependency_build(dep, "1.21.1", "1.21.7"), "1.21.10")
        self.assertEqual(asked, ["mod.stonecutter.properties.toml?ref=v0.4.0"] * 3 + ["mod.stonecutter.properties.toml"])

    def test_targets(self):
        row = bichal_versions.targets(["1.21.1"])[0]
        self.assertEqual((row["version"], row["java"]), ("1.21.1", 21))
        self.assertTrue(row["neoforge"] and row["fabric_loader"] and row["fabric_api"])
        with self.assertRaises(BichalError):
            bichal_versions.targets(["1.19.4"])

    def test_extra_version_can_be_run_and_is_not_stale(self):
        row, = bichal_versions.targets(["26.4"])
        self.assertEqual((row["java"], row["fabric_loader"]), (25, "0.20.1"))
        self.neoforge_dir(row["neoforge"])
        self.assertNotIn(row["neoforge"], bichal_versions.stale_neoforge())

    def test_matrix_java(self):
        java = {row["version"]: row["java"] for row in bichal_versions.matrix()}
        self.assertEqual((java["1.20.4"], java["1.20.6"], java["1.21.1"], java["26.1"]), (17, 21, 21, 25))

    def test_table_states(self):
        def states() -> dict[str, str]:
            return {r.version: r.mods["prof"] for r in bichal_versions.table([self.mod]) if not r.version.startswith("1.20")}
        self.assertEqual({r.mods["prof"] for r in bichal_versions.table([self.mod]) if r.version.startswith("1.20")}, {"-"})
        rows = states()
        self.assertEqual(rows, {"1.21.1": "builds", "1.21.10": "builds", "1.21.11": "excluded", "26.1": "excluded", "26.4": "-"})
        bichal_versions.use(self.mod, ["1.21.10", "26.1"], switch=False)
        self.assertEqual(bichal_versions.local_subset(self.mod), ["1.21.10", "26.1"])
        rows = states()
        # the active version is always configured, so it counts as local
        self.assertEqual(rows, {"1.21.1": "local", "1.21.10": "local", "1.21.11": "skipped", "26.1": "local", "26.4": "-"})
        bichal_versions.use_all(self.mod, reset=False)
        self.assertIsNone(bichal_versions.local_subset(self.mod))

    def test_local_subset_file_format(self):
        (self.root / ".bichal").mkdir()
        (self.root / ".bichal/versions").write_text("# work on these\n1.21.10, 26.1\n\n1.21.11 # also\n")
        self.assertEqual(bichal_versions.local_subset(self.mod), ["1.21.10", "26.1", "1.21.11"])
        (self.root / ".bichal/versions").write_text("# nothing\n")
        self.assertIsNone(bichal_versions.local_subset(self.mod))

    def test_use_rejects_unknown_versions(self):
        with self.assertRaises(BichalError):
            bichal_versions.use(self.mod, ["1.20.1"], switch=False)
        self.assertFalse((self.root / ".bichal/versions").exists())

    def test_cache_detection_and_clean(self):
        used = next(row["neoforge"] for row in bichal_versions.matrix() if row["version"] == "1.21.1")
        self.neoforge_dir(used)
        stale = self.neoforge_dir("21.1.1")
        forge = bichal_versions.matrix()[0]["neoforge"]
        (self.home / "caches/modules-2/files-2.1/net.minecraftforge/forge" / forge).mkdir(parents=True)
        self.assertEqual(list(bichal_versions.neoforge_cache()), [forge, "21.1.1", used])
        self.assertEqual(bichal_versions.stale_neoforge(), ["21.1.1"])
        report = bichal_versions.clean(["21.1.1"], dry_run=True)
        self.assertIn("would remove NeoForge 21.1.1 (2.0 KB)", report)
        self.assertTrue(stale.is_dir())
        bichal_versions.clean(["21.1.1"], dry_run=False)
        self.assertFalse(stale.exists())
        self.assertEqual(list(bichal_versions.neoforge_cache()), [forge, used])

    def test_ci_plan_default(self):
        plan = bichal_ci.plan(self.mod)
        self.assertEqual(plan["versions"], "1.21.1,1.21.10")
        self.assertEqual(plan["gradle-versions"], "")
        self.assertEqual(plan["java"], "21\n25")  # 25 always: Gradle runs on it (Loom)
        self.assertEqual(plan["display"], "false")
        self.mod.config.setdefault("ci", {})["display"] = True
        self.assertEqual(bichal_ci.plan(self.mod)["display"], "true")

    def test_ci_plan_requested_versions(self):
        plan = bichal_ci.plan(self.mod, " 26.1 ")
        # the committed active version is always configured by Stonecutter
        self.assertEqual(plan["versions"], "1.21.1,26.1")
        self.assertEqual(plan["gradle-versions"], "-Pstonecutter.versions=26.1")
        self.assertEqual(plan["java"], "21\n25")
        with self.assertRaises(BichalError):
            bichal_ci.plan(self.mod, "1.20.1")

    def test_ci_cache_key(self):
        a = bichal_ci.cache_key(self.mod, ["1.21.1", "26.1"])
        self.assertEqual(a, bichal_ci.cache_key(self.mod, ["26.1", "1.21.1"]))
        self.assertNotEqual(a, bichal_ci.cache_key(self.mod, ["1.21.1"]))
        loom = catalog_version("loom")
        with mock.patch.object(bichal_ci, "read_toml", return_value={"versions": {"loom": loom + ".1"}}):
            self.assertNotEqual(a, bichal_ci.cache_key(self.mod, ["1.21.1", "26.1"]))
        (self.root / "gradle/wrapper").mkdir(parents=True)
        (self.root / "gradle/wrapper/gradle-wrapper.properties").write_text("distributionUrl=x\n")
        self.assertNotEqual(a, bichal_ci.cache_key(self.mod, ["1.21.1", "26.1"]))

    def test_cli_list(self):
        self.assertEqual(bichal.main(["versions", "list", "--mod", str(self.root)]), 0)
        self.assertEqual(bichal.main(["versions", "use", "--mod", str(self.root)]), 2)


class New(unittest.TestCase):
    def test_scaffold(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "Shiny"
            self.assertEqual(bichal.main(["new", str(dest), "--id", "shiny"]), 0)
            self.assertTrue((dest / "src/main/java/net/bichal/mods/shiny/Shiny.java").is_file())
            self.assertIn('id = "shiny"', (dest / "mod.stonecutter.properties.toml").read_text())
            self.assertTrue((dest / "LICENSE-AGPL").is_file())
            self.assertIn("Made by **Bichal**", (dest / "README.md").read_text())
            self.assertEqual(bichal_sync.plan(load_mod(dest)).changes, [])


@unittest.skipUnless(shutil.which("cc") and shutil.which("nm") and platform.system() == "Linux", "needs a C compiler")
class JniSymbols(unittest.TestCase):
    """verify-jni-symbols.sh, on a library built here."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "java").mkdir()
        (self.root / "natives").mkdir()
        (self.root / "java" / "Some_Class.java").write_text(
            "package a_b.c;\nclass Some_Class {\n    static native int do_work(long address);\n}\n")

    def verify(self, *symbols, path=None):
        code = "".join(f"int {symbol}(void) {{ return 0; }}\n" for symbol in symbols)
        subprocess.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", str(self.root / "natives" / "libdemo.so")],
                       input=code, text=True, check=True)
        return subprocess.run(["sh", str(BUILD_LOGIC / "tools" / "verify-jni-symbols.sh"), str(self.root / "natives"),
                               str(self.root / "java")], capture_output=True, text=True,
                              env={**os.environ, **({"PATH": path} if path else {})})

    def test_underscores_are_escaped(self):
        result = self.verify("Java_a_1b_c_Some_1Class_do_1work")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_symbol_under_another_name(self):
        result = self.verify("Java_a_1b_c_Some_1Class_doWork")
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing (declared in Java, not exported):\n    Java_a_1b_c_Some_1Class_do_1work", result.stderr)
        self.assertIn("stale (exported, not declared in any Java source):\n    Java_a_1b_c_Some_1Class_doWork", result.stderr)

    @unittest.skipIf(shutil.which("llvm-nm"), "finds the one without a version first")
    def test_tools_with_a_version_in_their_name(self):
        tools = self.root / "tools"
        tools.mkdir()
        llvm_nm = tools / "llvm-nm-18"
        llvm_nm.write_text("#!/bin/sh\necho 0000 T _Java_a_1b_c_Some_1Class_do_1work\n")
        llvm_nm.chmod(0o755)
        (self.root / "natives" / "libdemo.dylib").write_bytes(b"")
        result = self.verify("Java_a_1b_c_Some_1Class_do_1work", path=f"{tools}{os.pathsep}{os.environ['PATH']}")
        self.assertEqual(result.returncode, 0, result.stderr)


class Manifest(unittest.TestCase):
    def test_every_source_exists(self):
        for entry in bichal_sync.manifest()["file"]:
            source = BUILD_LOGIC / entry.get("from", f"shared/mod/{entry['path']}")
            self.assertTrue(source.is_file(), source)



FINE = "github_pat_" + "a" * 82
CLASSIC = "ghp_" + "a" * 36


class TokenCheck(unittest.TestCase):
    """bichal_token with GitHub's answers simulated."""

    def setUp(self):
        import bichal_token
        self.pt = bichal_token
        self.saved = (bichal_token.api, bichal_token.git_service)
        self.delay, bichal_token.RETRY_DELAY = bichal_token.RETRY_DELAY, 0

    def tearDown(self):
        self.pt.api, self.pt.git_service = self.saved
        self.pt.RETRY_DELAY = self.delay

    def fake(self, user_status=200, repo_status=200, upload=200, receive=200, headers=None, private=False,
             protected=False, rules=()):
        R = self.pt.Response

        def api(token, path):
            if path == "/user":
                return R(user_status, headers or {}, "", {"login": "bichal"})
            if "/rules/branches/" in path:
                return R(200, {}, "", {"rules": [{"type": t} for t in rules]})
            if path.endswith("/branches/main"):
                return R(200, {}, "", {"protected": protected})
            return R(repo_status, {}, "Not Found" if repo_status == 404 else "", {"private": private})
        self.pt.api = api
        self.pt.git_service = lambda token, repo, svc: R(upload if svc == "git-upload-pack" else receive, {},
                                                         "Write access to repository not granted." if receive == 403 else "")

    def run_check(self, token=FINE, repos=("bichal/A",)):
        r = self.pt.check(token, list(repos))
        return "\n".join(r.lines), r.ok, r.warnings

    def test_good_fine_grained_is_ready_and_has_no_workflows_warning(self):
        self.fake(headers={"github-authentication-token-expiration": "2027-01-01 00:00:00 UTC"})
        text, ok, warnings = self.run_check()
        self.assertTrue(ok)
        self.assertIn("Acts as: bichal", text)
        self.assertIn("2027-01-01", text)
        self.assertIn("the token can read and push every selected mod", text)
        self.assertFalse(any("Workflows" in w for w in warnings))

    def test_invalid(self):
        self.fake(user_status=401)
        text, ok, _ = self.run_check()
        self.assertFalse(ok)
        self.assertIn("401 Bad credentials", text)
        self.assertIn("fine-grained, 93 characters", text)
        self.assertNotIn(FINE, text)

    def test_badly_pasted(self):
        self.fake(user_status=401)
        text = self.run_check(FINE[:50])[0]
        self.assertIn("copied incompletely", text)
        text = self.run_check("my sync token")[0]
        self.assertIn("characters a token never has", text)
        self.assertIn("probably not a token", text)
        text = self.run_check("abcde")[0]
        self.assertIn("unknown, 5 characters", text)
        self.assertIn("probably not a token", text)

    def test_unicode_space_around_the_token_is_not_trimmed(self):
        self.fake()
        text, ok, _ = self.run_check("\u00a0" + FINE)
        self.assertFalse(ok)
        self.assertIn("characters a token never has", text)

    def test_whitespace_around_an_accepted_token_is_fine(self):
        self.fake()
        text, ok, _ = self.run_check(FINE + "\n")
        self.assertTrue(ok)

    def test_private_repo_read_only(self):
        self.fake(receive=403, private=True)
        text, ok, _ = self.run_check()
        self.assertFalse(ok)
        self.assertIn("set Contents to Read and write", text)
        self.assertIn("Write access to repository not granted", text)

    def test_public_repo_push_refused_lists_every_cause(self):
        self.fake(receive=403, private=False)
        text, ok, _ = self.run_check()
        self.assertFalse(ok)
        self.assertIn("Resource owner = bichal", text)
        self.assertIn("pending approval", text)

    def test_user_owned_token_diagnosis(self):
        R = self.pt.Response
        self.fake(receive=403)
        public_api = self.pt.api
        self.pt.api = lambda token, path: (R(404, {}, "Not Found") if path == "/repos/bichal/velox"
                                           else public_api(token, path))
        self.pt.git_service = lambda token, repo, svc: R(
            404 if repo.endswith("velox") else (200 if svc == "git-upload-pack" else 403), {})
        text, ok, _ = self.run_check(repos=("bichal/Celeris", "bichal/velox"))
        self.assertFalse(ok)
        self.assertIn("Most likely cause", text)
        self.assertIn("not visible to the token", text)

    def test_classic_scopes_and_wording(self):
        self.fake(headers={"x-oauth-scopes": "repo"})
        text, ok, _ = self.run_check(CLASSIC)
        self.assertFalse(ok)
        self.assertIn("missing scopes: workflow", text)
        self.fake(headers={"x-oauth-scopes": "repo, workflow"})
        text, ok, _ = self.run_check(CLASSIC)
        self.assertTrue(ok)
        self.assertIn("can do everything", text)
        self.fake(headers={"x-oauth-scopes": "repo, workflow"}, receive=403)
        self.assertIn("no write role", self.run_check(CLASSIC)[0])

    def test_main_protection_is_a_warning(self):
        self.fake(protected=True, rules=("pull_request",))
        text, ok, warnings = self.run_check()
        self.assertTrue(ok)
        self.assertIn("main is protected", text)
        self.assertTrue(any("pull_request" in w for w in warnings))

    def test_unsendable_token_makes_no_request_and_never_leaks(self):
        calls = []
        self.pt.api = lambda *a: calls.append(a)
        self.pt.git_service = lambda *a: calls.append(a)
        for raw in (FINE[:40] + "\n" + FINE[40:], "\u201c" + FINE + "\u201d", FINE[:40] + "\r\n" + FINE[40:],
                    FINE[:40] + "\n " + FINE[40:], FINE[:40] + "\u200b" + FINE[40:]):
            text, ok, _ = self.run_check(raw)
            self.assertFalse(ok)
            self.assertIn("characters a token never has", text)
            self.assertNotIn(FINE[:40], text)
            self.assertNotIn(FINE[40:], text)
        self.assertEqual(calls, [])

    def test_network_failures_are_not_permission_problems(self):
        R = self.pt.Response
        self.fake()
        self.pt.git_service = lambda token, repo, svc: R(0 if svc == "git-receive-pack" else 200, {},
                                                         "network error: TimeoutError")
        text, ok, _ = self.run_check()
        self.assertFalse(ok)
        self.assertIn("could not check (network error: TimeoutError)", text)
        self.assertNotIn("Resource owner", text)
        self.pt.api = lambda token, path: R(503, {}, "Service Unavailable")
        self.assertIn("GitHub or the network failed", self.run_check()[0])

    def test_request_survives_exceptions(self):
        import http.client
        import urllib.request
        saved = urllib.request.urlopen
        try:
            for error in (TimeoutError(), http.client.RemoteDisconnected("x"), ConnectionResetError()):
                def boom(*a, error=error, **k):
                    raise error
                urllib.request.urlopen = boom
                r = self.saved[0](FINE, "/user")
                self.assertEqual(r.status, 0)
                self.assertIn("network error", r.message)
        finally:
            urllib.request.urlopen = saved

    def test_unsendable_header_is_caught_without_leaking(self):
        # Real urlopen: the header error fires before connecting; if it ever
        # stopped firing, the request would go to 127.0.0.1, not GitHub.
        for bad in (FINE[:40] + "\n" + FINE[40:], "\u201c" + FINE):
            r = self.pt._request("http://127.0.0.1:9/", {"Authorization": f"Bearer {bad}"}, attempts=1)
            self.assertEqual(r.status, 0)
            self.assertIn("could not be built", r.message)
            self.assertNotIn(FINE[:40], r.message)

    def test_message_cannot_break_the_table(self):
        R = self.pt.Response
        result = self.pt.classify("bichal/A", "fine-grained", R(200, {}), R(200, {}), R(418, {}, "a|b\nc"))
        self.assertNotIn("|", result.problems[0])
        self.assertNotIn("\n", result.problems[0])

    def test_read_only_needs_no_push(self):
        self.fake(receive=403, private=True)
        r = self.pt.check(FINE, ["bichal/A"], need_write=False)
        self.assertTrue(r.ok)
        self.assertIn("can read every selected mod", "\n".join(r.lines))

    def test_error_body_read_failure_is_a_network_error(self):
        import io
        import urllib.error
        import urllib.request

        class Body(io.BytesIO):
            def read(self, *a):
                raise TimeoutError()
        saved = urllib.request.urlopen
        try:
            def fail(*a, **k):
                raise urllib.error.HTTPError("https://api.github.com/user", 502, "Bad Gateway", {}, Body())
            urllib.request.urlopen = fail
            r = self.saved[0](FINE, "/user")
            self.assertEqual(r.status, 0)
            self.assertTrue(r.unreachable)
        finally:
            urllib.request.urlopen = saved

    def test_gate_only_stops_an_unusable_token(self):
        import bichal
        R = self.pt.Response
        self.fake()
        good_api = self.pt.api
        self.pt.api = lambda token, path: R(404, {}, "Not Found") if path == "/repos/bichal/velox" else good_api(token, path)
        self.pt.git_service = lambda token, repo, svc: R(404 if repo.endswith("velox") else 200, {})
        os.environ["BICHAL_SYNC_TOKEN"] = FINE
        try:
            self.assertEqual(bichal.main(["token-check"]), 1)
            self.assertEqual(bichal.main(["token-check", "--gate"]), 0)
            self.fake(user_status=401)
            self.assertEqual(bichal.main(["token-check", "--gate"]), 1)
        finally:
            del os.environ["BICHAL_SYNC_TOKEN"]

    def test_select(self):
        import bichal
        self.fake()
        os.environ["BICHAL_SYNC_TOKEN"] = FINE
        try:
            with tempfile.TemporaryDirectory() as tmp:
                summary = Path(tmp) / "summary.md"
                self.assertEqual(bichal.main(["token-check", "--select", "celeris", "--summary", str(summary)]), 0)
                text = summary.read_text()
                self.assertIn("bichal/Celeris", text)
                self.assertNotIn("bichal/velox", text)
        finally:
            del os.environ["BICHAL_SYNC_TOKEN"]


if __name__ == "__main__":
    unittest.main()
