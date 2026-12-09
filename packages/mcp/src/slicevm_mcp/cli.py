"""``slicevm-mcp [flags]``: a Slice MCP server over stdio. The same behavior as ``@slicevm/mcp``.

Local mode (default, no account): runs ``slice mcp [flags]`` from slicevm-cli. Flags pass through
unchanged; ``--audit-egress=auto`` is handled by the runtime itself.

Cloud mode (``SLICE_API_KEY`` or ``--api-key=<key>``, and no ``--local``): bridges newline-delimited
JSON-RPC on stdin/stdout to the hosted MCP endpoint ``POST <SLICE_API_URL>/mcp`` with the key as a
bearer token. Only JSON-RPC is ever written to stdout; diagnostics go to stderr.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from typing import Any

try:
    VERSION = version("slicevm-mcp")
except PackageNotFoundError:  # pragma: no cover
    VERSION = "0.0.0"

DEFAULT_API_URL = "https://api.slicevm.com"
KEY_HELP = "create a key at https://slicevm.com/console/"
LOCAL_ONLY_FLAGS = ("--allow-read", "--allow-write", "--allow-net", "--audit-egress")


def log(line: str) -> None:
    sys.stderr.write(f"slice-mcp: {line}\n")
    sys.stderr.flush()


@dataclass
class Options:
    api_key: str | None = None
    local: bool = False
    smoke_test: bool = False
    rest: list[str] = field(default_factory=list)


def parse_args(argv: list[str]) -> Options:
    """Splits argv into wrapper options and the flags meant for ``slice mcp``."""
    opts = Options()
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--local":
            opts.local = True
        elif arg.startswith("--api-key="):
            opts.api_key = arg[len("--api-key=") :]
        elif arg == "--api-key" and i + 1 < len(argv):
            i += 1
            opts.api_key = argv[i]
        else:
            if arg == "--smoke-test":
                opts.smoke_test = True
            opts.rest.append(arg)
        i += 1
    return opts


# ---------------------------------------------------------------------------------------------
# Cloud mode
# ---------------------------------------------------------------------------------------------


def rpc_error(rid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _is_request(m: Any) -> bool:
    return isinstance(m, dict) and "method" in m and m.get("id") is not None


def parse_sse(text: str) -> list[Any]:
    """The JSON values carried by the ``data:`` fields of a text/event-stream body."""
    out: list[Any] = []
    data: list[str] = []

    def flush() -> None:
        if data:
            payload = "\n".join(data)
            data.clear()
            with contextlib.suppress(ValueError):  # Not JSON (for example a keep-alive).
                out.append(json.loads(payload))

    for raw in re.split(r"\r\n|\r|\n", text):
        if raw == "":
            flush()
        elif raw.startswith("data:"):
            data.append(raw[5:][1:] if raw[5:].startswith(" ") else raw[5:])
    flush()
    return out


class CloudClient:
    def __init__(self, api_key: str, base_url: str) -> None:
        self.api_key = api_key
        self.endpoint = f"{base_url.rstrip('/')}/mcp"
        self.protocol_version: str | None = None
        self.session_id: str | None = None
        self._warned_401 = False

    def send(self, message: Any) -> list[dict[str, Any]]:
        """Sends one JSON-RPC message and returns the messages to hand back to the client: the
        response for a request (always exactly one), nothing for a notification."""
        rid = message.get("id") if _is_request(message) else None
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": f"slicevm-mcp-python/{VERSION}",
        }
        if self.protocol_version:
            headers["MCP-Protocol-Version"] = self.protocol_version
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(
            self.endpoint, data=json.dumps(message).encode("utf-8"), headers=headers, method="POST"
        )
        try:
            try:
                with urllib.request.urlopen(req, timeout=300) as resp:
                    status, resp_headers, body = resp.status, resp.headers, resp.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as err:
                with err:
                    status, resp_headers, body = err.code, err.headers, err.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as err:
            reason = getattr(err, "reason", err)
            text = f"cannot reach Slice Cloud at {self.endpoint}: {reason}"
            if rid is None:
                log(text)
                return []
            return [rpc_error(rid, -32603, text)]

        sid = resp_headers.get("mcp-session-id")
        if sid:
            self.session_id = sid

        if status == 401:
            text = f"Slice Cloud rejected the request (HTTP 401): invalid or missing SLICE_API_KEY; {KEY_HELP}"
            if not self._warned_401:
                self._warned_401 = True
                log(text)
            return [] if rid is None else [rpc_error(rid, -32001, text)]

        content_type = (resp_headers.get("content-type") or "").lower()
        messages: list[Any] = []
        if "text/event-stream" in content_type:
            messages = parse_sse(body)
        elif body.strip():
            try:
                parsed = json.loads(body)
                messages = parsed if isinstance(parsed, list) else [parsed]
            except ValueError:
                messages = []
        msgs = [m for m in messages if isinstance(m, dict) and m.get("jsonrpc") == "2.0"]

        if rid is None:
            if not 200 <= status < 300:
                log(f"notification {message.get('method')} failed with HTTP {status}")
            return []

        reply = next((m for m in msgs if m.get("id") == rid and ("result" in m or "error" in m)), None)
        if reply is not None:
            result = reply.get("result")
            if (
                message.get("method") == "initialize"
                and isinstance(result, dict)
                and isinstance(result.get("protocolVersion"), str)
            ):
                self.protocol_version = result["protocolVersion"]
            # Server-to-client messages that arrived with the reply (for example progress) come first.
            return [m for m in msgs if m is not reply] + [reply]
        snippet = " ".join(body.split())[:200]
        if 200 <= status < 300:
            text = f"Slice Cloud returned no JSON-RPC response for this request (HTTP {status})"
        else:
            text = f"Slice Cloud returned HTTP {status}{': ' + snippet if snippet else ''}"
        return [rpc_error(rid, -32603, text)]


_out_lock = threading.Lock()


def write_out(message: Any) -> None:
    with _out_lock:
        sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
        sys.stdout.flush()


def run_bridge(client: CloudClient, stdin: Any = None) -> int:
    """Reads JSON-RPC lines until EOF. Until an initialize request is answered, later messages
    wait for it so they carry the negotiated MCP-Protocol-Version; after that they run concurrently."""
    source = stdin if stdin is not None else sys.stdin
    pool = ThreadPoolExecutor(max_workers=16)
    init_gate: Future[None] | None = None
    jobs: list[Future[None]] = []

    def run(message: Any, gate: Future[None] | None) -> None:
        if gate is not None:
            # A failed initialize was already reported to the client; later messages still go out.
            with contextlib.suppress(Exception):
                gate.result()
        if isinstance(message, list):
            replies = [r for m in message for r in client.send(m)]
            if replies:
                write_out(replies)
            return
        for reply in client.send(message):
            write_out(reply)

    for line in source:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            write_out(rpc_error(None, -32700, "Parse error: stdin line is not valid JSON"))
            continue
        if isinstance(message, list):
            if not message:
                write_out(rpc_error(None, -32600, "Invalid Request: empty batch"))
                continue
        elif not isinstance(message, dict):
            write_out(rpc_error(None, -32600, "Invalid Request: expected a JSON-RPC object"))
            continue
        elif "method" not in message:
            continue  # A response to a server request: meaningless for a stateless server.
        job = pool.submit(run, message, init_gate)
        jobs.append(job)
        if isinstance(message, dict) and message.get("method") == "initialize":
            init_gate = job
    for job in jobs:
        job.exception()
    pool.shutdown()
    return 0


def run_cloud_smoke_test(client: CloudClient) -> int:
    steps: list[dict[str, Any]] = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "slice-mcp-smoke", "version": VERSION},
            },
        },
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list", "params": {}},
        {"id": 3, "method": "tools/call", "params": {"name": "slice_eval_ts", "arguments": {"code": "1 + 1"}}},
    ]
    bar = "=" * 73
    print(bar)
    print("  SLICE CLOUD MCP SMOKE TEST")
    print(f"  endpoint: {client.endpoint}")
    print(bar)

    def fail(why: str) -> int:
        print(bar)
        log(f"smoke test FAILED: {why}")
        return 1

    for step in steps:
        replies = client.send({"jsonrpc": "2.0", **step})
        if "id" not in step:
            continue
        reply = next((m for m in replies if m.get("id") == step["id"]), None)
        if reply is None:
            return fail(f"{step['method']} produced no response")
        line = json.dumps(reply)
        print(f"  -> {line[:400] + '...' if len(line) > 400 else line}")
        if reply.get("error"):
            return fail(f"{step['method']} returned JSON-RPC error: {reply['error'].get('message')}")
        result = reply.get("result") or {}
        if step["method"] == "tools/list":
            names = [t.get("name") for t in result.get("tools") or []]
            if "slice_eval_ts" not in names:
                return fail("tools/list does not include slice_eval_ts (does the key have the sandbox:eval scope?)")
        if step["method"] == "tools/call":
            if result.get("isError"):
                return fail(f"slice_eval_ts returned a tool error: {line}")
            text = "\n".join(c.get("text") or "" for c in result.get("content") or [])
            if not re.search(r"\b2\b", text):
                return fail(f"slice_eval_ts result does not contain 2: {text[:200]}")
    print(bar)
    print("  PASS: initialize, tools/list, slice_eval_ts(1 + 1) = 2")
    return 0


def run_cloud(opts: Options) -> int:
    base_url = os.environ.get("SLICE_API_URL") or DEFAULT_API_URL
    ignored = [a for a in opts.rest if a != "--smoke-test" and a.startswith("-")]
    if ignored:
        names = list(dict.fromkeys(a.split("=")[0] for a in ignored))
        local_only = any(n in LOCAL_ONLY_FLAGS for n in names)
        log(
            f"cloud mode ignores {', '.join(names)}{' (local-only flags)' if local_only else ''}; "
            "sandbox policy is set by Slice Cloud. Use --local to run the local runtime."
        )
    client = CloudClient(opts.api_key or "", base_url)
    return run_cloud_smoke_test(client) if opts.smoke_test else run_bridge(client)


def run_local(rest: list[str]) -> int:
    from slicevm_cli import SliceBinaryNotFoundError, binary_path  # noqa: PLC0415

    try:
        binary = str(binary_path())
    except SliceBinaryNotFoundError as err:
        log(str(err))
        return 1
    if os.name == "posix":
        os.execv(binary, [binary, "mcp", *rest])  # noqa: S606
    return subprocess.call([binary, "mcp", *rest])


def main(argv: list[str] | None = None) -> int:
    opts = parse_args(sys.argv[1:] if argv is None else argv)
    api_key = opts.api_key if opts.api_key is not None else os.environ.get("SLICE_API_KEY")
    if api_key and not opts.local:
        opts.api_key = api_key
        return run_cloud(opts)
    return run_local(opts.rest)
