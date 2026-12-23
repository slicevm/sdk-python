"""Packs the ``slice`` binaries into platform wheels of slicevm-cli.

Usage:
  uv build --wheel packages/cli -o dist                  # the binary-less py3-none-any wheel
  python scripts/pypi/build_cli_wheels.py --base dist/slicevm_cli-0.16.2-py3-none-any.whl \\
      --from dist-bin --out dist [--strict]

``--from`` holds one directory per Rust triple with the binary inside
(``dist-bin/x86_64-unknown-linux-gnu/slice``), as scripts/pypi/fetch_runtime_assets.sh lays out
the runtime release binaries. Each target in packages/platforms.json becomes one wheel, its
platform tag read from the binary:

- Linux: ``manylinux_2_<N>_<x86_64|aarch64>`` where 2.N is the newest GLIBC version the binary
  needs (from its ELF version-needs table), so pip never installs it on an older glibc.
- macOS: ``macosx_<major>_<minor>_<arch>`` from the binary's LC_BUILD_VERSION minimum.
- Windows: ``win_amd64`` or ``win_arm64``.

The binary is stored at mode 0755 and its CPU is checked against the target. The base wheel is
kept as the fallback for platforms without a binary. ``--strict`` fails when a target's binary is
missing.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ZIP_DATE = (2026, 1, 1, 0, 0, 0)


# ---------------------------------------------------------------------------------------------
# Platform tags from the binaries
# ---------------------------------------------------------------------------------------------


ELF_MACHINES = {62: "x86_64", 183: "arm64"}  # EM_X86_64, EM_AARCH64
PE_MACHINES = {0x8664: "x86_64", 0xAA64: "arm64"}  # IMAGE_FILE_MACHINE_AMD64, _ARM64
MANYLINUX_ARCH = {"x86_64": "x86_64", "arm64": "aarch64"}
WINDOWS_TAG = {"x86_64": "win_amd64", "arm64": "win_arm64"}


def elf_glibc(data: bytes, want_cpu: str = "x86_64") -> tuple[int, int]:
    """Newest ``GLIBC_x.y`` in an ELF64 little-endian binary's version-needs section."""
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError("not an ELF64 little-endian binary")
    machine = struct.unpack_from("<H", data, 18)[0]
    if ELF_MACHINES.get(machine) != want_cpu:
        raise ValueError(f"ELF machine {machine} is not {want_cpu}")
    shoff = struct.unpack_from("<Q", data, 0x28)[0]
    shentsize, shnum = struct.unpack_from("<HH", data, 0x3A)
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * shentsize) for i in range(shnum)]
    best = (2, 0)
    found = False
    for _name, sh_type, _f, _a, offset, _size, link, info, _al, _es in sections:
        if sh_type != 0x6FFFFFFE:  # SHT_GNU_verneed
            continue
        strtab = sections[link][4]
        pos = offset
        for _ in range(info):
            _ver, cnt, _file, aux, nxt = struct.unpack_from("<HHIII", data, pos)
            apos = pos + aux
            for _ in range(cnt):
                _hash, _flags, _other, name_off, anext = struct.unpack_from("<IHHII", data, apos)
                end = data.index(b"\0", strtab + name_off)
                name = data[strtab + name_off : end].decode("ascii", "replace")
                m = re.fullmatch(r"GLIBC_(\d+)\.(\d+)(?:\.\d+)?", name)
                if m:
                    found = True
                    best = max(best, (int(m.group(1)), int(m.group(2))))
                apos += anext
            pos += nxt
    if not found:
        raise ValueError("no GLIBC version needs found; is this a static or musl binary?")
    return best


def macho_min(data: bytes, want_cpu: str) -> tuple[int, int]:
    """Minimum macOS version of a thin Mach-O 64-bit binary (LC_BUILD_VERSION or LC_VERSION_MIN_MACOSX)."""
    magic = struct.unpack_from("<I", data, 0)[0]
    if magic != 0xFEEDFACF:
        raise ValueError("not a thin Mach-O 64-bit little-endian binary")
    cputype, _sub, _ft, ncmds, _size, _flags, _res = struct.unpack_from("<iiIIIII", data, 4)
    cpu = {0x0100000C: "arm64", 0x01000007: "x86_64"}.get(cputype & 0xFFFFFFFF)
    if cpu != want_cpu:
        raise ValueError(f"Mach-O CPU {cpu} is not {want_cpu}")
    pos = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, pos)
        if cmd == 0x32:  # LC_BUILD_VERSION: platform, minos, sdk, ntools
            minos = struct.unpack_from("<I", data, pos + 12)[0]
            return minos >> 16, (minos >> 8) & 0xFF
        if cmd == 0x24:  # LC_VERSION_MIN_MACOSX: version, sdk
            version = struct.unpack_from("<I", data, pos + 8)[0]
            return version >> 16, (version >> 8) & 0xFF
        pos += cmdsize
    raise ValueError("no minimum macOS version load command")


