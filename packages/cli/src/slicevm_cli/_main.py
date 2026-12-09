"""The ``slice`` console script: runs the native binary with this process's arguments and stdio."""

from __future__ import annotations

import os
import signal
import subprocess
import sys

from . import SliceBinaryNotFoundError, binary_path


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        binary = str(binary_path())
    except SliceBinaryNotFoundError as err:
        sys.stderr.write(f"{err}\n")
        return 1

    if os.name == "posix":
        # Replace this process: signals, exit code and stdio are the binary's own.
        try:
            os.execv(binary, [binary, *args])  # noqa: S606
        except OSError as err:
            sys.stderr.write(f"slice: failed to start {binary}: {err}\n")
            return 1

    # Windows has no exec: run a child with the same console. Ctrl+C reaches it through the
    # console, so this process only waits for it.
    try:
        child = subprocess.Popen([binary, *args])
    except OSError as err:
        sys.stderr.write(f"slice: failed to start {binary}: {err}\n")
        return 1
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return child.wait()
    finally:
        signal.signal(signal.SIGINT, previous)


def _entry() -> None:  # pragma: no cover - console script wrapper
    sys.exit(main())


if __name__ == "__main__":  # pragma: no cover
    _entry()
