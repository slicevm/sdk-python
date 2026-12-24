#!/usr/bin/env bash
# Downloads the runtime release assets of v<version> from slicevm/slice for the targets in
# packages/platforms.json (all of them, or the ones named) and checks each before use:
#
# - its SHA-256 against the release's .sha256 file;
# - its build provenance: `gh attestation verify` must find an attestation signed by the
#   runtime's release workflow for the tag v<version>;
# - for Linux, that the binary needs no glibc newer than platforms.json's `glibc`.
#
# Each binary is extracted to <dir>/<rust triple>/<binary file>, the layout
# build_cli_wheels.py reads. Nothing is compiled. Running each binary is left to a runner of
# its own platform (release.yml, `check`). Same checks as scripts/npm/fetch-runtime-assets.sh in
# slicevm/sdk. Needs GH_TOKEN for `gh`.
#
# Usage: bash scripts/pypi/fetch_runtime_assets.sh <version> <dir> [target...]
set -euo pipefail

version="$1"
dir="$2"
shift 2
root="$(cd "$(dirname "$0")/../.." && pwd)"
manifest="$root/packages/platforms.json"
# The first Python that runs (on Windows, `python3` can be the Microsoft Store stub).
py=""
for c in python3 python; do
  if command -v "$c" > /dev/null && "$c" -c "" 2> /dev/null; then py="$c"; break; fi
done
[ -n "$py" ] || { echo "fetch_runtime_assets.sh needs Python" >&2; exit 1; }
# tr: Python on Windows prints CRLF.
max_glibc="$("$py" -c 'import json, sys; print(json.load(open(sys.argv[1]))["glibc"])' "$manifest" | tr -d '\r')"
targets="$("$py" -c '
import json, sys
m = json.load(open(sys.argv[1]))
want = sys.argv[2:]
for w in want:
    if not any(t["target"] == w for t in m["targets"]):
        sys.exit(f"unknown target {w}")
for t in m["targets"]:
    if not want or t["target"] in want:
        print(t["target"], t["os"], t["rustTriple"], t["binaryFile"], t["asset"])
' "$manifest" "$@" | tr -d '\r')"

mkdir -p "$dir/.download"
dl="$(cd "$dir/.download" && pwd)"
while read -r target os triple binfile asset <&3; do
  echo "== $target: $asset (v$version)" >&2
  gh release download "v$version" -R slicevm/slice -D "$dl" -p "$asset" -p "$asset.sha256" --clobber >&2
  # The Windows assets' .sha256 files end lines with CRLF, so compare the hash itself.
  want="$(tr -d '\r' < "$dl/$asset.sha256" | awk '{print $1; exit}')"
  if command -v sha256sum > /dev/null; then got="$(sha256sum "$dl/$asset" | awk '{print $1}')"
  else got="$(shasum -a 256 "$dl/$asset" | awk '{print $1}')"; fi
  [ -n "$want" ] && [ "$got" = "$want" ] || { echo "$asset: SHA-256 $got does not match $want" >&2; exit 1; }
  echo "$asset: SHA-256 OK" >&2
  gh attestation verify "$dl/$asset" --repo slicevm/slice \
    --signer-workflow slicevm/slice/.github/workflows/release.yml \
    --source-ref "refs/tags/v$version" --format json > /dev/null \
    || { echo "$asset: no build attestation from slicevm/slice release.yml at v$version" >&2; exit 1; }
  echo "$asset: attestation verified (release.yml at v$version)" >&2
  out="$dir/$triple"
  rm -rf "$out"
  mkdir -p "$out"
  case "$asset" in
    # Not every Windows runner image has unzip; Python's zipfile always works.
    *.zip)
      if command -v unzip > /dev/null; then unzip -o -j -q "$dl/$asset" "$binfile" -d "$out"
      else "$py" -c 'import sys, zipfile; open(sys.argv[3], "wb").write(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]))' "$dl/$asset" "$binfile" "$out/$binfile"
      fi ;;
    *) tar -xzf "$dl/$asset" -C "$out" "$binfile" ;;
  esac
  bin="$out/$binfile"
  chmod 755 "$bin"
  [ -s "$bin" ] || { echo "$asset: no $binfile inside" >&2; exit 1; }
  if [ "$os" = linux ]; then
    need="$(grep -aoE 'GLIBC_[0-9]+\.[0-9]+(\.[0-9]+)?' "$bin" | sed 's/^GLIBC_//' | sort -uV | tail -1)"
    newest="$(printf '%s\n%s\n' "$need" "$max_glibc" | sort -V | tail -1)"
    [ -n "$need" ] && [ "$newest" = "$max_glibc" ] \
      || { echo "$asset: needs glibc ${need:-unknown}, newer than $max_glibc" >&2; exit 1; }
    echo "$asset: needs glibc $need (at most $max_glibc)" >&2
  fi
done 3<<< "$targets"
rm -rf "$dl"
