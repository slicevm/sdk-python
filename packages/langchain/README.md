# slicevm-langchain

A [LangChain](https://python.langchain.com) tool that lets a model run JavaScript or TypeScript in
a [Slice](https://slicevm.com) sandbox: locally through the slice binary, or on Slice Cloud. Works
with LangChain agents and LangGraph. Python 3.11 or later (langchain-core 1.x).

```sh
pip install "slicevm-langchain[local]"    # with the slice binary for local runs
pip install slicevm-langchain             # Slice Cloud only (set SLICE_API_KEY)
```

```python
from langchain.agents import create_agent
from slicevm_langchain import SliceSandbox

agent = create_agent(model, tools=[SliceSandbox()])
agent.invoke({"messages": [{"role": "user", "content": "What is the 50th Fibonacci number?"}]})
```

## Options

`SliceSandbox(client=None, api_key=None, base_url=None, local=None, name="execute_code",
description=None, images_to_model=False, max_output_chars=20_000, fuel=None, memory_kb=None,
timeout_ms=None, allow_net=None, audit_egress=None, deterministic_seed=None, artifacts=None,
secrets=None)`

- `client`: a `slicevm.Slice` to share between tools or close yourself. Without it the tool creates
  one on first use (Slice Cloud when an API key is given or `SLICE_API_KEY` is set, otherwise local
  mode), and `tool.close()` closes it.
- The sandbox options apply to every call (see `slicevm.Slice.eval_sandbox`).
- `secrets`: names of your account's [secrets](https://slicevm.com/docs/cloud/secrets/) the code may
  use as `process.env.NAME` (Slice Cloud, a key with `secrets:use`). Each is sent only to its own
  hosts, which must also be in `allow_net`. The code, and so the model, sees a stand-in, never the
  value; the default description names them.

## What the model gets

The tool uses `response_format="content_and_artifact"`. The model sees a JSON summary,
`{"ok", "result", "stdout"}` plus `error`, `exitCode`, `deniedCapabilities`, `files` and
`skippedFiles` when present, with stdout cut at `max_output_chars`. The ToolMessage `artifact` is
the full run (`slicevm.tool.ToolRun`, file bytes included) for your application.

With `images_to_model=True`, PNG, JPEG, GIF and WebP files the code writes under `/artifacts` are
also sent as image blocks; the model must accept images in tool results.

## License

MIT
