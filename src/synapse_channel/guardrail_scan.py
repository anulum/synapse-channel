# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — guardrail scan coordinates and isolated regex worker
"""Scan full text and matches that cross redaction markers."""

from __future__ import annotations

import json
import re
import sys
from bisect import bisect_right
from dataclasses import dataclass

Span = tuple[int, int]


@dataclass(frozen=True)
class ScanView:
    """One view of the text and the data to map findings back to the source."""

    text: str
    ignored: tuple[Span, ...] = ()
    joins: tuple[Span, ...] = ()

    def source_span(self, start: int, end: int) -> Span | None:
        """Keep full-text matches or matches crossing an omitted marker."""
        if self.joins:
            if start == end:
                return None
            left = start + self.joins[bisect_right(self.joins, (start, sys.maxsize)) - 1][1]
            last = end - 1
            right = end + self.joins[bisect_right(self.joins, (last, sys.maxsize)) - 1][1]
            return (left, right) if right - left > end - start else None
        if self.ignored:
            index = bisect_right(self.ignored, (start, sys.maxsize)) - 1
            if index >= 0:
                marker_end = self.ignored[index][1]
                if start < marker_end and end <= marker_end:
                    return None
        return start, end


def scan_views(
    text: str, markers: tuple[Span, ...], *, preserve_markers: bool
) -> tuple[ScanView, ...]:
    """Keep the original text, and inspect text joined across exact marker spans."""
    full = ScanView(text, ignored=markers if preserve_markers else ())
    if not markers:
        return (full,)
    parts: list[str] = []
    joins = [(0, 0)]
    previous = removed = 0
    for start, end in markers:
        parts.append(text[previous:start])
        removed += end - start
        joins.append((end - removed, removed))
        previous = end
    parts.append(text[previous:])
    return full, ScanView("".join(parts), joins=tuple(joins))


def _write_regex_result() -> None:
    """Exchange JSON with the parent process, returning only bounded integer spans."""
    pattern, text, markers, preserve, limit = json.load(sys.stdin)
    compiled = re.compile(pattern)
    marker_spans = tuple((start, end) for start, end in markers)
    spans: set[Span] = set()
    for view in scan_views(text, marker_spans, preserve_markers=preserve):
        for match in compiled.finditer(view.text):
            span = view.source_span(*match.span())
            if span is not None:
                spans.add(span)
                if len(spans) > limit:
                    json.dump(None, sys.stdout)
                    return
    json.dump(sorted(spans), sys.stdout)


if __name__ == "__main__":
    _write_regex_result()
