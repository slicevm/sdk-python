<div align="center">

# Slice for Python

**Give your AI a safe place to run code, and publish your own tools, in a minute.**
Run untrusted JavaScript and TypeScript from Python: on your machine for free, or on Slice Cloud
with a free account.

[![CI](https://github.com/slicevm/sdk-python/actions/workflows/ci.yml/badge.svg)](https://github.com/slicevm/sdk-python/actions/workflows/ci.yml)
[![slicevm](https://img.shields.io/pypi/v/slicevm?label=slicevm&color=3775a9)](https://pypi.org/project/slicevm/)
[![slicevm-cli](https://img.shields.io/pypi/v/slicevm-cli?label=slicevm-cli&color=3775a9)](https://pypi.org/project/slicevm-cli/)
[![slicevm-mcp](https://img.shields.io/pypi/v/slicevm-mcp?label=slicevm-mcp&color=3775a9)](https://pypi.org/project/slicevm-mcp/)
[![PyPI downloads](https://img.shields.io/pypi/dm/slicevm?label=downloads)](https://pypi.org/project/slicevm/)
[![PyPI attestations](https://img.shields.io/badge/pypi-attestations-2ea44f)](https://docs.pypi.org/attestations/)
[![Python](https://img.shields.io/pypi/pyversions/slicevm?color=3775a9)](https://pypi.org/project/slicevm/)
[![Typed](https://img.shields.io/badge/types-included-3178c6)](packages/sdk/src/slicevm/py.typed)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Slice Cloud](https://img.shields.io/badge/Slice%20Cloud-free%20plan-1a5ae0)](https://slicevm.com/pricing/)

[Website](https://slicevm.com) |
[Python docs](https://slicevm.com/docs/cloud/python/) |
[Playground](https://slicevm.com/playground/) |
[Pricing](https://slicevm.com/pricing/) |
[Runtime](https://github.com/slicevm/slice) |
[npm packages](https://github.com/slicevm/sdk)

</div>

---

Your agent writes code. Your customers upload formulas, plugins and transforms. Somebody has to
run that code, and it should not be your server, your network or your secrets.

[Slice](https://github.com/slicevm/slice) is a Rust microVM runtime for JavaScript and TypeScript.
Each run gets a fresh isolate that boots in **0.87 µs** (median, Linux, runtime 0.17), has no network
unless you grant it, cannot read your environment, and stops at a hard memory, CPU and time limit.
This repository holds the Python packages:

| Package | Use it for |
| :--- | :--- |
| [`slicevm`](packages/sdk) | Run untrusted code from your Python app. Zero dependencies, sync and asyncio. |
| [`slicevm-langchain`](packages/langchain) | A code execution tool for LangChain and LangGraph agents. |
| [`slicevm-openai-agents`](packages/openai-agents) | The same tool for the OpenAI Agents SDK. |
| [`slicevm-mcp`](packages/mcp) | Give Claude, Cursor or any MCP client a sandbox: `uvx slicevm-mcp`. |
| [`slicevm-cli`](packages/cli) | The `slice` command: deploy TypeScript functions and MCP servers to Slice Cloud, or run TypeScript locally. No Rust toolchain. |

## Why Slice

- **Safe by default.** No network, filesystem, subprocess or environment access unless you allow
  it. A refused call throws a catchable error with a stable code, and every attempt is reported.
- **Hard limits that hold.** A deterministic fuel budget, a heap cage and a wall-clock limit.
  Infinite loops, memory bombs and runaway regular expressions end as a clean `violation`.
- **Secrets cannot leak.** Name them in `audit_egress` and any outgoing request that contains one,
  raw or Base64 encoded, is stopped before it leaves.
- **Fast enough to call per request.** A fresh sandbox for every call, with no warm pool to manage
  and nothing left over between runs.
- **Same API, local or hosted.** Develop offline against the free local runtime, then set
  `SLICE_API_KEY` and the same code runs on Slice Cloud.

## Untrusted code, contained

What happens when the code misbehaves, the same locally and on Slice Cloud:

| The code does | You get |
| :--- | :--- |
| `while (true) {}` | `ok == False`, `violation == "CpuFuelExhausted: ..."`: stopped deterministically by the fuel budget |
| `"x".repeat(1e9)` | `MemoryCeilingExceeded`: the heap cage refuses it; your process is untouched |
| `await fetch("http://169.254.169.254/latest/meta-data/")` | A catchable `ERR_SLICE_NET_DENIED`: no network unless you allow a host, and metadata and private addresses stay blocked even then |
| `fetch("https://api.partner.com/?k=" + btoa(secret))` | `EgressDlpViolation`: even to a host you allowed, a secret named in `audit_egress` is caught raw or Base64 encoded |
| `/^(a+)+$/.test("a".repeat(32) + "b")` | `CpuFuelExhausted` or `WallClockExceeded`, whichever limit comes first |

Every refused attempt, including ones the code caught, is listed in `denied_capabilities`.

## Quick start for apps

```sh
pip install "slicevm[local]"   # the SDK plus the slice binary for local runs
pip install slicevm            # Slice Cloud only
```

```python
import json
import os

from slicevm import Slice

# A pricing rule written by a customer, run against one order
rule = "order.items.reduce((sum, i) => sum + i.price * i.qty, 0) * 1.2"
order = {"items": [{"price": 10, "qty": 3}]}

with Slice() as slice:  # Slice Cloud if SLICE_API_KEY is set, otherwise local
    res = slice.eval_sandbox(
        f"const order = {json.dumps(order)}; console.log('items:', order.items.length); {rule}",
        timeout_ms=1000,
        audit_egress=[os.environ.get("STRIPE_SECRET_KEY", "")],
    )
print(res.ok, res.result, res.stdout)  # True 36 ['items: 1']
```

Options, results, artifacts, errors and asyncio (`AsyncSlice`): [`slicevm`](packages/sdk) and the
[Python docs][slicevm-docs-cloud-python].

## For agents

```sh
pip install "slicevm-langchain[local]"       # LangChain and LangGraph (Python 3.11+)
pip install "slicevm-openai-agents[local]"   # OpenAI Agents SDK
```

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

For MCP clients (Claude Code, Claude Desktop, Cursor, Windsurf):

```sh
claude mcp add slice -- uvx slicevm-mcp
```

## Publish your own tools: four commands

Write a TypeScript function, and Slice Cloud serves it over HTTP and as a tool on your own hosted
MCP server. The free account takes one email, no card:

```sh
uv tool install slicevm-cli      # or: pip install slicevm-cli
slice init my-tools --template=cloud && cd my-tools
slice cloud signup               # opens the browser; already have an account? slice cloud login
slice cloud deploy
```

Then call it from Python like any deployed function:

```python
with Slice() as slice:  # SLICE_API_KEY with functions:invoke
    res = slice.functions.invoke("sales_chart", {"region": "emea", "amounts": [120, 240]})
```

Everything else (`slice.toml`, local testing, rollbacks, keys, CI):
[Slice Cloud from the CLI][slicevm-docs-cloud-cli].

## Local or Slice Cloud

| | Local (free) | [Slice Cloud](https://slicevm.com/pricing/) |
| :--- | :--- | :--- |
| Install | `pip install "slicevm[local]"` | `pip install slicevm` |
| Account | None | Free account from `slice cloud signup` or the [console][slicevm-console], no card |
| Where code runs | Your machine, through `slice mcp` | A fresh isolate on Slice servers |
| Sandbox, limits, egress audit | Yes | Yes |
| Deployed, versioned functions | No | Yes, callable over HTTP, from `functions.invoke` and as MCP tools |
| Kept artifacts, `.cas` bundles | No | Yes (`.cas` on paid plans) |

Slice Cloud has a **free plan with 25,000 runs a month**, no card required. Pro is $9.99 a month for
1,000,000 runs, Growth is $49.99 for 6,000,000 and Scale is $89.99 for 20,000,000. Details on
[Plans and limits][slicevm-docs-cloud-plans].

## Supported platforms

`slicevm-cli` ships one wheel per platform with the binary inside:

| Platform | Wheel |
| :--- | :--- |
| Linux x86_64 (glibc 2.35 or later) | `manylinux_2_35_x86_64` |
| Linux arm64 (glibc 2.35 or later) | `manylinux_2_35_aarch64` |
| macOS Apple Silicon | `macosx_11_0_arm64` |
| macOS Intel | `macosx_10_12_x86_64` |
| Windows x64 | `win_amd64` |
| Windows arm64 | `win_arm64` |

The binaries are the runtime's own release binaries, checked against their build attestations
before they are packed. On anything else (Alpine and other musl Linux) pip installs a fallback
wheel without a binary that explains the options, including `SLICE_BINARY_PATH`. Slice Cloud mode works
everywhere Python runs. `slicevm-cli` has the runtime's version; the libraries have their own patch
version on the same line ([RELEASING.md](RELEASING.md)). Every file is published from GitHub
Actions with a PyPI attestation.

## Documentation

- [Python SDK](https://slicevm.com/docs/cloud/python/) and the [HTTP API](https://slicevm.com/docs/cloud/api/)
- [Sandbox][slicevm-docs-cloud-sandbox]: options, limits and the security model
- [MCP for AI agents](https://slicevm.com/docs/cloud/mcp/) and [Functions](https://slicevm.com/docs/cloud/functions/)
- [Slice Cloud from the CLI](https://slicevm.com/docs/cloud/cli/)
- [Runtime handbook](https://slicevm.com/docs/general/) and [benchmarks](https://slicevm.com/docs/general/benchmarks-testing-and-docker-suite/)

Questions and bug reports: [open an issue](https://github.com/slicevm/sdk-python/issues). Problems in
the runtime itself belong in [slicevm/slice](https://github.com/slicevm/slice/issues).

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

[slicevm-console]: https://slicevm.com/console/
[slicevm-docs-cloud-cli]: https://slicevm.com/docs/cloud/cli/
[slicevm-docs-cloud-plans]: https://slicevm.com/docs/cloud/plans/
[slicevm-docs-cloud-python]: https://slicevm.com/docs/cloud/python/
[slicevm-docs-cloud-sandbox]: https://slicevm.com/docs/cloud/sandbox/
