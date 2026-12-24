#!/usr/bin/env python3
"""bichal: one tool for every mod built on bichal-build-logic.

  bichal mods [--select K] [--exclude K]
                                   list the mods in mods.toml, their checkout and sync state
                                   (K: comma-separated keys; --exclude wins over --select)
  bichal sync [MOD...|--all [--exclude K]]
                                   write the shared files (wrapper, settings, CI callers,
                                   licenses, NOTICE, README blocks, .gitignore block)
  bichal check [MOD...|--all]      same, but only report what differs (exit 1 if anything)
  bichal vendor [MOD...] [--only NAME]
                                   fetch the third-party sources a mod's [vendor.*] pins (CI does it before building natives)
  bichal new DIR --id ID           scaffold a new mod next to bichal-build-logic, then sync it
  bichal release MOD [--beta|--alpha] [--push]
                                   tag v<version>, or the next beta or alpha of it (changelog required); CI publishes the tag
  bichal wiki MOD [--to DIR]       write docs/wiki into a checkout of the repository's GitHub wiki
                                   (without --to: only check its links)
  bichal maven-index DIR [--published DIR]
                                   list every version in the index of a static Maven repository
  bichal secrets [--org ORG]       copy tokens from .env into GitHub Actions secrets (gh CLI);
                                   BICHAL_SYNC_TOKEN only goes to bichal-build-logic
  bichal publish ...               the release publisher (publishing/bichal_publish.py)
  bichal doctor                    check tools, tokens and checkouts
  bichal token-check               can BICHAL_SYNC_TOKEN read, push and tag every mod?
  bichal versions [list]           Minecraft versions, what each mod builds, what is downloaded
  bichal versions use 1.21.10      work on some versions only (the rest is never configured or downloaded)
  bichal versions all              back to every version (and the committed active version)
  bichal versions prefetch         download and decompile every version once, for all mods
  bichal versions status|clean     local cache size; remove NeoForge versions no mod uses
  bichal versions neoforge [1.21]  NeoForge builds published per Minecraft version (to bump the matrix)
  bichal versions fabric [1.21]    Fabric API per Minecraft version, newest Fabric Loader and Loom
  bichal compat plan|run           check a built jar on the Minecraft versions it claims
  bichal ci plan|targets|tag-version|verify-natives|verify-jars ...
                                   used by the workflows in .github/workflows

MOD is a path to a mod checkout or a key from mods.toml (celeris, tessera, ...).
Settings and tokens come from the environment or from .env (in the current
directory or bichal-build-logic; for publish, the mod's too); see .env.example.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "publishing"))

import bichal_ci  # noqa: E402
import bichal_compat  # noqa: E402
import bichal_maven  # noqa: E402
import bichal_publish  # noqa: E402
import bichal_release  # noqa: E402
import bichal_sync  # noqa: E402
import bichal_token  # noqa: E402
import bichal_vendor  # noqa: E402
import bichal_versions  # noqa: E402
import bichal_wiki  # noqa: E402
from bichal_mod import BUILD_LOGIC, DEFAULT_TOKEN, MOD_TOML, BichalError, load_dotenv, load_mod, registry  # noqa: E402

SECRETS = ("MODRINTH_TOKEN", "CURSEFORGE_TOKEN", "BICHAL_SYNC_TOKEN", "PANZER_SYNC_TOKEN")


def resolve_mods(names: list[str], all_mods: bool, exclude: str = "") -> list[Path]:
    known = {m.key: m for m in registry()}
    if all_mods:
        chosen = select_mods("all", exclude)
        missing = [m.key for m in chosen if m.path is None]
        if missing:
            print(f"note: no local checkout for {', '.join(missing)} (set BICHAL_MODS_DIR)", file=sys.stderr)
        return [m.path for m in chosen if m.path is not None]
    if not names:
        names = ["."]
    paths = []
    for name in names:
        path = Path(name)
        if (path / MOD_TOML).is_file():
            paths.append(path.resolve())
        elif name.lower() in known and known[name.lower()].path:
            paths.append(known[name.lower()].path)
        else:
            raise BichalError(f"'{name}' is neither a mod checkout nor a mod in mods.toml with a local checkout")
    return paths


def _keys(value: str) -> list[str]:
    return [k.strip().lower() for k in (value or "").split(",") if k.strip()]


def select_mods(select: str, exclude: str = "") -> list:
    """mods.toml entries for a --select value ("all" or empty, or comma-separated keys in
    any case), minus the --exclude keys. "all" is every mod that is not `ignored`. Unknown
    keys are an error rather than an empty selection, so a typo cannot silently test
    nothing or skip nothing."""
    known = registry()
    all_keys = {m.key for m in known}
    keys = _keys(select)
    excluded = _keys(exclude)
    unknown = [k for k in keys if k != "all" and k not in all_keys] + [k for k in excluded if k not in all_keys]
    if unknown:
        raise BichalError(f"unknown mod(s) {', '.join(unknown)}; mods.toml has {', '.join(sorted(all_keys))}")
    chosen = [m for m in known if not m.ignored] if not keys or keys == ["all"] else [m for m in known if m.key in keys]
    return [m for m in chosen if m.key not in excluded]


def write_outputs(values: dict[str, str]) -> None:
    """Outputs of a GitHub Actions step; nothing outside of one."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            for key, value in values.items():
                f.write(f"{key}<<__BICHAL__\n{value}\n__BICHAL__\n")


