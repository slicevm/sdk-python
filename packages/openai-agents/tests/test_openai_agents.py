from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import pytest
from agents import FunctionTool, ToolOutputImage, ToolOutputText

from slicevm import EvalResult, Slice
from slicevm.tool import ToolRun
from slicevm_openai_agents import execute_code

BINARY = os.environ.get("SLICE_TEST_BINARY", "")


class FakeSlice(Slice):
    def __init__(self, body: dict[str, Any]) -> None:
        super().__init__(local=True)
        self.body = body
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def eval_sandbox(self, code: str, **kw: Any) -> EvalResult:  # type: ignore[override]
        self.calls.append((code, kw))
        return EvalResult.from_wire(self.body, request_id="req_8")


def invoke(tool: FunctionTool, args: dict[str, Any]) -> Any:
    return asyncio.run(tool.on_invoke_tool(None, json.dumps(args)))  # type: ignore[arg-type]


def test_tool_shape_summary_and_on_run() -> None:
    fake = FakeSlice({"ok": True, "stdout": ["a"], "result": [1, 2], "violation": None})
    runs: list[ToolRun] = []
    tool = execute_code(client=fake, memory_kb=4096, on_run=runs.append)
    assert tool.name == "execute_code"
    assert tool.params_json_schema["required"] == ["code"]
    assert tool.strict_json_schema is True
    out = invoke(tool, {"code": "[1, 2]"})
    assert json.loads(out) == {"ok": True, "result": [1, 2], "stdout": "a"}
    assert fake.calls == [("[1, 2]", {"memory_kb": 4096})]
    assert runs[0].run_id == "req_8"
    assert invoke(tool, {"code": ""}) == "code must be a non-empty string"


def test_secrets_are_passed_and_named_in_the_description() -> None:
    fake = FakeSlice({"ok": True, "stdout": [], "result": 200, "violation": None})
    tool = execute_code(client=fake, allow_net=["api.openai.com"], secrets=["OPENAI_API_KEY"])
    assert "The environment holds only process.env.OPENAI_API_KEY: " in tool.description
    invoke(tool, {"code": "1"})
    assert fake.calls == [("1", {"allow_net": ["api.openai.com"], "secrets": ["OPENAI_API_KEY"]})]


def test_images_are_returned_as_tool_output_images() -> None:
    body = {
        "ok": True,
        "stdout": [],
        "result": 1,
        "artifacts": [{"name": "c.png", "size": 3, "contentType": "image/png", "sha256": "s", "data": "AAAA"}],
    }
    out = invoke(execute_code(client=FakeSlice(body)), {"code": "1"})
    assert isinstance(out[0], ToolOutputText)
    assert isinstance(out[1], ToolOutputImage) and out[1].image_url == "data:image/png;base64,AAAA"
    assert isinstance(invoke(execute_code(client=FakeSlice(body), images_to_model=False), {"code": "1"}), str)


@pytest.mark.skipif(not BINARY, reason="slice binary not found (set SLICE_TEST_BINARY)")
def test_local_mode_with_a_real_binary() -> None:
    with Slice(local=True, binary_path=BINARY) as s:
        out = invoke(execute_code(client=s), {"code": "2 ** 10"})
    assert json.loads(out)["result"] == 1024
