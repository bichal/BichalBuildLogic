"""CI helpers for .github/workflows/mod-ci.yml: everything that differs between
mods comes out of their TOML here, so the workflow itself is the same for all.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

import bichal_vendor
from bichal_legal import Legal
from bichal_mod import BUILD_LOGIC, CATALOG, Mod, BichalError, java_for, read_toml, version_order

# GitHub-hosted runner per native platform (ppc64le/riscv64 have none: such
# libraries must be prebuilt and committed under natives/).
RUNNERS = {
    "linux-x86_64": "ubuntu-latest",
    "linux-aarch64": "ubuntu-24.04-arm",
    "windows-x86_64": "windows-latest",
    "windows-aarch64": "windows-11-arm",
    "macos-x86_64": "macos-15-intel",
    "macos-aarch64": "macos-15-intel",
}
# Platforms built on a machine of another kind: what CMake has to be told. Their native tests cannot
# run there. Apple Silicon's own runners (macos-15) can stay queued until GitHub cancels the job.
CROSS_COMPILED = {
    "macos-aarch64": "-DCMAKE_SYSTEM_NAME=Darwin -DCMAKE_SYSTEM_PROCESSOR=arm64 -DCMAKE_OSX_ARCHITECTURES=arm64",
}


def native_file(lib: str, platform: str) -> str:
    """CMake's default shared-library name, as NativeLibrarySpec.fileName."""
    os_name = platform.split("-", 1)[0]
    return {"windows": f"{lib}.dll", "macos": f"lib{lib}.dylib"}.get(os_name, f"lib{lib}.so")


def jar_entry(lib: str, spec: dict, platform: str) -> str:
    os_name = platform.split("-", 1)[0]
    return f"natives/{platform}/{spec.get(f'jar_name_{os_name}', native_file(lib, platform))}"


def native_matrix(mod: Mod) -> list[dict]:
    """One job per CMake-backed [natives.<name>] platform; ci_linux_script
    builds every Linux platform of that library in a single job instead."""
    entries = []
    for lib, spec in mod.natives.items():
        if not spec.get("cmake_dir"):
            continue
        platforms = list(spec.get("platforms", []))
        common = {"lib": lib, "cmake_dir": spec["cmake_dir"], "cmake_args": ""}
        script = spec.get("ci_linux_script", "")
        if script:
            linux = [p for p in platforms if p.startswith("linux-")]
            platforms = [p for p in platforms if not p.startswith("linux-")]
            if linux:
                outputs = [f"natives/linux/{p.split('-', 1)[1]}/{native_file(lib, p)}" for p in linux]
                entries.append(dict(common, key="linux", platform=" ".join(linux), runner=RUNNERS["linux-x86_64"],
                                    script=script, file="", outputs=" ".join(outputs)))
        for p in platforms:
            if p not in RUNNERS:
                raise BichalError(f"[natives.{lib}] {p}: no GitHub runner builds it; commit a prebuilt binary "
                                  f"under natives/ and drop cmake_dir, or remove the platform")
            os_name, arch = p.split("-", 1)
            entries.append(dict(common, key=p, platform=p, runner=RUNNERS[p], script="", cmake_args=CROSS_COMPILED.get(p, ""),
                                file=native_file(lib, p), outputs=f"natives/{os_name}/{arch}/{native_file(lib, p)}"))
    return entries


# Bump to rebuild every cached native library (e.g. after changing how
# mod-ci.yml builds them).
NATIVES_CACHE_SALT = "natives-v1"
_SKIPPED_DIRS = {".git", "build", "out", "__pycache__"}


def natives_key(mod: Mod, matrix: list[dict]) -> str:
    """Cache key of everything CI builds from source under [natives.*]: the
    build matrix, the glibc each library promises (only a build checks it) and
    every file of its cmake_dir and ci_linux_script. Unchanged sources reuse
    the previous build."""
    digest = hashlib.sha256(NATIVES_CACHE_SALT.encode())
    digest.update(json.dumps(matrix, sort_keys=True).encode())
    digest.update(json.dumps({lib: spec.get("glibc") for lib, spec in mod.natives.items()}, sort_keys=True).encode())
    # What [vendor.*] fetches is part of what gets built: a new pin or patch is a new key.
    for name, spec in sorted(mod.config.get("vendor", {}).items()):
        digest.update(name.encode() + bichal_vendor.fingerprint(mod, spec).encode())
    roots: set[Path] = set()
    for spec in mod.natives.values():
        for key in ("cmake_dir", "ci_linux_script"):
            if spec.get(key):
                roots.add(mod.root / spec[key])
    files: set[Path] = set()
    for root in roots:
        if root.is_file():
            files.add(root)
        elif root.is_dir():
            files.update(f for f in root.rglob("*")
                         if f.is_file() and not _SKIPPED_DIRS.intersection(f.relative_to(root).parts))
    for f in sorted(files):
        digest.update(f.relative_to(mod.root).as_posix().encode() + b"\0")
        digest.update(f.read_bytes())
    return f"natives-{mod.id}-{digest.hexdigest()[:20]}"