def git(root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise BichalError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout.strip()


# --------------------------------------------------------------------------- commands


def cmd_sync(args, write: bool) -> int:
    dirty = 0
    for root in resolve_mods(args.mods, args.all, args.exclude):
        mod = load_mod(root)
        plan = bichal_sync.plan(mod)
        label = f"{mod.name} ({root})"
        for note in plan.notes:
            print(f"::warning::{mod.name}: {note}" if args.ci else f"note: {mod.name}: {note}")
        if not plan.changes:
            print(f"{label}: up to date")
            continue
        dirty += 1
        verb = "synced" if write else "out of sync"
        print(f"{label}: {verb}, {len(plan.changes)} file(s)")
        for change in plan.changes:
            print(f"  {change.action:6} {change.path}")
            if args.diff and change.diff():
                print("    " + change.diff().replace("\n", "\n    "))
        if write:
            bichal_sync.apply(plan)
        elif args.ci:
            files = ", ".join(c.path for c in plan.changes)
            print(f"::warning::{mod.name} differs from bichal-build-logic's shared files ({files}). "
                  f"Run `bichal sync` (or the Mods workflow in BichalBuildLogic) to update them.")
    return 1 if (dirty and not write) else 0


def cmd_vendor(args) -> int:
    failed = 0
    for root in resolve_mods(args.mods, args.all):
        failed |= bichal_vendor.vendor(load_mod(root), args.only, check=args.check, force=args.force)
    return failed


def cmd_mods(args) -> int:
    rows = []
    for m in select_mods(args.select, args.exclude):
        state = "no checkout"
        if m.path:
            try:
                changes = bichal_sync.plan(load_mod(m.path)).changes
                state = "in sync" if not changes else f"{len(changes)} file(s) differ"
            except BichalError as e:
                state = f"error: {e}"
        rows.append({"key": m.key, "repo": m.repo, "private": m.private, "token": m.token,
                     "path": str(m.path or ""), "state": state})
    if args.json:
        print(json.dumps([{"key": r["key"], "repo": r["repo"], "private": r["private"], "token": r["token"]}
                          for r in rows]))
        return 0
    for r in rows:
        print(f"{r['key']:10} {r['repo']:28} {r['state']:20} {r['path']}")
    return 0


def cmd_new(args) -> int:
    dest = Path(args.dir).resolve()
    if dest.exists() and any(dest.iterdir()):
        raise BichalError(f"{dest} already exists and is not empty")
    mod_id = args.id
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", mod_id):
        raise BichalError("--id must be a NeoForge mod id: lowercase letters, digits and _, starting with a letter")
    name = args.name or mod_id.replace("_", " ").title().replace(" ", "")
    package = args.package or f"{args.group}.{mod_id}"
    values = {"id": mod_id, "name": name, "group": args.group, "package": package,
              "package_path": package.replace(".", "/"), "class": name.replace(" ", ""),
              "owner": args.owner, "repo": args.repo or name}
    template = BUILD_LOGIC / "shared" / "new-mod"
    for source in sorted(template.rglob("*")):
        if source.is_dir():
            continue
        rel = str(source.relative_to(template))
        for key, value in values.items():
            rel = rel.replace(f"__{key}__", value)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        text = source.read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace("{{" + key + "}}", value)
        target.write_text(text, encoding="utf-8")
    plan = bichal_sync.plan(load_mod(dest))
    bichal_sync.apply(plan)
    print(f"Created {name} ({mod_id}) in {dest} with {len(plan.changes)} shared files.")
    print("Next: git init, add it to bichal-build-logic/mods.toml, create the GitHub repository and push.")
    return 0


def description_changed(root: Path, last: str | None) -> bool:
    """Whether the README is another than at the tag `last`. True when that is not known here."""
    then = git(root, "rev-parse", "--verify", "--quiet", f"{last}:README.md", check=False) if last else ""
    return not then or then != git(root, "rev-parse", "HEAD:README.md")


def cmd_release(args) -> int:
    for root in resolve_mods(args.mods, False):
        mod = load_mod(root)
        remote = git(root, "ls-remote", "--tags", "--refs", "origin", check=False).splitlines()
        tags = {*git(root, "tag", "--list").splitlines(), *(line.rpartition("refs/tags/")[2] for line in remote)}
        version = bichal_release.next_version(mod, args.channel, tags)
        tag = f"v{version}"
        problems = bichal_release.problems(mod, version)
        if git(root, "status", "--porcelain"):
            problems.append("the working tree has uncommitted changes")
        drift = bichal_sync.plan(mod).changes
        if drift:
            problems.append(f"shared files are out of sync ({', '.join(c.path for c in drift)}): run `bichal sync`")
        if problems:
            for p in problems:
                print(f"::error::{mod.name}: {p}")
            return 1
        head = git(root, "rev-parse", "--short", "HEAD")
        if not args.push:
            print(f"{mod.name}: ready to tag {tag} at {head}; rerun with --push to tag and push (CI then publishes it as {args.channel}).")
            continue
        git(root, "tag", "-a", tag, "-m", f"{mod.name} {version}")
        try:
            git(root, "push", "origin", tag)
        except BichalError:
            git(root, "tag", "-d", tag)  # or the next try would take it for released, and skip its number
            raise
        print(f"{mod.name}: pushed {tag} at {head}; the mod's CI now builds it and publishes it as {args.channel}.")
        if args.channel == bichal_release.RELEASE and mod.config.get("publish", {}).get("curseforge_id") \
                and description_changed(root, bichal_release.last_release(tags)):
            print(f"{mod.name}: its description has changed. CI updates Modrinth's; for CurseForge's, which has no API:\n"
                  f"  bichal publish curseforge --mod {root}")
    return 0


def cmd_wiki(args) -> int:
    # Any repository with a docs/wiki has one: this one is no mod.
    root = Path(args.mod) if (Path(args.mod) / "docs" / "wiki").is_dir() else resolve_mods([args.mod], False)[0]
    if not args.to:
        print(f"{root.resolve().name}: {len(bichal_wiki.pages(root))} wiki page(s), every link leads somewhere")
        return 0
    changed, extra = bichal_wiki.write(root, Path(args.to))
    print(f"{root.resolve().name}: {len(changed)} wiki page(s) changed" + (f" ({', '.join(changed)})" if changed else ""))
    if extra:
        print(f"note: only in the wiki, left as they are: {', '.join(extra)}")
    return 0


def cmd_secrets(args) -> int:
    if not shutil.which("gh"):
        raise BichalError("the GitHub CLI (gh) is required: https://cli.github.com, then `gh auth login`")
    values = {k: os.environ[k] for k in SECRETS if os.environ.get(k)}
    if not values:
        raise BichalError(f"none of {', '.join(SECRETS)} is set (environment or .env)")
    # The sync tokens can push to their mods, so only bichal-build-logic (the
    # Mods workflow) gets them; the publishing tokens go wherever releases run.
    build_logic = "bichal/BichalBuildLogic"
    mods = sorted({m.repo for m in registry()})
    plan = []
    for key, value in values.items():
        if key.endswith("_SYNC_TOKEN"):
            plan.append((key, value, ["--repo", build_logic]))
        elif args.org:
            plan.append((key, value, ["--org", args.org, "--visibility", "all"]))
        else:
            plan += [(key, value, ["--repo", r]) for r in mods + [build_logic]]
    for key, value, target in plan:
        print(f"{'(dry run) ' if args.dry_run else ''}gh secret set {key} {' '.join(target)}")
        if not args.dry_run:
            subprocess.run(["gh", "secret", "set", key, *target], input=value, text=True, check=True)
    return 0


def cmd_doctor(args) -> int:
    ok = True
    print(f"bichal-build-logic: {BUILD_LOGIC}")
    print(f"python: {sys.version.split()[0]} {'ok' if sys.version_info >= (3, 11) else '(3.11+ required)'}")
    for tool in ("git", "gh", "java"):
        print(f"{tool}: {shutil.which(tool) or 'not found'}")
    try:
        import markdown_it  # noqa: F401
        print("markdown-it-py: ok")
    except ImportError:
        print("markdown-it-py: missing (pip install markdown-it-py), needed by `bichal publish`")
    for key in SECRETS:
        print(f"{key}: {'set' if os.environ.get(key) else 'not set'}")
    for m in registry():
        print(f"mod {m.key}: {m.path or 'no local checkout'}")
        ok &= m.path is not None or m.ignored
    return 0 if ok else 1


def cmd_token(args) -> int:
    """Checks each sync token against the mods that use it (mods.toml `token`)."""
    mods = select_mods(args.select, args.exclude)
    names = sorted({m.token for m in mods}) or [DEFAULT_TOKEN]
    lines, warnings, failed = [], [], []
    ok, usable = True, False
    for name in names:
        repos = sorted({m.repo for m in mods if m.token == name})
        raw = os.environ.get(name, "")
        if not raw.strip():
            report = bichal_token.Report([f"{name} is not set (environment, .env, or the repository secret in CI).",
                                          "", "Result: the token is NOT ready (see .env.example)."],
                                         ok=False, warnings=[], usable=False, failed=[])
        else:
            report = bichal_token.check(raw, repos, need_write=not args.read_only)
        if len(names) > 1:
            lines += [f"{name} (for {', '.join(repos)})", ""]
        lines += report.lines + [""]
        warnings += report.warnings
        failed += report.failed
        ok &= report.ok
        usable |= report.usable
    result = bichal_token.Report(lines, ok=ok, warnings=warnings, usable=usable, failed=failed)
    report = "\n".join(result.lines).rstrip()
    print(report)
    in_ci = bool(os.environ.get("GITHUB_ACTIONS"))
    if in_ci:
        for w in result.warnings:
            print(f"::warning::{w}")
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as f:
            f.write("## Sync tokens\n\n" + report + "\n")
    if args.gate and result.usable:
        # Only a token that works nowhere stops the run; a repository it cannot
        # handle is reported here and fails its own job, not everyone's.
        for failure in result.failed:
            print(f"::error::{failure}" if in_ci else f"error: {failure}")
        return 0
    return 0 if result.ok else 1


def cmd_maven_index(args) -> int:
    written = bichal_maven.index(Path(args.repository), Path(args.published) if args.published else None)
    print("\n".join(written) if written else "every index is complete")
    return 0


def cmd_versions(args) -> int:
    pv = bichal_versions
    values = [v.strip() for item in args.values for v in item.split(",") if v.strip()]
    action = args.action
    if action == "neoforge":
        print("\n".join(pv.neoforge_table(values[0] if values else None)))
        return 0
    if action == "fabric":
        print("\n".join(pv.fabric_table(values[0] if values else None)))
        return 0
    mods = [load_mod(p) for p in resolve_mods(args.mod or [], not args.mod)]
    if action == "list":
        names = [m.name for m in mods]
        print(f"{'version':9} {'minecraft':10} {'neoforge':16} {'java':5} {'downloaded':11}" + "".join(f"{n:10}" for n in names))
        for row in pv.table(mods):
            print(f"{row.version:9} {row.minecraft:10} {row.neoforge:16} {row.java:<5} {'yes' if row.cached else 'no':11}"
                  + "".join(f"{row.mods[n]:10}" for n in names))
        print("\nbuilds: CI and local builds; excluded: not ported yet (-Pstonecutter.versions=<v> still builds it);")
        print("local/skipped: this checkout works on a subset (bichal versions use), the rest is not configured.")
        return 0
    if action == "use":
        if not values:
            raise BichalError("which versions? e.g. `bichal versions use 1.21.10`")
        for mod in mods:
            print(pv.use(mod, values, switch=not args.no_switch))
        return 0
    if action == "all":
        for mod in mods:
            print(pv.use_all(mod, reset=not args.keep_active))
        return 0
    if action == "prefetch":
        for line in pv.prefetch(mods, values or None):
            print(line)
        return 0
    if action in ("status", "clean"):
        home = pv.gradle_home() / "caches"
        for name in ("neoformruntime", "modules-2"):
            path = home / name
            print(f"{path}: {pv.human(pv.dir_size(path)) if path.is_dir() else 'absent'}")
        cached = pv.neoforge_cache()
        print(f"NeoForge versions downloaded: {', '.join(cached) or 'none'}")
        stale = pv.stale_neoforge()
        if action == "status":
            print(f"Not used by the version matrix: {', '.join(stale) or 'none'}"
                  + (" (bichal versions clean --yes removes them)" if stale else ""))
            return 0
        for line in pv.clean(stale, dry_run=not args.yes) or ["nothing to remove"]:
            print(line)
        if stale and not args.yes:
            print("Dry run: add --yes to remove them.")
        return 0
    raise BichalError(f"unknown action {action}")


def cmd_compat(args) -> int:
    mod = load_mod(Path(args.mod))
    if args.compat_command == "plan":
        result = bichal_compat.plan_json(mod, _keys(args.versions) or None)
        if args.github_output:
            client = (mod.config.get("compat") or {}).get("side") == "client"
            write_outputs({"builds": result, "client": str(client).lower()})
        print(result)
        return 0
    build = json.loads(args.build)
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    ok, summary = bichal_compat.run_all(mod, build, work)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as f:
            f.write("```\n" + "\n".join(summary) + "\n```\n")
    return 0 if ok else 1


def cmd_ci(args) -> int:
    if args.ci_command == "targets":
        result = json.dumps(bichal_versions.targets(_keys(args.versions)))
        if args.github_output:
            write_outputs({"targets": result})
        print(result)
        return 0
    mod = load_mod(Path(args.mod))
    if args.ci_command == "tag-version":
        version = bichal_release.apply_tag(mod, args.tag) if args.tag else mod.version
        # The mod as it was: once it has the tag's version, what it needs of others is out.
        problems = bichal_release.problems(mod, version) if args.tag and args.strict else []
        print(" ".join([mod.name, version, *(f"{dep_id}={dep.get('version')}" for dep_id, dep in load_mod(mod.root).depends_on.items())]))
        for problem in problems:
            print(f"::error::{mod.name} {version}: {problem}")
        return 1 if problems else 0
    if args.ci_command == "plan":
        result = bichal_ci.plan(mod, args.versions)
        if args.github_output:
            write_outputs(result)
        print(json.dumps(result, indent=2))
        return 0
    if args.ci_command == "verify-natives":
        errors, report = bichal_ci.glibc_errors(mod, Path(args.natives or mod.root / "natives")), []
    else:
        errors, report = bichal_ci.verify_jars(mod, Path(args.libs or mod.root / "build" / "libs"), args.strict)
    for line in report:
        print(f"ok: {line}")
    for e in errors:
        print(f"::error::{e}")
    return 1 if errors else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    load_dotenv(Path.cwd(), BUILD_LOGIC)
    if argv[:1] == ["publish"]:
        return bichal_publish.main(argv[1:])

    p = argparse.ArgumentParser(prog="bichal", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("sync", "check"):
        s = sub.add_parser(name, help=f"{name} the shared files of mods")
        s.add_argument("mods", nargs="*")
        s.add_argument("--all", action="store_true", help="every mod in mods.toml with a local checkout")
        s.add_argument("--exclude", default="", help="with --all: comma-separated keys to skip")
        s.add_argument("--diff", action="store_true", help="show what changes")
        s.add_argument("--ci", action="store_true", help="GitHub annotations instead of plain notes")
    s = sub.add_parser("vendor", help="fetch the pinned third-party sources of mods")
    s.add_argument("mods", nargs="*")
    s.add_argument("--all", action="store_true")
    s.add_argument("--only", action="append", help="just this [vendor.<name>] (repeatable)")
    s.add_argument("--check", action="store_true", help="report what is missing or out of date, fetch nothing")
    s.add_argument("--force", action="store_true", help="fetch again even when the marker says it is current")
    s = sub.add_parser("mods", help="list the mods")
    s.add_argument("--json", action="store_true")
    s.add_argument("--select", default="all", help="comma-separated keys, or all")
    s.add_argument("--exclude", default="", help="comma-separated keys to leave out")
    s = sub.add_parser("new", help="scaffold a new mod")
    s.add_argument("dir")
    s.add_argument("--id", required=True)
    s.add_argument("--name")
    s.add_argument("--group", default="net.bichal.mods")
    s.add_argument("--package")
    s.add_argument("--owner", default="bichal")
    s.add_argument("--repo", help="GitHub repository name (default: the mod name)")
    s = sub.add_parser("release", help="tag a release")
    s.add_argument("mods", nargs="*")
    s.add_argument("--push", action="store_true")
    which = s.add_mutually_exclusive_group()
    which.add_argument("--channel", choices=bichal_release.CHANNELS, default=bichal_release.RELEASE)
    for name in (bichal_release.BETA, bichal_release.ALPHA):
        which.add_argument(f"--{name}", dest="channel", action="store_const", const=name, help=f"the next {name} of [mod] version")
    s = sub.add_parser("wiki", help="write docs/wiki into a checkout of the GitHub wiki")
    s.add_argument("mod", nargs="?", default=".")
    s.add_argument("--to", help="the checkout of <repository>.wiki.git")
    s = sub.add_parser("maven-index", help="list every version in the index of a static Maven repository")
    s.add_argument("repository", help="the directory with the group's first part in it")
    s.add_argument("--published", help="a checkout of what it will be copied over, whose versions count too (POMs are enough)")
    s = sub.add_parser("secrets", help="push .env tokens to GitHub Actions secrets")
    s.add_argument("--org", help="set organization secrets instead of per-repository ones")
    s.add_argument("--dry-run", action="store_true")
    sub.add_parser("doctor", help="check the local setup")
    s = sub.add_parser("token-check", help="check BICHAL_SYNC_TOKEN against every mod repository")
    s.add_argument("--summary", help="also append the report to this file (GitHub step summary)")
    s.add_argument("--select", default="all", help="comma-separated keys from mods.toml, or all")
    s.add_argument("--exclude", default="", help="comma-separated keys to leave out")
    s.add_argument("--read-only", action="store_true", help="only reading is needed (e.g. to build)")
    s.add_argument("--gate", action="store_true",
                   help="fail only if the token works for no selected repository (CI pre-check)")
    sub.add_parser("publish", help="release publisher (see docs/wiki/Publishing.md)", add_help=False)
    s = sub.add_parser("versions", help="Minecraft versions and their local cache")
    s.add_argument("action", nargs="?", default="list",
                   choices=["list", "use", "all", "prefetch", "status", "clean", "neoforge", "fabric"])
    s.add_argument("values", nargs="*", help="versions (use, prefetch; neoforge: oldest Minecraft to list, default 1.20)")
    s.add_argument("--mod", action="append", help="mod path or key (repeatable; default every local checkout)")
    s.add_argument("--no-switch", action="store_true", help="use: keep Stonecutter's active version")
    s.add_argument("--keep-active", action="store_true", help="all: do not reset Stonecutter's active version")
    s.add_argument("--yes", action="store_true", help="clean: really remove")
    s = sub.add_parser("compat", help="run a built jar on the Minecraft versions it claims (game_versions)")
    s.add_argument("compat_command", choices=["plan", "run"])
    s.add_argument("--mod", default=".")
    s.add_argument("--versions", default="", help="plan: only these build versions")
    s.add_argument("--github-output", action="store_true")
    s.add_argument("--build", help="run: one entry of the plan (JSON)")
    s.add_argument("--work", default="build/compat", help="run: where servers are installed")
    s.add_argument("--summary", help="run: append the results to this file (GitHub step summary)")
    s = sub.add_parser("ci", help="CI helpers")
    s.add_argument("ci_command", choices=["plan", "targets", "tag-version", "verify-natives", "verify-jars"])
    s.add_argument("--mod", default=".")
    s.add_argument("--github-output", action="store_true")
    s.add_argument("--natives", help="verify-natives: the directory with <os>/<arch>/ (default: the mod's natives/)")
    s.add_argument("--libs", help="verify-jars: the directory with <version>/ (default: the mod's build/libs/)")
    s.add_argument("--tag", default="", help="tag-version: the tag being built, whose version the TOML of the checkout gets")
    s.add_argument("--strict", action="store_true",
                   help="verify-jars: natives the mod can run without count too; tag-version: fail if it cannot be released yet")
    s.add_argument("--versions", default="", help="plan: build only these versions (may be excluded ones); targets: which")
    args = p.parse_args(argv)

    try:
        if args.command in ("sync", "check"):
            return cmd_sync(args, write=args.command == "sync")
        return {"mods": cmd_mods, "vendor": cmd_vendor, "new": cmd_new, "release": cmd_release, "wiki": cmd_wiki,
                "maven-index": cmd_maven_index,
                "secrets": cmd_secrets, "doctor": cmd_doctor, "token-check": cmd_token, "versions": cmd_versions, "compat": cmd_compat,
                "ci": cmd_ci}[args.command](args)
    except BichalError as e:
        # 2, not 1: `check` uses 1 for "files differ", and CI tells them apart.
        print(f"error: {e}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - a crash is an error, never "files differ"
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())
