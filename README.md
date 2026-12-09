<div align="center">

# Slice for Python

**Give your AI a safe place to run code.** Run untrusted JavaScript and TypeScript from Python:
on your machine for free, or on Slice Cloud with a free account.

[![CI](https://github.com/slicevm/sdk-python/actions/workflows/ci.yml/badge.svg)](https://github.com/slicevm/sdk-python/actions/workflows/ci.yml)
[![slicevm](https://img.shields.io/pypi/v/slicevm?label=slicevm&color=3775a9)](https://pypi.org/project/slicevm/)
[![slicevm-cli](https://img.shields.io/pypi/v/slicevm-cli?label=slicevm-cli&color=3775a9)](https://pypi.org/project/slicevm-cli/)
[![Python](https://img.shields.io/badge/python-%3E%3D3.10-3775a9)](https://www.python.org)
[![Typed](https://img.shields.io/badge/types-included-3178c6)](packages/sdk/src/slicevm/py.typed)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Website](https://slicevm.com) |
[Docs](https://slicevm.com/docs/cloud/) |
[Playground](https://slicevm.com/playground/) |
[Pricing](https://slicevm.com/pricing/) |
[Runtime](https://github.com/slicevm/slice) |
[npm packages](https://github.com/slicevm/sdk)

</div>

---

Your agent writes code. Your customers upload formulas, plugins and transforms. Somebody has to
run that code, and it should not be your server, your network or your secrets.

[Slice](https://github.com/slicevm/slice) is a Rust microVM runtime for JavaScript and TypeScript.
Each run gets a fresh isolate that boots in microseconds, has no network unless you grant it,
cannot read your environment, and stops at a hard memory, CPU and time limit. This repository
holds the Python packages:

| Package | Use it for |
| :--- | :--- |
| [`slicevm`](packages/sdk) | Run untrusted code from your Python app. Zero dependencies, sync and asyncio. |
| [`slicevm-langchain`](packages/langchain) | A code execution tool for LangChain and LangGraph agents. |
| [`slicevm-openai-agents`](packages/openai-agents) | A code execution tool for the OpenAI Agents SDK. |
| [`slicevm-mcp`](packages/mcp) | Give Claude, Cursor or any MCP client a sandbox, started with `uvx slicevm-mcp`. |
| [`slicevm-cli`](packages/cli) | The `slice` runtime binary as a wheel: no Rust toolchain needed. |

## Quick start

```sh
pip install "slicevm[local]"     # the SDK plus the slice binary for local runs
```

```python
from slicevm import Slice

with Slice() as slice:  # Slice Cloud when SLICE_API_KEY is set, else local
    res = slice.eval_sandbox("const xs: number[] = [10, 20, 30]; xs.reduce((a, b) => a + b, 0)")
    print(res.ok, res.result)  # True 60
```

Cloud only? `pip install slicevm` (no binary) and set `SLICE_API_KEY`; make a key at
[slicevm.com/console](https://slicevm.com/console/), free with no card.

### For agents

```python
from langchain.agents import create_agent
from slicevm_langchain import SliceSandbox

agent = create_agent(model, tools=[SliceSandbox()])  # any chat model with tool calling
```

```python
from agents import Agent, Runner
from slicevm_openai_agents import execute_code

agent = Agent(name="analyst", tools=[execute_code()])
print(Runner.run_sync(agent, "What is the 50th Fibonacci number?").final_output)
```

### For MCP clients

```sh
claude mcp add slice -- uvx slicevm-mcp
```

## Local or Slice Cloud

| | Local | Slice Cloud |
| :--- | :--- | :--- |
| Install | `pip install "slicevm[local]"` | `pip install slicevm` |
| Account | None | Free account, API key |
| Runs on | Your machine, through `slice mcp` | `api.slicevm.com` |
| Limits | What you pass (defaults match the hosted API) | Your plan's |
| Extras | | Deployed functions, kept artifacts, `.cas` bundles |

The same code runs in both: results, errors and violation names are the same shape.

## Supported platforms

`slicevm-cli` ships one wheel per platform with the binary inside:

| Platform | Wheel |
| :--- | :--- |
| Linux x86_64 (glibc) | `manylinux_2_<glibc>_x86_64`, the newest glibc the binary needs |
| macOS Apple Silicon | `macosx_11_0_arm64` |
| macOS Intel | `macosx_10_12_x86_64` |
| Windows x64 | `win_amd64` |

On anything else (Alpine and other musl Linux, Linux arm64) pip installs a fallback wheel without
a binary; `slicevm_cli.binary_path()` then explains the options, including `SLICE_BINARY_PATH`.
Slice Cloud mode works everywhere Python runs.

## Documentation

- [Python SDK on slicevm.com](https://slicevm.com/docs/cloud/sdk/)
- [HTTP API reference](https://slicevm.com/docs/cloud/api/)
- [MCP for AI agents](https://slicevm.com/docs/cloud/mcp/)
- [The runtime](https://github.com/slicevm/slice) and its security model

## Development

```sh
uv sync
uv run pytest                                    # local-mode tests skip without a binary
SLICE_TEST_BINARY=/path/to/slice uv run pytest
uv run ruff check && uv run ruff format --check && uv run mypy
uv run python scripts/check_text.py
uv run python scripts/pypi/sync_versions.py --check
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [RELEASING.md](RELEASING.md).

## License

[MIT](LICENSE)
