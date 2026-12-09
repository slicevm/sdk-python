"""W3C ``Server-Timing`` header parsing."""

from __future__ import annotations

import math
import re

from .types import ServerTimingEntry

_TOKEN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")


def _split_outside_quotes(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quoted and i + 1 < len(text):
            current.append(ch + text[i + 1])
            i += 2
            continue
        if ch == '"':
            quoted = not quoted
        if ch == sep and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    parts.append("".join(current))
    return parts


def _unquote(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and v.startswith('"') and v.endswith('"'):
        return re.sub(r"\\(.)", r"\1", v[1:-1])
    return v


def parse_server_timing(header: str | None) -> list[ServerTimingEntry]:
    """Parses ``boot;dur=0.00099;desc="Cold Boot", total;dur=0.0312`` into entries.

    Malformed metrics are skipped; ``dur`` stays in milliseconds as sent.
    """
    if not header:
        return []
    entries: list[ServerTimingEntry] = []
    for metric in _split_outside_quotes(header, ","):
        raw_name, *params = _split_outside_quotes(metric, ";")
        name = raw_name.strip()
        if not name or not _TOKEN.match(name):
            continue
        dur: float | None = None
        desc: str | None = None
        for param in params:
            key, eq, value = param.partition("=")
            key = key.strip().lower()
            value = _unquote(value) if eq else ""
            # Per the spec only the first occurrence of each parameter counts.
            if key == "dur" and dur is None:
                try:
                    n = float(value)
                except ValueError:
                    continue
                if math.isfinite(n):
                    dur = n
            elif key == "desc" and desc is None:
                desc = value
        entries.append(ServerTimingEntry(name=name, dur=dur, desc=desc))
    return entries
