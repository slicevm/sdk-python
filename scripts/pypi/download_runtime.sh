#!/usr/bin/env bash
# Downloads the runtime release v<version> for this runner (Linux x64 or arm64, macOS arm64 or
# x64, Windows x64) from slicevm/slice with the checks of fetch_runtime_assets.sh (SHA-256, build
# attestation, glibc), checks its version, and prints the binary's path. Needs GH_TOKEN for `gh`.
#
# Usage: bash scripts/pypi/download_runtime.sh <version> <dir>
set -euo pipefail

version="$1"
dir="$2"
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) target=linux-x64-gnu; triple=x86_64-unknown-linux-gnu; exe=slice ;;
  Linux-aarch64) target=linux-arm64-gnu; triple=aarch64-unknown-linux-gnu; exe=slice ;;
  Darwin-arm64) target=darwin-arm64; triple=aarch64-apple-darwin; exe=slice ;;
  Darwin-x86_64) target=darwin-x64; triple=x86_64-apple-darwin; exe=slice ;;
  MINGW*|MSYS*|CYGWIN*) target=win32-x64-msvc; triple=x86_64-pc-windows-msvc; exe=slice.exe ;;
  *) echo "no runtime release for $(uname -s)-$(uname -m)" >&2; exit 1 ;;
esac

bash "$(dirname "$0")/fetch_runtime_assets.sh" "$version" "$dir" "$target"
bin="$(cd "$dir/$triple" && pwd)/$exe"
"$bin" --version | grep -q "v$version" || { echo "binary is not v$version" >&2; exit 1; }
echo "$bin"
