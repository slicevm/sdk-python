# Releasing

The packages form two version groups that share a release line (major.minor, for example `0.16`),
the same model as the npm packages in [slicevm/sdk](https://github.com/slicevm/sdk/blob/main/RELEASING.md).
Publishing runs only in GitHub Actions, through PyPI trusted publishing with attestations.

| Group | Packages | Version |
| :--- | :--- | :--- |
| runtime | `slicevm-cli` | Always the runtime version printed by `slice --version` |
| libs | `slicevm`, `slicevm-mcp`, `slicevm-langchain`, `slicevm-openai-agents` | Their own patch version on the runtime's line |

So an SDK fix ships as libs `0.16.3` without a runtime release, and runtime `0.16.4` ships without
touching the libraries. The libraries depend on the runtime through a range: `slicevm[local]` and
`slicevm-mcp` on `slicevm-cli>=<runtime version when libs were last set>,<next minor>`, and the
integrations on `slicevm>=<libs version>,<next minor>`. The lower bound is the oldest runtime the
libraries were tested with; `ci` also tests the newest runtime release on the line.

## How the packages fit together

```text
packages/platforms.json           single manifest of targets (edit here; copy to packages/cli/src/slicevm_cli/)
        |
        | scripts/pypi/build_cli_wheels.py (release workflow)
        v
slicevm_cli-<v>-py3-none-<platform>.whl   one per target, binary at slicevm_cli/bin/, tag read from the binary
slicevm_cli-<v>-py3-none-any.whl          the fallback without a binary (explains the supported platforms)
packages/cli/                     binary_path(): SLICE_BINARY_PATH, else the bundled binary; the `slice` script
packages/sdk/                     depends on cryptography only; local mode runs `slice mcp`, cloud mode calls api.slicevm.com
packages/mcp/                     local: runs `slice mcp`; cloud (SLICE_API_KEY): stdio bridge to /mcp
packages/langchain/               LangChain tool on slicevm; langchain-core >=1,<2
packages/openai-agents/           OpenAI Agents SDK tool on slicevm; openai-agents >=0.27,<1
```

The binaries are not compiled here: they are the runtime's GitHub release assets (slicevm/slice,
tag `v<version>`), named by `asset` in `packages/platforms.json`.
`scripts/pypi/fetch_runtime_assets.sh` downloads each one and checks its SHA-256, its build
attestation (`gh attestation verify`, signed by slicevm/slice's `release.yml` at that tag) and, on
Linux, that it needs no glibc newer than `glibc` (2.35). `ci` uses the same checks, through
`download_runtime.sh`, for the binary it tests with.

To add a target the runtime releases: add it to `packages/platforms.json` (with its `asset`; and
the copy), add an entry to the `check` matrix in `.github/workflows/release.yml`, a runner in
`published-smoke.yml`, and its tag rule in `scripts/pypi/build_cli_wheels.py` if it is a new OS
or CPU. A new wheel of `slicevm-cli` needs no PyPI setup. linux-arm64-gnu
(`manylinux_2_35_aarch64`) and win32-arm64-msvc (`win_arm64`) were added with runtime 0.18.2.

## Release

The release workflow takes no version: it publishes the versions committed on `main` and skips
files already on PyPI. When `slicevm-cli`'s version is not on PyPI yet, it packs that runtime
release's binaries for every target; otherwise it packs no binaries and tests the libraries against
the published runtime release. So the version bump comes first, through a pull request.

**Libraries only** (a fix in the SDK, the MCP bridge, the integrations or their READMEs):

1. On a branch: `uv run python scripts/pypi/sync_versions.py libs 0.16.3 && uv lock`, then open the
   pull request. The command also sets the `slicevm-cli` range to `>=<current runtime version>`.
2. Merge once `ci` passes, then run the release (below).

**New runtime** (after the runtime is tagged and released, for example `v0.16.4`):

1. On a branch: `uv run python scripts/pypi/sync_versions.py runtime 0.16.4 && uv lock`. Add
   `sync_versions.py libs <version>` when the libraries change too or need the new runtime (that
   raises their range's lower bound). A new line (`0.17.0`) always needs both; the script says so.
   `ci` downloads the runtime release that matches the new version, so the local-mode tests run
   against it.
2. Merge once `ci` passes, then run the release.

**Running the release**

1. Actions, `release`, Run workflow on `main`. `version` checks the committed versions and that the
   runtime tag exists, and decides whether binaries are needed; `fetch` downloads and checks the
   runtime release assets; `check` runs each binary on a runner of its own platform (Ubuntu 22.04
   x64 and arm64, macOS arm64 and x64, Windows x64 and arm64: `--version` and a small
   `slice run`); `verify` packs the
   wheels, tests against the binary from the Linux wheel, installs everything in a clean
   environment and runs it, and checks the files. Only then does `publish` wait for approval of the
   `pypi` environment (Review deployments). Rejecting it ends the run with nothing published.
   `dry_run=true` stops after `verify`; use it to test workflow changes.
2. Run the `published-smoke` workflow with the runtime and libs versions: it installs from PyPI on
   Linux x64 and arm64, macOS arm64 and x64, Windows x64 and arm64 and runs `slice`, a
   `slicevm[local]` eval and the
   `slicevm-mcp` smoke test.

## MCP Registry

`slicevm-mcp` is listed in the MCP Registry (registry.modelcontextprotocol.io) next to the npm
package, in the one entry `io.github.slicevm/mcp`. That entry is `packages/mcp/server.json` in
[slicevm/sdk](https://github.com/slicevm/sdk) and is published from there; its PyPI package
version is set by hand. The registry accepts a PyPI version only when its description contains
`mcp-name: io.github.slicevm/mcp`, which the hidden comment at the top of
`packages/mcp/README.md` provides (a test keeps it there). 0.17.1 is the first version with it.

After a `slicevm-mcp` release, nothing has to change: the registry keeps listing the version
named in server.json. To list a newer one, set it in server.json in slicevm/sdk; it is
published with the next npm libs release.

## PyPI setup

- Each project has a trusted publisher: owner `slicevm`, repository `sdk-python`, workflow
  `release.yml`, environment `pypi`. No token is stored. Renaming `release.yml` or the environment
  breaks publishing until the publishers are updated.
- A new project starts with a **pending** trusted publisher (pypi.org, Your account, Publishing,
  Add a new pending publisher, GitHub, the values above); its first upload creates the project. No
  manual upload or token is needed. PyPI allows one pending publisher per configuration at a time,
  so several new projects are created in rounds: add the pending publisher for the first one, run
  the release (the upload stops at the next new project with `400 Bad Request`), add the next
  pending publisher, re-run the failed `publish` job (files already on PyPI are skipped), and so on.
  Files upload in name order, wheels before sdists.
- 0.16.2 (2026-12-09) was the first release: all five projects created in five rounds this way,
  every file with an attestation; `published-smoke` passed on Linux, macOS arm64, macOS x64 and
  Windows.
- To add a package later: one pending publisher with the values above, then a normal release.
- The `pypi` environment requires a maintainer's approval and only deploys from `main`.

## macOS signing

Binaries installed by pip are not quarantined by Gatekeeper, but signing is still recommended. The
binaries come from the runtime release, so `codesign` and `xcrun notarytool` belong in the
runtime's release workflow; the wheels then carry the signed binaries unchanged.
