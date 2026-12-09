"""Sets and checks the versions of the two package groups.

Usage:
  python scripts/pypi/sync_versions.py runtime 0.16.3   slicevm-cli
  python scripts/pypi/sync_versions.py libs 0.16.4      slicevm, slicevm-mcp, slicevm-langchain, slicevm-openai-agents
  python scripts/pypi/sync_versions.py --check          exit 1 if the groups or their ranges disagree

Groups (as slicevm/sdk, see RELEASING.md):
  runtime  slicevm-cli. Always the runtime version printed by `slice --version`; releasing a new
           version builds the runtime tag v<version>.
  libs     The libraries. One version of their own, released without a runtime build.
Both groups share the release line (major.minor): a new runtime line needs a libs release on it.

Pinning rules:
  slicevm[local] and slicevm-mcp on slicevm-cli -> >=<runtime version when libs were set>,<next minor>
  slicevm-langchain and slicevm-openai-agents on slicevm (and slicevm[local]) -> >=<libs version>,<next minor>
  packages/cli/src/slicevm_cli/platforms.json is a copy of packages/platforms.json
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ROOT / "packages"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
RUNTIME = {"slicevm-cli": PACKAGES / "cli" / "pyproject.toml"}
LIBS = {
    "slicevm": PACKAGES / "sdk" / "pyproject.toml",
    "slicevm-mcp": PACKAGES / "mcp" / "pyproject.toml",
    "slicevm-langchain": PACKAGES / "langchain" / "pyproject.toml",
    "slicevm-openai-agents": PACKAGES / "openai-agents" / "pyproject.toml",
}
# (file, dependency name, group whose version is the lower bound)
RANGES = [
    (PACKAGES / "sdk" / "pyproject.toml", "slicevm-cli", "runtime"),
    (PACKAGES / "mcp" / "pyproject.toml", "slicevm-cli", "runtime"),
    (PACKAGES / "langchain" / "pyproject.toml", "slicevm", "libs"),
    (PACKAGES / "langchain" / "pyproject.toml", "slicevm[local]", "libs"),
    (PACKAGES / "openai-agents" / "pyproject.toml", "slicevm", "libs"),
    (PACKAGES / "openai-agents" / "pyproject.toml", "slicevm[local]", "libs"),
]
VERSION_RE = re.compile(r'(?m)^version = "([^"]+)"$')


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8"))


def version_of(path: Path) -> str:
    m = VERSION_RE.search(read(path))
    if not m:
        raise SystemExit(f"{path}: no version line")
    return m.group(1)


def parts(v: str) -> tuple[int, int, int]:
    m = SEMVER.match(v)
    if not m:
        raise SystemExit(f"not a plain x.y.z version: {v}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def line(v: str) -> str:
    major, minor, _ = parts(v)
    return f"{major}.{minor}"


def next_minor(v: str) -> str:
    major, minor, _ = parts(v)
    return f"{major}.{minor + 1}"


def range_re(dep: str) -> re.Pattern[str]:
    return re.compile(rf'"{re.escape(dep)}>=([0-9.]+),<([0-9.]+)"')


def set_version(path: Path, version: str) -> None:
    text = read(path)
    write(path, VERSION_RE.sub(f'version = "{version}"', text, count=1))


def set_range(path: Path, dep: str, floor: str) -> None:
    text = read(path)
    new, n = range_re(dep).subn(f'"{dep}>={floor},<{next_minor(floor)}"', text)
    if n == 0:
        raise SystemExit(f"{path}: no {dep}>=..,<.. requirement")
    write(path, new)


def check() -> list[str]:
    errors: list[str] = []
    runtime = version_of(RUNTIME["slicevm-cli"])
    libs_versions = {name: version_of(p) for name, p in LIBS.items()}
    for name, v in {"slicevm-cli": runtime, **libs_versions}.items():
        if not SEMVER.match(v):
            errors.append(f"{name}: {v} is not a plain x.y.z version")
    if errors:
        return errors
    if len(set(libs_versions.values())) != 1:
        errors.append(f"libs versions differ: {libs_versions}")
    libs = libs_versions["slicevm"]
    if line(runtime) != line(libs):
        errors.append(f"runtime {runtime} and libs {libs} are on different lines; release libs on {line(runtime)} too")
    for path, dep, group in RANGES:
        m = range_re(dep).search(read(path))
        if not m:
            errors.append(f"{path.relative_to(ROOT)}: missing {dep}>=x.y.z,<x.y requirement")
            continue
        floor, ceiling = m.group(1), m.group(2)
        if not SEMVER.match(floor) or ceiling != next_minor(floor):
            errors.append(f"{path.relative_to(ROOT)}: {dep}>={floor},<{ceiling} must be >=x.y.z,<x.(y+1)")
            continue
        target = runtime if group == "runtime" else libs
        if line(floor) != line(target) or parts(floor) > parts(target):
            errors.append(
                f"{path.relative_to(ROOT)}: {dep}>={floor} does not cover the current {group} version {target}"
            )
    if read(PACKAGES / "platforms.json") != read(PACKAGES / "cli" / "src" / "slicevm_cli" / "platforms.json"):
        errors.append("packages/cli/src/slicevm_cli/platforms.json differs from packages/platforms.json; copy it")
    return errors


def main(argv: list[str]) -> int:
    if argv == ["--check"]:
        errors = check()
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        if errors:
            return 1
        print(f"ok: runtime {version_of(RUNTIME['slicevm-cli'])}, libs {version_of(LIBS['slicevm'])}")
        return 0
    if len(argv) == 2 and argv[0] in ("runtime", "libs"):
        group, version = argv
        parts(version)
        runtime = version if group == "runtime" else version_of(RUNTIME["slicevm-cli"])
        if group == "runtime":
            set_version(RUNTIME["slicevm-cli"], version)
            libs = version_of(LIBS["slicevm"])
            if line(libs) != line(version):
                print(f"note: new line {line(version)}: run `libs {line(version)}.x` too", file=sys.stderr)
            print(f"runtime -> {version}")
            return 0
        for path in LIBS.values():
            set_version(path, version)
        for path, dep, grp in RANGES:
            set_range(path, dep, runtime if grp == "runtime" else version)
        print(f"libs -> {version} (slicevm-cli range >={runtime},<{next_minor(runtime)})")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