def tracked_binaries(mod: Mod) -> list[str]:
    """Compiled files git tracks. CI builds every [natives.*] library with a cmake_dir from source, and one that
    is committed would end up in the jar in its place; only a library without a cmake_dir comes from the repository.
    An .obj is not looked at: in a mod it is a model."""
    listed = subprocess.run(["git", "-C", str(mod.root), "ls-files", "-z"], capture_output=True, text=True)
    prebuilt = {native_file(lib, p) for lib, spec in mod.natives.items() if not spec.get("cmake_dir")
                for p in spec.get("platforms", [])}
    return [f for f in listed.stdout.split("\0")
            if re.search(r"\.(so|dll|dylib|lib|exp|pdb|a|o|exe)(\.\d+)*$", f) and Path(f).name not in prebuilt]


def glibc_errors(mod: Mod, natives: Path) -> list[str]:
    """The built Linux libraries under `natives` that need a newer glibc than `[natives.<name>] glibc` promises."""
    errors = []
    for lib, spec in mod.natives.items():
        promised = spec.get("glibc")
        if not promised:
            continue
        for library in sorted(natives.glob(f"linux/*/{native_file(lib, 'linux-')}")):
            # readelf, unlike objdump, reads the libraries of every architecture.
            wanted = subprocess.run(["readelf", "-W", "--version-info", str(library)],
                                    capture_output=True, text=True, check=True).stdout
            needed = max(re.findall(r"GLIBC_(\d+(?:\.\d+)+)", wanted), key=version_order, default="0")
            if version_order(needed) > version_order(promised):
                errors.append(f"{library.relative_to(natives)} needs glibc {needed}, and [natives.{lib}] promises {promised}")
    return errors


