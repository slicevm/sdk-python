# slicevm-openai-agents

A tool for the [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/) that lets a
model run JavaScript or TypeScript in a [Slice](https://slicevm.com) sandbox: locally through the
slice binary, or on Slice Cloud.

```sh
pip install "slicevm-openai-agents[local]"   # with the slice binary for local runs
pip install slicevm-openai-agents            # Slice Cloud only (set SLICE_API_KEY)
```

```python
from agents import Agent, Runner
from slicevm_openai_agents import execute_code

agent = Agent(name="analyst", instructions="Use execute_code for any calculation.", tools=[execute_code()])
print(Runner.run_sync(agent, "What is the 50th Fibonacci number?").final_output)
```

## Options

`execute_code(client=None, api_key=None, base_url=None, local=None, name="execute_code",
description=None, images_to_model=True, max_output_chars=20_000, on_run=None, fuel=None,
memory_kb=None, timeout_ms=None, allow_net=None, audit_egress=None, deterministic_seed=None,
artifacts=None, secrets=None)` returns a `FunctionTool`.

- `client`: a `slicevm.Slice` to share or close yourself; without it one is created on first use
  (Slice Cloud when an API key is given or `SLICE_API_KEY` is set, otherwise local mode).
- `on_run`: called with the full run (`slicevm.tool.ToolRun`, file bytes included) after each call.
- The sandbox options apply to every call (see `slicevm.Slice.eval_sandbox`).
- `secrets`: names of your account's [secrets](https://slicevm.com/docs/cloud/secrets/) the code may
  use as `process.env.NAME` (Slice Cloud, a key with `secrets:use`). Each is sent only to its own
  hosts, which must also be in `allow_net`. The code, and so the model, sees a stand-in, never the
  value; the default description names them.

## What the model gets

A JSON summary, `{"ok", "result", "stdout"}` plus `error`, `exitCode`, `deniedCapabilities`,
`files` and `skippedFiles` when present, with stdout cut at `max_output_chars`. Image files the
code writes under `/artifacts` are also returned as images (`images_to_model=False` turns that off).

## License

MIT
