from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from slicevm_mcp import cli
from slicevm_mcp.cli import CloudClient, parse_args, parse_sse, run_bridge, run_cloud_smoke_test

BINARY = os.environ.get("SLICE_TEST_BINARY", "")


def test_parse_args_splits_wrapper_options() -> None:
    o = parse_args(["--local", "--api-key", "k1", "--allow-net=x", "--smoke-test"])
    assert (o.local, o.api_key, o.smoke_test, o.rest) == (True, "k1", True, ["--allow-net=x", "--smoke-test"])
    assert parse_args(["--api-key=k2"]).api_key == "k2"


def test_parse_sse() -> None:
    body = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n: keep-alive\n\ndata: {"a":\ndata: 2}\r\n\r\ndata: not json\n\n'
    assert parse_sse(body) == [{"jsonrpc": "2.0", "id": 1, "result": {}}, {"a": 2}]


Handler = Callable[[dict[str, str], Any], tuple[int, dict[str, str], str]]


@pytest.fixture
def hosted() -> Iterator[tuple[str, list[tuple[dict[str, str], Any]], list[Handler]]]:
    calls: list[tuple[dict[str, str], Any]] = []
    handler: list[Handler] = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            headers = {k.lower(): v for k, v in self.headers.items()}
            calls.append((headers, body))
            status, extra, text = handler[0](headers, body)
            data = text.encode()
            self.send_response(status)
            for k, v in extra.items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", calls, handler
    finally:
        server.shutdown()
        server.server_close()


def mcp_server(headers: dict[str, str], body: Any) -> tuple[int, dict[str, str], str]:
    if "id" not in body:
        return 202, {}, ""
    method = body["method"]
    if method == "initialize":
        result: Any = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "slice"}}
        return (
            200,
            {"content-type": "application/json", "mcp-session-id": "sess_1"},
            json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}),
        )
    if method == "tools/list":
        result = {"tools": [{"name": "slice_eval_ts"}]}
        sse = f"data: {json.dumps({'jsonrpc': '2.0', 'method': 'notifications/progress', 'params': {}})}\n\n"
        sse += f"data: {json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': result})}\n\n"
        return 200, {"content-type": "text/event-stream"}, sse
    if method == "tools/call":
        result = {"content": [{"type": "text", "text": '{"ok":true,"value":"2"}'}]}
        return (
            200,
            {"content-type": "application/json"},
            json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}),
        )
    return (
        200,
        {"content-type": "application/json"},
        json.dumps({"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32601, "message": "nope"}}),
    )


def bridge(url: str, lines: list[Any], capsys: pytest.CaptureFixture[str], key: str = "slice_k") -> list[Any]:
    stdin = io.StringIO("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines))
    assert run_bridge(CloudClient(key, url), stdin) == 0
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]


def test_bridge_forwards_with_the_key_protocol_version_and_session(
    hosted: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    url, calls, handler = hosted
    handler.append(mcp_server)
    out = bridge(
        url,
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "result": {}},
            "not json",
            [],
            [
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {}},
                {"jsonrpc": "2.0", "id": 5, "method": "bogus"},
            ],
        ],
        capsys,
    )
    assert all(h["authorization"] == "Bearer slice_k" for h, _ in calls)
    assert calls[0][0].get("mcp-protocol-version") is None
    later = [h for h, b in calls if b != calls[0][1] if isinstance(b, dict)]
    assert all(h["mcp-protocol-version"] == "2025-06-18" and h["mcp-session-id"] == "sess_1" for h in later)
    assert len(calls) == 5, "the response line is not forwarded"
    by_id = {m.get("id"): m for m in out if isinstance(m, dict)}
    assert by_id[1]["result"]["protocolVersion"] == "2025-06-18"
    assert by_id[2]["result"]["tools"][0]["name"] == "slice_eval_ts"
    assert any(m.get("method") == "notifications/progress" for m in out if isinstance(m, dict))
    errors = sorted(m["error"]["code"] for m in out if isinstance(m, dict) and m.get("id") is None and "error" in m)
    assert errors == [-32700, -32600]
    batch = next(m for m in out if isinstance(m, list))
    assert sorted(r["id"] for r in batch) == [4, 5]


def test_401_becomes_a_json_rpc_error_pointing_to_the_console(hosted: Any, capsys: pytest.CaptureFixture[str]) -> None:
    url, _, handler = hosted
    handler.append(lambda h, b: (401, {}, '{"error":{"code":"unauthorized"}}'))
    out = bridge(
        url,
        [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}],
        capsys,
    )
    assert [m["error"]["code"] for m in out] == [-32001, -32001]
    assert "slicevm.com/console" in out[0]["error"]["message"]


def test_network_errors_become_json_rpc_errors(capsys: pytest.CaptureFixture[str]) -> None:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    out = bridge(f"http://127.0.0.1:{port}", [{"jsonrpc": "2.0", "id": 9, "method": "tools/list"}], capsys)
    assert out[0]["id"] == 9 and out[0]["error"]["code"] == -32603
    assert "cannot reach Slice Cloud" in out[0]["error"]["message"]


def test_smoke_test_passes_and_fails(hosted: Any, capsys: pytest.CaptureFixture[str]) -> None:
    url, _, handler = hosted
    handler.append(mcp_server)
    assert run_cloud_smoke_test(CloudClient("k", url)) == 0
    assert "PASS" in capsys.readouterr().out
    handler[0] = lambda h, b: (401, {}, "")
    assert run_cloud_smoke_test(CloudClient("bad", url)) == 1


def test_cloud_mode_warns_about_local_only_flags(
    hosted: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url, _, handler = hosted
    handler.append(mcp_server)
    monkeypatch.setenv("SLICE_API_URL", url)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert cli.main(["--api-key=k", "--allow-net=x.com", "--audit-egress=auto"]) == 0
    err = capsys.readouterr().err
    assert "cloud mode ignores --allow-net, --audit-egress (local-only flags)" in err


def test_local_forces_local_mode_even_with_a_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SLICE_API_KEY", "k")
    monkeypatch.setenv("SLICE_BINARY_PATH", "/definitely/missing/slice")
    assert cli.main(["--local"]) == 1
    assert "missing file" in capsys.readouterr().err


@pytest.mark.skipif(not BINARY, reason="slice binary not found (set SLICE_TEST_BINARY)")
def test_local_mode_serves_the_runtime_tools() -> None:
    env = {k: v for k, v in os.environ.items() if k != "SLICE_API_KEY"}
    env["SLICE_BINARY_PATH"] = BINARY
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "slice_eval_ts", "arguments": {"code": "6 * 7"}}},
    ]  # fmt: skip
    proc = subprocess.run(
        [sys.executable, "-m", "slicevm_mcp"],
        input="".join(json.dumps(m) + "\n" for m in msgs),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    replies = {r["id"]: r for r in (json.loads(line) for line in proc.stdout.splitlines() if line.strip())}
    payload = json.loads(replies[2]["result"]["content"][0]["text"])
    assert payload["ok"] is True and "42" in str(payload.get("returnJson") or payload.get("value"))


def test_readme_names_the_mcp_registry_server() -> None:
    # The MCP Registry lists slicevm-mcp under io.github.slicevm/mcp (server.json in slicevm/sdk)
    # only when the PyPI description of the listed version contains this marker.
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "mcp-name: io.github.slicevm/mcp" in readme
