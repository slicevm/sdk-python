#!/usr/bin/env bash
# Downloads the runtime release v<version> for this runner (Linux x64, macOS arm64 or x64,
# Windows x64) from slicevm/slice, checks its SHA-256 and version, and prints the binary's path.
# Needs GH_TOKEN for `gh`.
#
# Usage: bash scripts/pypi/download_runtime.sh <version> <dir>
set -euo pipefail

version="$1"
dir="$2"
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) asset=slice-linux-x86_64.tar.gz; exe=slice ;;
  Darwin-arm64) asset=slice-macos-aarch64.tar.gz; exe=slice ;;
  Darwin-x86_64) asset=slice-macos-x86_64.tar.gz; exe=slice ;;
  MINGW*|MSYS*|CYGWIN*) asset=slice-windows-x86_64.zip; exe=slice.exe ;;
  *) echo "no runtime release for $(uname -s)-$(uname -m)" >&2; exit 1 ;;
esac

mkdir -p "$dir"
cd "$dir"
gh release download "v$version" -R slicevm/slice -p "$asset" -p "$asset.sha256" --clobber >&2
# The Windows checksum file has CRLF line endings; drop the CR so the file name matches.
tr -d '\r' < "$asset.sha256" > "$asset.sha256.lf"
if command -v sha256sum > /dev/null; then sha256sum -c "$asset.sha256.lf" >&2; else shasum -a 256 -c "$asset.sha256.lf" >&2; fi
case "$asset" in
  # Not every Windows runner image has unzip; Python's zipfile always works.
  *.zip)
    if command -v unzip > /dev/null; then unzip -oq "$asset"
    elif command -v python3 > /dev/null; then python3 -m zipfile -e "$asset" .
    else python -m zipfile -e "$asset" .
    fi ;;
  *) tar -xzf "$asset" ;;
esac
bin="$(find "$PWD" -type f -name "$exe" | head -1)"
chmod +x "$bin"
"$bin" --version | grep -q "v$version" || { echo "binary is not v$version" >&2; exit 1; }
echo "$bin"
