"""LangChain tool for Slice: let a model run JavaScript or TypeScript in a Slice sandbox, locally
through the slice binary or on Slice Cloud.

    from langchain.agents import create_agent
    from slicevm_langchain import SliceSandbox

    agent = create_agent(model, tools=[SliceSandbox()])

The model gets a JSON summary of the run (plus images when ``images_to_model``); the full run,
file bytes included, is the ToolMessage ``artifact`` (a :class:`slicevm.tool.ToolRun`).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Sequence
from typing import Any, Literal

from langchain_core.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from slicevm import ArtifactsMode, Slice
from slicevm.tool import (
    DEFAULT_MAX_OUTPUT_CHARS,
    EvalSettings,
    ToolRun,
    default_description,
    image_files,
    summary,
    tool_run,
)

__all__ = ["SliceSandbox", "SliceSandboxInput", "ToolRun", "model_content"]


class SliceSandboxInput(BaseModel):
    code: str = Field(description="JavaScript or TypeScript source, at most 64 KB.")


Content = str | list[dict[str, Any]]


def model_content(
    run: ToolRun, images_to_model: bool = False, max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS
) -> Content:
    """What the model sees: the run as JSON without file bytes, then image files as image blocks."""
    text = summary(run, max_output_chars)
    images = image_files(run) if images_to_model else []
    if not images:
        return text
    return [
        {"type": "text", "text": text},
        *({"type": "image", "base64": a.data, "mime_type": a.content_type} for a in images),
    ]


class SliceSandbox(BaseTool):
    """Runs model-written JavaScript or TypeScript in a Slice sandbox.

    Args:
        client: a :class:`slicevm.Slice` to share between tools or close yourself. Without it the
            tool creates one on first use from ``api_key``, ``base_url`` and ``local``: Slice Cloud
            when an API key is given or ``SLICE_API_KEY`` is set, otherwise local mode.
        images_to_model: send PNG, JPEG, GIF and WebP files written under /artifacts to the model as
            image blocks (the model must accept images in tool results). Default False.
        max_output_chars: longest stdout sent to the model. Default 20,000.
        fuel, memory_kb, timeout_ms, allow_net, audit_egress, deterministic_seed, artifacts, secrets:
            sandbox settings for every call (see :meth:`slicevm.Slice.eval_sandbox`). The default
            description names the ``secrets``, which the code holds as stand-ins.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str = "execute_code"
    description: str = ""
    args_schema: type[BaseModel] = SliceSandboxInput
    response_format: Literal["content", "content_and_artifact"] = "content_and_artifact"

    client: Slice | None = None
    api_key: str | None = None
    base_url: str | None = None
    local: bool | None = None
    images_to_model: bool = False
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS
    fuel: int | None = None
    memory_kb: int | None = None
    timeout_ms: int | None = None
    allow_net: Sequence[str] | None = None
    audit_egress: Sequence[str] | None = None
    deterministic_seed: int | None = None
    artifacts: ArtifactsMode | None = None
    secrets: Sequence[str] | None = None

    _owned: Slice | None = PrivateAttr(default=None)
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if not self.description:
            self.description = default_description(self.allow_net, self.secrets)

    def _client(self) -> Slice:
        if self.client is not None:
            return self.client
        with self._lock:
            if self._owned is None:
                opts: dict[str, Any] = {}
                if self.api_key is not None:
                    opts["api_key"] = self.api_key
                if self.base_url is not None:
                    opts["base_url"] = self.base_url
                if self.local is not None:
                    opts["local"] = self.local
                self._owned = Slice(**opts)
            return self._owned

    def _settings(self) -> EvalSettings:
        return EvalSettings(
            fuel=self.fuel,
            memory_kb=self.memory_kb,
            timeout_ms=self.timeout_ms,
            allow_net=self.allow_net,
            audit_egress=self.audit_egress,
            deterministic_seed=self.deterministic_seed,
            artifacts=self.artifacts,
            secrets=self.secrets,
        )

    def _run(self, code: str, **_: Any) -> tuple[Content, ToolRun]:
        res = self._client().eval_sandbox(code, **self._settings().kwargs())
        run = tool_run(res)
        return model_content(run, self.images_to_model, self.max_output_chars), run

    async def _arun(self, code: str, **_: Any) -> tuple[Content, ToolRun]:
        return await asyncio.to_thread(self._run, code)

    def close(self) -> None:
        """Closes the client the tool created. A client passed in ``client`` is left open."""
        with self._lock:
            owned, self._owned = self._owned, None
        if owned is not None:
            owned.close()
