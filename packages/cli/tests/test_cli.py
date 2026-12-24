from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import slicevm_cli
from slicevm_cli import SliceBinaryNotFoundError, binary_path, supported_targets
from slicevm_cli._main import main

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "pypi"))
import build_cli_wheels


def test_manifest_lists_the_six_targets_and_matches_the_package_copy() -> None:
    assert [t["target"] for t in supported_targets()] == [
        "linux-x64-gnu",
        "linux-arm64-gnu",
        "darwin-arm64",
        "darwin-x64",
        "win32-x64-msvc",
        "win32-arm64-msvc",
    ]
    assert all(t["asset"].startswith("slice-") for t in supported_targets())
    root = json.loads((ROOT / "packages" / "platforms.json").read_text())
    assert root["targets"] == supported_targets()


def test_slice_binary_path_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "slice"
    fake.write_text("x")
    monkeypatch.setenv("SLICE_BINARY_PATH", str(fake))
    assert binary_path() == fake.resolve()
    monkeypatch.setenv("SLICE_BINARY_PATH", str(tmp_path / "missing"))
    with pytest.raises(SliceBinaryNotFoundError, match="missing file"):
        binary_path()


def test_without_a_bundled_binary_the_error_lists_the_platforms(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("SLICE_BINARY_PATH", raising=False)
    monkeypatch.setattr(slicevm_cli, "__file__", str(tmp_path / "__init__.py"))
    with pytest.raises(SliceBinaryNotFoundError) as err:
        binary_path()
    text = str(err.value)
    assert "Supported platforms:" in text
    assert "linux-x64-gnu" in text and "win32-x64-msvc" in text
    assert "SLICE_BINARY_PATH" in text


def test_unsupported_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SLICE_BINARY_PATH", raising=False)
    monkeypatch.setattr(slicevm_cli, "_host_cpu", lambda: "riscv64")
    with pytest.raises(SliceBinaryNotFoundError, match="no prebuilt binary for this platform"):
        binary_path()


def test_the_slice_command_forwards_arguments_and_the_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "fake.py"
    script.write_text("import sys\nprint(' '.join(sys.argv[1:]))\nsys.exit(7)\n")
    if os.name == "nt":
        launcher = tmp_path / "slice.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        launcher = tmp_path / "slice"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(0o755)
    env = {**os.environ, "SLICE_BINARY_PATH": str(launcher)}
    out = subprocess.run(
        [sys.executable, "-m", "slicevm_cli", "run", "a b.ts"], env=env, capture_output=True, text=True
    )
    assert out.returncode == 7
    assert "run" in out.stdout and "a b.ts" in out.stdout.replace('"', "")


def test_main_reports_a_missing_binary(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("SLICE_BINARY_PATH", "/definitely/missing/slice")
    assert main(["--version"]) == 1
    assert "missing file" in capsys.readouterr().err


# ---------------------------------------------------------------------------------------------
# build_cli_wheels.py
# ---------------------------------------------------------------------------------------------


def fake_elf(glibc: list[str], machine: int = 62) -> bytes:
    """A minimal ELF64 with a .dynstr and a .gnu.version_r naming ``glibc`` versions."""
    strtab = b"\0libc.so.6\0" + b"".join(v.encode() + b"\0" for v in glibc)
    names = [strtab.index(v.encode()) for v in glibc]
    aux = b""
    for i, off in enumerate(names):
        nxt = 16 if i < len(names) - 1 else 0
        aux += struct.pack("<IHHII", 0, 0, 0, off, nxt)
    verneed = struct.pack("<HHIII", 1, len(names), 1, 16, 0) + aux
    data_off = 64
    str_off = data_off
    vn_off = str_off + len(strtab)
    sh_off = vn_off + len(verneed)
    header = bytearray(64)
    header[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", header, 18, machine)
    struct.pack_into("<Q", header, 0x28, sh_off)
    struct.pack_into("<HH", header, 0x3A, 64, 3)
    null = bytes(64)
    sh_str = struct.pack("<IIQQQQIIQQ", 0, 3, 0, 0, str_off, len(strtab), 0, 0, 1, 0)
    sh_vn = struct.pack("<IIQQQQIIQQ", 0, 0x6FFFFFFE, 0, 0, vn_off, len(verneed), 1, 1, 4, 0)
    return bytes(header) + strtab + verneed + null + sh_str + sh_vn


def fake_macho(cpu: int, minos: tuple[int, int]) -> bytes:
    lc = struct.pack("<IIIIII", 0x32, 24, 1, (minos[0] << 16) | (minos[1] << 8), 0, 0)
    return struct.pack("<IiiIIIII", 0xFEEDFACF, cpu, 0, 2, 1, len(lc), 0, 0) + lc


def fake_pe(machine: int = 0x8664) -> bytes:
    data = bytearray(0x80)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x40)
    data[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<H", data, 0x44, machine)
    return bytes(data)


def test_platform_tags_come_from_the_binaries() -> None:
    targets = {t["target"]: t for t in supported_targets()}
    assert (
        build_cli_wheels.platform_tag(targets["linux-x64-gnu"], fake_elf(["GLIBC_2.17", "GLIBC_2.35", "GLIBC_2.2.5"]))
        == "manylinux_2_35_x86_64"
    )
    assert (
        build_cli_wheels.platform_tag(targets["darwin-arm64"], fake_macho(0x0100000C, (11, 0))) == "macosx_11_0_arm64"
    )
    assert (
        build_cli_wheels.platform_tag(targets["darwin-arm64"], fake_macho(0x0100000C, (11, 3))) == "macosx_12_0_arm64"
    )
    assert (
        build_cli_wheels.platform_tag(targets["darwin-x64"], fake_macho(0x01000007, (10, 12))) == "macosx_10_12_x86_64"
    )
    assert build_cli_wheels.platform_tag(targets["win32-x64-msvc"], fake_pe()) == "win_amd64"
    assert (
        build_cli_wheels.platform_tag(targets["linux-arm64-gnu"], fake_elf(["GLIBC_2.17", "GLIBC_2.35"], 183))
        == "manylinux_2_35_aarch64"
    )
    assert build_cli_wheels.platform_tag(targets["win32-arm64-msvc"], fake_pe(0xAA64)) == "win_arm64"
    with pytest.raises(ValueError, match="not arm64"):
        build_cli_wheels.platform_tag(targets["linux-arm64-gnu"], fake_elf(["GLIBC_2.35"]))
    with pytest.raises(ValueError, match="not x86_64"):
        build_cli_wheels.platform_tag(targets["linux-x64-gnu"], fake_elf(["GLIBC_2.35"], 183))
    with pytest.raises(ValueError, match="not arm64"):
        build_cli_wheels.platform_tag(targets["win32-arm64-msvc"], fake_pe())
    with pytest.raises(ValueError, match="not x86_64"):
        build_cli_wheels.platform_tag(targets["win32-x64-msvc"], fake_pe(0xAA64))
    with pytest.raises(ValueError, match="not arm64"):
        build_cli_wheels.platform_tag(targets["darwin-arm64"], fake_macho(0x01000007, (11, 0)))
    with pytest.raises(ValueError, match="no GLIBC"):
        build_cli_wheels.platform_tag(targets["linux-x64-gnu"], fake_elf(["FOO_1"]))


def make_base_wheel(tmp_path: Path) -> Path:
    base = tmp_path / "slicevm_cli-0.16.2-py3-none-any.whl"
    with zipfile.ZipFile(base, "w") as z:
        z.writestr("slicevm_cli/__init__.py", "x = 1\n")
        z.writestr(
            "slicevm_cli-0.16.2.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        )
        z.writestr("slicevm_cli-0.16.2.dist-info/METADATA", "Name: slicevm-cli\n")
        z.writestr("slicevm_cli-0.16.2.dist-info/RECORD", "")
    return base


def test_wheels_carry_the_binary_at_0755_with_a_valid_record(tmp_path: Path) -> None:
    base = make_base_wheel(tmp_path)
    src = tmp_path / "dist-bin"
    (src / "x86_64-unknown-linux-gnu").mkdir(parents=True)
    (src / "x86_64-unknown-linux-gnu" / "slice").write_bytes(fake_elf(["GLIBC_2.35"]))
    (src / "x86_64-pc-windows-msvc").mkdir()
    (src / "x86_64-pc-windows-msvc" / "slice.exe").write_bytes(fake_pe())
    out = tmp_path / "out"
    assert build_cli_wheels.main(["--base", str(base), "--from", str(src), "--out", str(out)]) == 0
    assert build_cli_wheels.main(["--base", str(base), "--from", str(src), "--out", str(out), "--strict"]) == 1
    names = sorted(p.name for p in out.iterdir())
    assert names == [
        "slicevm_cli-0.16.2-py3-none-manylinux_2_35_x86_64.whl",
        "slicevm_cli-0.16.2-py3-none-win_amd64.whl",
    ]
    with zipfile.ZipFile(out / names[0]) as z:
        info = z.getinfo("slicevm_cli/bin/slice")
        assert (info.external_attr >> 16) & 0o777 == 0o755
        wheel = z.read("slicevm_cli-0.16.2.dist-info/WHEEL").decode()
        assert "Root-Is-Purelib: false" in wheel and "Tag: py3-none-manylinux_2_35_x86_64" in wheel
        record = z.read("slicevm_cli-0.16.2.dist-info/RECORD").decode().splitlines()
        for row in record:
            path, digest, size = row.split(",")
            if not digest:
                continue
            data = z.read(path)
            want = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            assert (digest, int(size)) == (want, len(data)), path
        assert set(z.namelist()) == {row.split(",")[0] for row in record}
