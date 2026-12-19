# Contributing

Thanks for helping improve the Slice Python packages. This guide covers what lives here, how to
build and test it, and how changes get merged.

## What lives here

| Path | Package | What it is |
| :--- | :--- | :--- |
| [`packages/sdk`](packages/sdk) | `slicevm` | Python client: local mode runs the `slice` binary, cloud mode calls `api.slicevm.com`. |
| [`packages/langchain`](packages/langchain) | `slicevm-langchain` | LangChain code execution tool (`SliceSandbox`) on `slicevm`. |
| [`packages/openai-agents`](packages/openai-agents) | `slicevm-openai-agents` | OpenAI Agents SDK code execution tool (`execute_code`) on `slicevm`. |
| [`packages/mcp`](packages/mcp) | `slicevm-mcp` | MCP server: local `slice mcp`, or a bridge to the hosted endpoint. |
| [`packages/cli`](packages/cli) | `slicevm-cli` | The `slice` command and the binary resolver; one wheel per platform. |
| [`scripts/pypi`](scripts/pypi) | | Version sync, platform wheels, runtime download. |

The runtime itself (the `slice` binary, the sandbox, fuel and memory metering) is in
[slicevm/slice](https://github.com/slicevm/slice); runtime bugs belong there. The npm packages
are in [slicevm/sdk](https://github.com/slicevm/sdk); keep behavior the same in both.

## Setup

You need [uv](https://docs.astral.sh/uv/). For the local-mode tests, also a `slice` binary: clone
the runtime next to this repository and build it, or point `SLICE_TEST_BINARY` at any binary (for
example one from a [runtime release](https://github.com/slicevm/slice/releases)).

```text
<root>/slice        https://github.com/slicevm/slice   (cargo build --release)
<root>/sdk-python   this repository
```

```sh
uv sync
uv run pytest                                   # local-mode tests skip without a binary
SLICE_TEST_BINARY=/path/to/slice uv run pytest
```

## Before you open a pull request

- `uv run pytest`, `uv run ruff check`, `uv run ruff format --check` and `uv run mypy` pass.
- `uv run python scripts/check_text.py` passes: text files are plain ASCII (the micro sign in
  "us" timings is allowed).
- `uv run python scripts/pypi/sync_versions.py --check` passes. Do not change package versions in a
  pull request; versions are set when a release is cut (see [RELEASING.md](RELEASING.md)).
- New behavior has a test, and user-facing changes update the package README.
- `slicevm` has one runtime dependency, `cryptography` (sealing secret values on the client). Adding another needs a very good reason.

For anything larger than a small fix, open an issue first so we can agree on the approach.

## How changes are merged

- `main` is protected. Every change goes through a pull request that needs CI to pass, all review
  conversations resolved and an approval from a code owner ([`.github/CODEOWNERS`](.github/CODEOWNERS)).
- Workflows from first-time and outside contributors run only after a maintainer approves them.
- Changes to `.github/`, `scripts/pypi/` or package manifests get extra scrutiny, because they
  affect what is published.
- Keep commits focused, with a short imperative subject line.

## Reporting security issues

Do not open a public issue. See [SECURITY.md](SECURITY.md).

## License

By contributing you agree that your contributions are licensed under the [MIT License](LICENSE).