def cache_key(mod: Mod, versions: list[str]) -> str:
    """Identifies what the build downloads: Minecraft, NeoForge, Fabric API and Mod Menu per version, Fabric
    Loader, the Gradle plugins (the version catalog) and the Gradle distribution."""
    downloads = ("minecraft_version", "neo_version", "parchment_mappings_version", "fabric_api_version", "modmenu_version")
    blocks = {v: mod.config.get(v, {}) for v in sorted(versions)}
    wrapper = mod.root / "gradle" / "wrapper" / "gradle-wrapper.properties"
    parts = {
        "versions": {v: {k: block.get(k, "") for k in downloads} for v, block in blocks.items()},
        "loaders": mod.config.get("stonecutter", {}).get("loaders", []),
        "fabric": mod.config.get("fabric", {}),
        "plugins": read_toml(BUILD_LOGIC / CATALOG)["versions"],
        "gradle": wrapper.read_text(encoding="utf-8") if wrapper.is_file() else "",
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


GRADLE_JAVA = 25  # the JDK Gradle itself runs on


def plan(mod: Mod, requested: str = "") -> dict:
    committed = tracked_binaries(mod)
    if committed:
        raise BichalError(f"compiled files are committed: {', '.join(committed)}. CI builds them from source; "
                          "remove them with `git rm --cached`")
    versions = mod.stonecutter_versions
    gradle_versions = ""
    if requested.strip():
        wanted = [v.strip() for v in requested.split(",") if v.strip()]
        unknown = [v for v in wanted if v not in mod.available_versions]
        if unknown:
            raise BichalError(f"versions {unknown} are not in {mod.name}'s profile {mod.available_versions}")
        active = mod.config.get("stonecutter", {}).get("vcs_version")
        versions = [v for v in mod.available_versions if v in wanted or v == active]
        gradle_versions = f"-Pstonecutter.versions={','.join(wanted)}"
    # setup-java makes the last one the default JAVA_HOME, Gradle's own JVM, which
    # must be 25 even when only 1.21.x is built (Fabric Loom 1.18, a dependency of
    # the build logic itself, needs it); toolchains still compile each version
    # with its own JDK.
    javas = sorted({java_for(mod.config.get(v, {}).get("minecraft_version", v)) for v in versions} | {21, GRADLE_JAVA})
    source_deps = [
        {"id": dep_id, "repo": dep["repo"], "versions": ",".join(versions)}
        for dep_id, dep in mod.depends_on.items()
        if dep.get("ci_build_from_source") and dep.get("repo")
    ]
    ci = mod.config.get("ci", {})
    natives = native_matrix(mod)
    return {
        "mod-id": mod.id,
        "version": mod.version,
        "natives": json.dumps({"include": natives}),
        "has-natives": str(bool(natives)).lower(),
        "natives-key": natives_key(mod, natives) if natives else "",
        "strict-natives": str(bool(mod.natives)).lower(),
        "java": "\n".join(str(j) for j in javas),
        "source-deps": json.dumps(source_deps),
        "gradle-tasks": ci.get("gradle_tasks", "build buildAndCollect"),
        # [ci] display = true: the tasks start game clients (self-tests), run under Xvfb with Mesa.
        "display": str(bool(ci.get("display"))).lower(),
        "jars-artifact": f"{mod.id}-jars",
        "maven-pages": str(bool(mod.config.get("publish", {}).get("maven_pages"))).lower(),
        "versions": ",".join(versions),
        "gradle-versions": gradle_versions,
        "cache-key": cache_key(mod, versions),
    }


# --------------------------------------------------------------------------- jar verification


def verify_jars(mod: Mod, libs: Path, strict: bool) -> tuple[list[str], list[str]]:
    """Checks every collected jar of a build (errors, report lines): the universal
    jar carries every declared native and the legal files, each per-system jar the
    same but only its own OS's natives (the java jar none), also in the mods that are
    inside it ([depends_on.<id>] embed), and every sources jar exists with the legal
    files. `strict`: a native the mod can run without counts too."""
    errors, report = [], []
    version_dir = libs / mod.version
    pattern = re.compile(rf"^{re.escape(mod.id)}-{re.escape(mod.version)}\+([^-]+(?:-[^-]+)*?)\.jar$")
    universal = sorted(p for p in version_dir.glob("*.jar")
                       if pattern.match(p.name) and not re.search(r"-(sources|dev|windows|linux|macos|java)\.jar$", p.name))
    if not universal:
        return [f"no {mod.id}-{mod.version}+<minecraft>.jar in {version_dir}"], report

    legal = Legal(mod)
    legal_entries = ["META-INF/LICENSE", f"META-INF/{legal.code['file']}", f"META-INF/{legal.assets['file']}"]
    if legal.components:
        legal_entries.append("META-INF/NOTICE")
    systems = mod.config.get("publish", {}).get("platforms", [])
    declared = {jar_entry(lib, spec, p): strict or spec.get("required", True)
                for lib, spec in mod.natives.items() for p in spec.get("platforms", [])}

    embedded = {dep_id: dep["version"] for dep_id, dep in mod.depends_on.items() if dep.get("embed")}

    def entries(name: str, archive: zipfile.ZipFile, natives: str) -> set[str]:
        """The files in `archive`, whose natives may only be those whose path starts with `natives`."""
        names = {n for n in archive.namelist() if not n.endswith("/")}
        foreign = sorted(n for n in names if n.startswith("natives/") and not (natives and n.startswith(natives)))
        if foreign:
            errors.append(f"{name} has natives of other systems: {', '.join(foreign)}")
        return names

    def check(jar: Path, required: list[str], natives: str = "", mods: bool = True) -> set[str]:
        """The files in `jar`: every `required` one, the `mods` it embeds, and no natives but those under `natives`."""
        if not jar.is_file():
            errors.append(f"missing {jar.name}")
            return set()
        with zipfile.ZipFile(jar) as archive:
            names = entries(jar.name, archive, natives)
            inside = [n for n in names if re.fullmatch(r"META-INF/(jarjar|jars)/[^/]+\.jar", n)]
            for n in inside:
                with zipfile.ZipFile(io.BytesIO(archive.read(n))) as nested:
                    entries(f"{jar.name}!{n}", nested, natives)
        errors.extend(f"{jar.name} lacks {entry}" for entry in required if entry not in names)
        if mods:
            errors.extend(f"{jar.name} does not have {dep_id} {version} inside" for dep_id, version in embedded.items()
                          if not any(Path(n).name.startswith(f"{dep_id}-") and n.endswith(f"-{version}.jar") for n in inside))
        return names

    for jar in universal:
        names = check(jar, legal_entries + [e for e, required in declared.items() if required], "natives/")
        for system in systems:
            prefix = "" if system == "java" else f"natives/{system}-"
            check(jar.with_name(f"{jar.stem}-{system}.jar"),
                  legal_entries + [e for e in declared if prefix and e.startswith(prefix) and e in names], prefix)
        check(jar.with_name(f"{jar.stem}-sources.jar"), ["META-INF/LICENSE"], mods=False)
        natives = sorted({n.split("/")[1] for n in names if n.startswith("natives/")})
        report.append(f"{jar.name}: {len(natives)} native platforms, legal files, "
                      + "".join(f"{dep_id} {version} inside, " for dep_id, version in embedded.items())
                      + f"+ {'/'.join([*systems, 'sources'])}")
    return errors, report
