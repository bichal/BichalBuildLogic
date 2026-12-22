"""The version index of a static Maven repository (`bichal maven-index`).

Gradle publishes into an empty directory, so the maven-metadata.xml it writes there lists the version
being published and no other. Copied over a repository that has more, it hides them: they can still be
asked for by number, but a version range, a dependency bot or `latest.release` only finds the last one.
Here the index is made from the versions whose files are there.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from bichal_mod import BichalError

METADATA = "maven-metadata.xml"
CHECKSUMS = ("md5", "sha1", "sha256", "sha512")


def order(version: str) -> list[tuple]:
    """Sorts as people read versions: 0.3.1.1 < 0.3.2 < 0.4.0-beta < 0.4.0."""
    parts = [(2, int(part), "") if part.isdigit() else (0, 0, part) for part in re.findall(r"\d+|[a-zA-Z]+", version)]
    return parts + [(1, 0, "")]  # an end comes after a word and before a number


def versions(repository: Path) -> dict[str, set[str]]:
    """The versions of each artifact, by its directory in the repository: those with a POM."""
    found: dict[str, set[str]] = {}
    for pom in repository.rglob("*.pom"):
        version, artifact = pom.parent.name, pom.parent.parent
        if pom.name == f"{artifact.name}-{version}.pom":
            found.setdefault(artifact.relative_to(repository).as_posix(), set()).add(version)
    return found


def listed(metadata: Path) -> list[str]:
    if not metadata.is_file():
        return []
    return [node.text or "" for node in ElementTree.parse(metadata).iterfind("versioning/versions/version")]


def render(artifact: str, known: list[str], updated: str) -> str:
    group, _, name = artifact.rpartition("/")
    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<metadata>",
        f"  <groupId>{group.replace('/', '.')}</groupId>",
        f"  <artifactId>{name}</artifactId>",
        "  <versioning>",
        f"    <latest>{known[-1]}</latest>",
        f"    <release>{known[-1]}</release>",
        "    <versions>",
        *(f"      <version>{version}</version>" for version in known),
        "    </versions>",
        f"    <lastUpdated>{updated}</lastUpdated>",
        "  </versioning>",
        "</metadata>",
        "",
    ])


def index(repository: Path, published: Path | None = None) -> list[str]:
    """
    Writes the index of every artifact in `repository` that does not list all of its versions.

    `published` is what it will be copied over: its versions count too. Returns what was written.
    """
    if not repository.is_dir():
        raise BichalError(f"{repository} is not a directory")
    found = versions(repository)
    for artifact, more in (versions(published) if published else {}).items():
        found.setdefault(artifact, set()).update(more)
    if not found:
        raise BichalError(f"no artifact in {repository}")
    updated = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    written = []
    for artifact, all_versions in sorted(found.items()):
        known = sorted(all_versions, key=order)
        metadata = repository / artifact / METADATA
        if listed(metadata) == known:
            continue
        metadata.parent.mkdir(parents=True, exist_ok=True)
        data = render(artifact, known, updated).encode()
        metadata.write_bytes(data)
        for checksum in CHECKSUMS:
            metadata.with_name(f"{METADATA}.{checksum}").write_text(hashlib.new(checksum, data).hexdigest(), encoding="ascii")
        written.append(f"{artifact}: {', '.join(known)}")
    return written
