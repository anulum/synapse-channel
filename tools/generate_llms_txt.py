# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — generate and verify docs/llms.txt from the documentation navigation
"""Generate (or verify) ``docs/llms.txt``, the llmstxt.org index of the documentation site.

The file starts with ``# <site_name>`` and a ``> <site_description>`` summary.
Then comes one ``##`` section per top-level ``nav`` group, with one line per page:
``- [Title](absolute URL): description``. Top-level pages that belong to no group
are listed under ``## Documentation``.

- **Titles** come from ``nav``.
- **URLs** join the normalised ``site_url`` (one trailing slash) with the page's
  directory URL: ``index.md`` becomes the site root and ``a/b.md`` becomes ``a/b/``.
- **Descriptions** take the first prose paragraph after the page's H1, with its
  Markdown removed, cut at the first sentence end and capped at
  :data:`MAX_DESCRIPTION` characters. Prose here means not a heading, list, quote,
  table, code fence, admonition or HTML block. The output therefore depends only
  on the committed files.

**Refused:** a ``nav`` page that does not exist, a page under an excluded
directory, a page without an H1, and a page without a prose paragraph.

``mkdocs.yml`` is read with ``yaml.safe_load``, so no tag is ever constructed. A
configuration that needs a Python tag fails here, and says so.

``--update`` writes the file and ``--check`` fails when it is stale. MkDocs copies
``docs/llms.txt`` to the site root, and REUSE covers it through the ``docs/**``
annotation, so it carries no header and llmstxt.org's ``#`` first line holds.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("docs") / "llms.txt"
MAX_DESCRIPTION = 200
DEFAULT_SECTION = "Documentation"
EXCLUDED_DIRECTORIES = ("internal/", "_generated/", "readme/")
"""Page directories the site excludes; a ``nav`` entry into one is refused."""

_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE = re.compile(r"^\s*(```|~~~)")
_NOT_PROSE = re.compile(r"^\s*(#|>|\||[-*+]\s|\d+[.)]\s|<|!!!|\?\?\?|!\[|\[!|---|\*\*\*|___)")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_REFERENCE_LINK = re.compile(r"\[([^\]]+)\]\[[^\]]*\]")
_CODE = re.compile(r"`([^`]*)`")
"""A code span; ``split`` puts its content at odd indexes, kept verbatim."""
_STAR_EMPHASIS = re.compile(r"(\*\*|\*)(\S(?:.*?\S)?)\1")
_UNDERSCORE_EMPHASIS = re.compile(r"(?<!\w)(__|_)(\S(?:.*?\S)?)\1(?!\w)")
"""Underscore emphasis never starts or ends inside a word, as in CommonMark."""
_TAG = re.compile(r"<[^>]+>")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


class LlmsTxtError(Exception):
    """The navigation or a page cannot produce a truthful ``llms.txt`` entry."""


@dataclass(frozen=True)
class Entry:
    """One listed page.

    Attributes
    ----------
    section : str
        The ``##`` section the page is listed under.
    title : str
        The page title from ``nav``.
    page : str
        The page path relative to the docs directory.
    """

    section: str
    title: str
    page: str


def load_config(path: Path) -> dict[str, Any]:
    """Read ``mkdocs.yml`` with ``yaml.safe_load``.

    Raises
    ------
    LlmsTxtError
        When the file is not a mapping or lacks ``site_name``, ``site_url`` or ``nav``.
    """
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise LlmsTxtError(f"{path}: not a YAML mapping")
    for key in ("site_name", "site_url", "nav"):
        if not config.get(key):
            raise LlmsTxtError(f"{path}: {key} is missing")
    return config


def nav_entries(nav: list[Any]) -> Iterator[Entry]:
    """Yield every page of ``nav`` with its section; external links are skipped.

    Raises
    ------
    LlmsTxtError
        When an item is neither a page path nor a one-key mapping.
    """
    yield from _walk(nav, None)


def _walk(items: list[Any], section: str | None) -> Iterator[Entry]:
    """Yield the pages of one ``nav`` level; ``section`` is the top-level group."""
    for item in items:
        if isinstance(item, str):
            title, value = item, item
        elif isinstance(item, dict) and len(item) == 1:
            ((title, value),) = item.items()
        else:
            raise LlmsTxtError(f"nav item {item!r} is neither a page nor a one-key mapping")
        if isinstance(value, list):
            yield from _walk(value, section or str(title))
        elif not isinstance(value, str):
            raise LlmsTxtError(f"nav item {title!r} has no page path")
        elif "://" not in value:
            yield Entry(section or DEFAULT_SECTION, str(title), value)


def page_url(site_url: str, page: str) -> str:
    """Return the absolute directory URL MkDocs builds for ``page``."""
    base = site_url.rstrip("/") + "/"
    stem = page.removesuffix(".md")
    if stem == "index":
        return base
    return f"{base}{stem.removesuffix('/index')}/"


def description(text: str, *, page: str) -> str:
    """Return the first sentence of the first prose paragraph after the H1.

    Raises
    ------
    LlmsTxtError
        When the page has no H1 or no prose paragraph after it.
    """
    lines = _HTML_COMMENT.sub("", text).splitlines()
    start = next((index for index, line in enumerate(lines) if line.startswith("# ")), None)
    if start is None:
        raise LlmsTxtError(f"{page}: no H1")
    paragraph = _first_paragraph(lines[start + 1 :])
    if not paragraph:
        raise LlmsTxtError(f"{page}: no prose paragraph after the H1")
    return _first_sentence(_plain(paragraph))


def _first_paragraph(lines: list[str]) -> str:
    """Return the first block of prose lines, skipping code fences and other blocks."""
    in_fence = False
    collected: list[str] = []
    for line in lines:
        if _FENCE.match(line):
            if collected:
                break
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not line.strip():
            if collected:
                break
            continue
        if _NOT_PROSE.match(line) or (not collected and line.startswith("    ")):
            if collected:
                break
            continue
        collected.append(line.strip())
    return " ".join(collected)


def _plain(markdown: str) -> str:
    """Drop images and link targets, then emphasis and tags outside code; keep code verbatim."""
    unlinked = _REFERENCE_LINK.sub(r"\1", _LINK.sub(r"\1", _IMAGE.sub("", markdown)))
    pieces: list[str] = []
    for index, piece in enumerate(_CODE.split(unlinked)):
        if index % 2:
            pieces.append(piece)
            continue
        text = _STAR_EMPHASIS.sub(r"\2", piece)
        text = _UNDERSCORE_EMPHASIS.sub(r"\2", text)
        pieces.append(_TAG.sub("", text))
    return " ".join("".join(pieces).split())


def _first_sentence(text: str) -> str:
    """Cut ``text`` at its first sentence end, then at a word within the cap."""
    match = _SENTENCE_END.search(text)
    sentence = text[: match.end()] if match else text
    if len(sentence) <= MAX_DESCRIPTION:
        return sentence
    return sentence[: MAX_DESCRIPTION - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def render(root: Path) -> str:
    """Return the ``llms.txt`` text for the documentation under ``root``.

    Raises
    ------
    LlmsTxtError
        When ``mkdocs.yml`` or any listed page cannot produce an entry.
    """
    config = load_config(root / "mkdocs.yml")
    docs = root / str(config.get("docs_dir", "docs"))
    sections: dict[str, list[str]] = {}
    for entry in nav_entries(config["nav"]):
        if entry.page.startswith(EXCLUDED_DIRECTORIES):
            raise LlmsTxtError(f"{entry.page}: nav lists a page the site excludes")
        path = docs / entry.page
        if not path.is_file():
            raise LlmsTxtError(f"{entry.page}: nav lists a page that does not exist")
        text = description(path.read_text(encoding="utf-8"), page=entry.page)
        url = page_url(str(config["site_url"]), entry.page)
        sections.setdefault(entry.section, []).append(f"- [{entry.title}]({url}): {text}")
    out = [f"# {config['site_name']}", ""]
    if config.get("site_description"):
        out += [f"> {config['site_description']}", ""]
    for name, lines in sections.items():
        out += [f"## {name}", "", *lines, ""]
    return "\n".join(out)


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    """Run in ``--update`` or ``--check`` mode and return a shell status."""
    parser = argparse.ArgumentParser(description="Generate or verify docs/llms.txt.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--update", action="store_true", help="Write docs/llms.txt.")
    group.add_argument("--check", action="store_true", help="Fail if docs/llms.txt is stale.")
    arguments = parser.parse_args(argv)
    target = root / OUTPUT
    try:
        expected = render(root)
    except (LlmsTxtError, OSError, yaml.YAMLError) as error:
        print(f"llms.txt: FAIL: {error}", file=sys.stderr)
        return 1
    if arguments.update:
        target.write_text(expected, encoding="utf-8")
        print(f"llms.txt: wrote {OUTPUT.as_posix()}, {expected.count(chr(10) + '- [')} pages")
        return 0
    current = target.read_text(encoding="utf-8") if target.is_file() else None
    if current != expected:
        print(
            f"llms.txt: {OUTPUT.as_posix()} is stale; "
            "run python tools/generate_llms_txt.py --update",
            file=sys.stderr,
        )
        return 1
    print(f"llms.txt: {OUTPUT.as_posix()} is current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
