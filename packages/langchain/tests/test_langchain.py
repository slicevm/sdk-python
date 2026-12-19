from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import pytest
from langchain_core.messages import ToolMessage

from slicevm import EvalResult, Slice
from slicevm_langchain import SliceSandbox

BINARY = os.environ.get("SLICE_TEST_BINARY", "")


class FakeSlice(Slice):
    def __init__(self, body: dict[str, Any]) -> None:
        super().__init__(local=True)
        self.body = body
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def eval_sandbox(self, code: str, **kw: Any) -> EvalResult:  # type: ignore[override]
        self.calls.append((code, kw))
        return EvalResult.from_wire(self.body, request_id="req_7")


def call(tool: SliceSandbox, code: str) -> ToolMessage:
    msg = tool.invoke({"name": tool.name, "args": {"code": code}, "id": "call_1", "type": "tool_call"})
    assert isinstance(msg, ToolMessage)
    return msg


def test_secrets_are_passed_and_named_in_the_description() -> None:
    fake = FakeSlice({"ok": True, "stdout": [], "result": 200, "violation": None})
    tool = SliceSandbox(client=fake, allow_net=["api.openai.com"], secrets=["OPENAI_API_KEY"])
    assert "The environment holds only process.env.OPENAI_API_KEY: " in tool.description
    call(tool, "1")
    assert fake.calls == [("1", {"allow_net": ["api.openai.com"], "secrets": ["OPENAI_API_KEY"]})]


def test_tool_shape_and_model_summary() -> None:
    fake = FakeSlice({"ok": True, "stdout": ["hi"], "result": 42, "violation": None})
    tool = SliceSandbox(client=fake, fuel=1000, allow_net=["api.example.com"])
    assert tool.name == "execute_code"
    assert "Network access is limited to api.example.com." in tool.description
    assert tool.args == {
        "code": {"description": "JavaScript or TypeScript source, at most 64 KB.", "title": "Code", "type": "string"}
    }
    msg = call(tool, "6 * 7")
    assert fake.calls == [("6 * 7", {"fuel": 1000, "allow_net": ["api.example.com"]})]
    assert json.loads(str(msg.content)) == {"ok": True, "result": 42, "stdout": "hi"}
    assert msg.artifact.run_id == "req_7"
    assert msg.tool_call_id == "call_1"


def test_images_go_to_the_model_only_when_asked() -> None:
    body = {
        "ok": True,
        "stdout": [],
        "result": 1,
        "artifacts": [{"name": "c.png", "size": 3, "contentType": "image/png", "sha256": "s", "data": "AAAA"}],
    }
    plain = call(SliceSandbox(client=FakeSlice(body)), "1")
    assert isinstance(plain.content, str)
    assert json.loads(plain.content)["files"] == [{"name": "c.png", "size": 3, "contentType": "image/png"}]
    with_images = call(SliceSandbox(client=FakeSlice(body), images_to_model=True), "1")
    assert isinstance(with_images.content, list)
    assert with_images.content[1] == {"type": "image", "base64": "AAAA", "mime_type": "image/png"}
    assert with_images.artifact.artifacts[0].data == "AAAA"


def test_async_and_owned_client_close() -> None:
    fake = FakeSlice({"ok": False, "stdout": [], "result": None, "violation": "CpuFuelExhausted: fuel"})
    tool = SliceSandbox(client=fake)
    msg = asyncio.run(tool.ainvoke({"name": tool.name, "args": {"code": "x"}, "id": "c2", "type": "tool_call"}))
    assert json.loads(str(msg.content))["error"] == "CpuFuelExhausted: fuel"
    tool.close()
    assert fake.calls, "a client passed in is left open"


@pytest.mark.skipif(not BINARY, reason="slice binary not found (set SLICE_TEST_BINARY)")
def test_local_mode_with_a_real_binary() -> None:
    with Slice(local=True, binary_path=BINARY) as s:
        msg = call(SliceSandbox(client=s), "const xs: number[] = [1, 2, 3]; xs.reduce((a, b) => a + b, 0)")
    assert json.loads(str(msg.content))["result"] == 6
