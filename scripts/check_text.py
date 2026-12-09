"""Content rule for this repository: no emojis, no em or en dashes, no decorative unicode in
tracked text files. Allowed non-ASCII: the micro sign (U+00B5) and Greek mu (U+03BC) used in "us".

Usage: python scripts/check_text.py   (exits 1 and lists offenders)
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ALLOWED = {0x00B5, 0x03BC}
TEXT_EXT = re.compile(r"\.(md|py|pyi|json|toml|ya?ml|sh|ps1|txt|cfg|ini|typed)$", re.IGNORECASE)
SKIP = [re.compile(r"(^|/)uv\.lock$")]


def main() -> int:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    files = [
        f
        for f in out.splitlines()
        if f and TEXT_EXT.search(f) and not any(s.search(f) for s in SKIP) and Path(f).is_file()
    ]
    problems = 0
    for name in files:
        for i, line in enumerate(Path(name).read_text(encoding="utf-8").split("\n"), 1):
            bad = next((ch for ch in line if ord(ch) > 0x7E and ord(ch) not in ALLOWED), None)
            if bad is not None:
                problems += 1
                print(f"{name}:{i}: U+{ord(bad):04X} in: {line.strip()[:100]}")
    if problems:
        print(f"\n{problems} line(s) contain disallowed characters.", file=sys.stderr)
        return 1
    print(f"ok: {len(files)} files checked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
