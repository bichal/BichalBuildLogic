"""The GitHub wiki of a mod, from the pages it keeps in docs/wiki.

There a link to another page is to its file, `[Settings](Settings.md)`, so that it works while
reading the repository; in the wiki it is to the page, `[Settings](Settings)`.
"""
from __future__ import annotations

import re
from pathlib import Path

from bichal_mod import BichalError

# Images too: one that is a file of the repository is not there in the wiki either.
_LINK = re.compile(r"\]\(([^)\s]+)\)")
_CODE = re.compile(r"(```.*?```|`[^`\n]*`)", re.S)


def pages(root: Path) -> dict[str, str]:
    """File name -> text of every page as the wiki needs it. A link that leads nowhere there is an error."""
    source = {p.name: p.read_text(encoding="utf-8") for p in sorted((root / "docs" / "wiki").glob("*.md"))}
    names = {name[:-3] for name in source}
    broken: list[str] = []

    def convert(page: str, text: str) -> str:
        def link(match: re.Match) -> str:
            target = match[1]
            if re.match(r"[a-z][a-z0-9+.-]*:|#", target):
                return match[0]
            name, _, anchor = target.partition("#")
            name = name[2:] if name.startswith("./") else name
            name = name[:-3] if name.endswith(".md") else name
            if name not in names:
                broken.append(f"{page}: {target}")
            return f"]({name}{'#' + anchor if anchor else ''})"
        # Every other part is code, where nothing is a link.
        parts = _CODE.split(text)
        return "".join(part if i % 2 else _LINK.sub(link, part) for i, part in enumerate(parts))

    result = {name: convert(name, text) for name, text in source.items()}
    if broken:
        raise BichalError("docs/wiki has links to no page of the wiki (use a full URL): " + ", ".join(broken))
    return result


def write(root: Path, wiki: Path) -> tuple[list[str], list[str]]:
    """Writes the pages into a checkout of the wiki. Returns the names of those that changed, and of those only
    the wiki has, which stay."""
    wanted = pages(root)
    changed = []
    for name, text in wanted.items():
        path = wiki / name
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8", newline="\n")
            changed.append(name)
    return changed, sorted(p.name for p in wiki.glob("*.md") if p.name not in wanted)