def pe_check(data: bytes, want_cpu: str = "x86_64") -> None:
    if data[:2] != b"MZ":
        raise ValueError("not a PE binary")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe : pe + 4] != b"PE\0\0":
        raise ValueError("not a PE binary")
    if PE_MACHINES.get(struct.unpack_from("<H", data, pe + 4)[0]) != want_cpu:
        raise ValueError(f"PE machine is not {want_cpu}")


def platform_tag(target: dict[str, str], data: bytes) -> str:
    if target["os"] == "linux":
        major, minor = elf_glibc(data, target["cpu"])
        return f"manylinux_{major}_{minor}_{MANYLINUX_ARCH[target['cpu']]}"
    if target["os"] == "darwin":
        major, minor = macho_min(data, target["cpu"])
        if major >= 11:
            # pip lists macOS 11 and later as <major>_0 only: round a minor version up.
            major, minor = (major + 1, 0) if minor else (major, 0)
        return f"macosx_{major}_{minor}_{target['cpu']}"
    if target["os"] == "win32":
        pe_check(data, target["cpu"])
        return WINDOWS_TAG[target["cpu"]]
    raise ValueError(f"unknown os {target['os']}")


# ---------------------------------------------------------------------------------------------
# Wheel rewriting
# ---------------------------------------------------------------------------------------------


def record_hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")


def build_platform_wheel(base: Path, out_dir: Path, binary: bytes, binary_file: str, tag: str) -> Path:
    m = re.fullmatch(r"(slicevm_cli)-([^-]+)-py3-none-any\.whl", base.name)
    if not m:
        raise ValueError(f"{base.name} is not a slicevm_cli py3-none-any wheel")
    name, version = m.group(1), m.group(2)
    dist_info = f"{name}-{version}.dist-info"
    target = out_dir / f"{name}-{version}-py3-none-{tag}.whl"
    entries: list[tuple[zipfile.ZipInfo, bytes]] = []
    with zipfile.ZipFile(base) as src:
        for info in src.infolist():
            if info.filename == f"{dist_info}/RECORD" or info.filename.startswith(f"{name}/bin/"):
                continue
            data = src.read(info.filename)
            if info.filename == f"{dist_info}/WHEEL":
                text = data.decode("utf-8")
                text = text.replace("Root-Is-Purelib: true", "Root-Is-Purelib: false")
                text = re.sub(r"(?m)^Tag: .*$", f"Tag: py3-none-{tag}", text)
                data = text.encode("utf-8")
            entries.append((info, data))
    bin_info = zipfile.ZipInfo(f"{name}/bin/{binary_file}", ZIP_DATE)
    bin_info.external_attr = (0o100755 & 0xFFFF) << 16
    bin_info.compress_type = zipfile.ZIP_DEFLATED
    entries.append((bin_info, binary))

    record = [f"{info.filename},{record_hash(data)},{len(data)}" for info, data in entries]
    record.append(f"{dist_info}/RECORD,,")
    record_info = zipfile.ZipInfo(f"{dist_info}/RECORD", ZIP_DATE)
    record_info.external_attr = (0o100644 & 0xFFFF) << 16
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as dst:
        for info, data in entries:
            info.compress_type = zipfile.ZIP_DEFLATED
            dst.writestr(info, data)
        dst.writestr(record_info, ("\n".join(record) + "\n").encode("utf-8"), zipfile.ZIP_DEFLATED)
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, type=Path, help="the py3-none-any slicevm_cli wheel")
    ap.add_argument("--from", dest="src", required=True, type=Path, help="directory with <rust triple>/<binary>")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--strict", action="store_true", help="fail when a target has no binary")
    args = ap.parse_args(argv)

    manifest = json.loads((ROOT / "packages" / "platforms.json").read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    built = 0
    for t in manifest["targets"]:
        path = args.src / t["rustTriple"] / t["binaryFile"]
        if not path.is_file():
            msg = f"no binary for {t['target']} at {path}"
            if args.strict:
                print(f"error: {msg}", file=sys.stderr)
                return 1
            print(f"skip: {msg}")
            continue
        data = path.read_bytes()
        tag = platform_tag(t, data)
        wheel = build_platform_wheel(args.base, args.out, data, t["binaryFile"], tag)
        print(f"{t['target']}: {wheel.name}")
        built += 1
    print(f"{built} platform wheel(s); fallback {args.base.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
