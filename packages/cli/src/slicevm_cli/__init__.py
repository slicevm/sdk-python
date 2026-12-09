"""The Slice runtime binary for this platform.

Each platform wheel of ``slicevm-cli`` carries the ``slice`` binary under ``slicevm_cli/bin``.
On a platform without a prebuilt binary, pip installs the binary-less fallback wheel and
:func:`binary_path` explains what is supported.
"""

from __future__ import annotations

import json
import os
import platform
import sys
from importlib import resources
from pathlib import Path
from typing import Any

__all__ = ["SliceBinaryNotFoundError", "binary_path", "current_target", "detect_libc", "supported_targets"]


class SliceBinaryNotFoundError(RuntimeError):
    """No usable ``slice`` binary: unsupported platform, missing file or a bad ``SLICE_BINARY_PATH``."""


def _manifest() -> dict[str, Any]:
    data = resources.files(__name__).joinpath("platforms.json").read_text(encoding="utf-8")
    manifest: dict[str, Any] = json.loads(data)
    return manifest


def supported_targets() -> list[dict[str, str]]:
    """The targets with a prebuilt binary (``target``, ``os``, ``cpu``, optional ``libc``)."""
    return [dict(t) for t in _manifest()["targets"]]


def _host_os() -> str:
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform in ("win32", "cygwin"):
        return "win32"
    return sys.platform


def _host_cpu() -> str:
    machine = platform.machine().lower()
    return {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(machine, machine)


def detect_libc() -> str | None:
    """``"glibc"``, ``"musl"``, or None when not on Linux."""
    if _host_os() != "linux":
        return None
    name, _ = platform.libc_ver()
    if name == "glibc":
        return "glibc"
    try:
        ldd = Path("/usr/bin/ldd").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "musl"
    if "musl" in ldd:
        return "musl"
    if "GNU C Library" in ldd or "glibc" in ldd:
        return "glibc"
    return "musl"


def current_target() -> dict[str, str] | None:
    """The manifest entry for this host, or None."""
    host_os, cpu, libc = _host_os(), _host_cpu(), detect_libc()
    for t in supported_targets():
        if t["os"] == host_os and t["cpu"] == cpu and (not t.get("libc") or t["libc"] == libc):
            return t
    return None


def _describe_host() -> str:
    libc = detect_libc()
    return f"{_host_os()}-{_host_cpu()}{f' ({libc})' if libc else ''}"


def _unsupported(reason: str) -> SliceBinaryNotFoundError:
    rows = []
    for t in supported_targets():
        libc = f"/{t['libc']}" if t.get("libc") else ""
        rows.append(f"  - {t['target']:<18} {t['os']}/{t['cpu']}{libc}")
    lines = [f"slice: {reason}", "", f"Host: {_describe_host()}", "Supported platforms:", *rows, ""]
    if _host_os() == "linux" and detect_libc() == "musl":
        lines.append(
            "Alpine and other musl-based Linux distributions are not supported yet. "
            "Use a glibc base image (for example python:3.12-slim)."
        )
    lines += [
        "If your platform is listed, pip installed the fallback wheel: check that pip is recent",
        "(pip install -U pip) and reinstall with `pip install --force-reinstall slicevm-cli`.",
        "You can also point SLICE_BINARY_PATH at a slice binary you built yourself (cargo build --release).",
    ]
    return SliceBinaryNotFoundError("\n".join(lines))


def binary_path() -> Path:
    """Absolute path of the ``slice`` binary for this host.

    Honors ``SLICE_BINARY_PATH``. Raises :class:`SliceBinaryNotFoundError` with a multi-line
    explanation when no binary is available.
    """
    override = os.environ.get("SLICE_BINARY_PATH")
    if override:
        resolved = Path(override).resolve()
        if not resolved.is_file():
            raise SliceBinaryNotFoundError(f"slice: SLICE_BINARY_PATH points to a missing file: {resolved}")
        return resolved

    target = current_target()
    if target is None:
        raise _unsupported("no prebuilt binary for this platform.")
    bundled = Path(__file__).resolve().parent / "bin" / target["binaryFile"]
    if not bundled.is_file():
        raise _unsupported(f"this slicevm-cli install has no binary for {target['target']} ({bundled} is missing).")
    return bundled
