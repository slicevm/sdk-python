"""OpenAI Agents SDK tool for Slice: let a model run JavaScript or TypeScript in a Slice sandbox,
locally through the slice binary or on Slice Cloud.

    from agents import Agent, Runner
    from slicevm_openai_agents import execute_code

    agent = Agent(name="analyst", tools=[execute_code()])
    print(Runner.run_sync(agent, "What is the 50th Fibonacci number?").final_output)
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Sequence
from typing import Any

from agents import FunctionTool, RunContextWrapper, ToolOutputImage, ToolOutputText

from slicevm import ArtifactsMode, Slice
from slicevm.tool import (
    DEFAULT_MAX_OUTPUT_CHARS,
    INPUT_SCHEMA,
    EvalSettings,
    ToolRun,
    default_description,
    image_files,
    summary,
    tool_run,
)

__all__ = ["ToolRun", "execute_code"]


def execute_code(
    *,
    client: Slice | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    local: bool | None = None,
    name: str = "execute_code",
    description: str | None = None,
    images_to_model: bool = True,
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    on_run: Callable[[ToolRun], None] | None = None,
    fuel: int | None = None,
    memory_kb: int | None = None,
    timeout_ms: int | None = None,
    allow_net: Sequence[str] | None = None,
    audit_egress: Sequence[str] | None = None,
    deterministic_seed: int | None = None,
    artifacts: ArtifactsMode | None = None,
    secrets: Sequence[str] | None = None,
) -> FunctionTool:
    """A ``FunctionTool`` that runs model-written JavaScript or TypeScript in a Slice sandbox.

    Args:
        client: a :class:`slicevm.Slice` to share or close yourself. Without it one is created on
            first use from ``api_key``, ``base_url`` and ``local`` (Slice Cloud when an API key is
            given or ``SLICE_API_KEY`` is set, otherwise local mode).
        images_to_model: also return PNG, JPEG, GIF and WebP files written under /artifacts as images.
        on_run: called with the full run (file bytes included) after each call, for your application.
        fuel, memory_kb, timeout_ms, allow_net, audit_egress, deterministic_seed, artifacts, secrets:
            sandbox settings for every call (see :meth:`slicevm.Slice.eval_sandbox`). The default
            description names the ``secrets``, which the code holds as stand-ins.
    """
    settings = EvalSettings(
        fuel=fuel,
        memory_kb=memory_kb,
        timeout_ms=timeout_ms,
        allow_net=allow_net,
        audit_egress=audit_egress,
        deterministic_seed=deterministic_seed,
        artifacts=artifacts,
        secrets=secrets,
    )
    lock = threading.Lock()
    owned: list[Slice] = []

    def get_client() -> Slice:
        if client is not None:
            return client
        with lock:
            if not owned:
                opts: dict[str, Any] = {}
                if api_key is not None:
                    opts["api_key"] = api_key
                if base_url is not None:
                    opts["base_url"] = base_url
                if local is not None:
                    opts["local"] = local
                owned.append(Slice(**opts))
            return owned[0]

    def run_sync(code: str) -> ToolRun:
        run = tool_run(get_client().eval_sandbox(code, **settings.kwargs()))
        if on_run is not None:
            on_run(run)
        return run

    async def on_invoke(_ctx: RunContextWrapper[Any], raw: str) -> Any:
        args = json.loads(raw or "{}")
        code = args.get("code") if isinstance(args, dict) else None
        if not isinstance(code, str) or not code:
            return "code must be a non-empty string"
        run = await asyncio.to_thread(run_sync, code)
        text = summary(run, max_output_chars)
        images = image_files(run) if images_to_model else []
        if not images:
            return text
        return [
            ToolOutputText(text=text),
            *(ToolOutputImage(image_url=f"data:{a.content_type};base64,{a.data}") for a in images),
        ]

    return FunctionTool(
        name=name,
        description=description or default_description(allow_net, secrets),
        params_json_schema=dict(INPUT_SCHEMA),
        on_invoke_tool=on_invoke,
        strict_json_schema=True,
    )
