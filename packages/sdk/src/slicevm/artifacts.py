"""Helpers for ``result.artifacts``: the files a run wrote under /artifacts.

Results keep the bytes as Base64 in ``data``, so they serialize and compare the same in local and
cloud mode.
"""

from __future__ import annotations

import base64
from collections.abc import Iterable
from pathlib import Path

from .errors import SliceApiError
from .types import Artifact, EvalResult


def artifact_bytes(artifact: Artifact) -> bytes:
    """The artifact's bytes."""
    return base64.b64decode(artifact.data)


def artifact_text(artifact: Artifact) -> str:
    """The artifact's bytes decoded as UTF-8 (logs, CSV, JSON, SVG source)."""
    return artifact_bytes(artifact).decode("utf-8")


def _safe_name(name: str) -> bool:
    """Relative, no ``..``, no drive or device names, no backslashes or NUL."""
    if not name or name.startswith("/") or "\\" in name or ":" in name or "\0" in name:
        return False
    return all(seg not in ("", ".", "..") for seg in name.split("/"))


def save_artifacts(result: EvalResult | Iterable[Artifact], directory: str | Path) -> list[Path]:
    """Writes every artifact under ``directory``, keeping subdirectories, and returns the paths.

    Refuses a name that would escape ``directory`` (the runtime never produces one; this guards
    results that came from elsewhere). Raises :class:`SliceApiError` with code ``bad_request``.
    """
    root = Path(directory).resolve()
    items = result.artifacts if isinstance(result, EvalResult) else list(result)
    written: list[Path] = []
    for a in items:
        target = (root / a.name).resolve()
        if not _safe_name(a.name) or root not in target.parents:
            raise SliceApiError("bad_request", f"refusing to write artifact {a.name!r} outside {root}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(artifact_bytes(a))
        written.append(target)
    return written
