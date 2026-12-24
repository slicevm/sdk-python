"""Local mode: one long-lived ``slice mcp`` child per client, JSON-RPC 2.0 over newline-delimited
stdio, requests matched by id. The same behavior as the local backend of ``@slicevm/sdk``."""

from __future__ import annotations

import asyncio
import atexit
import base64
import contextlib
import hashlib
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import weakref
from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any

from ._version import __version__
from .errors import SliceApiError
from .types import EvalResult

HostCalls = Mapping[str, Callable[[Any], Any]]

MCP_PROTOCOL_VERSION = "2024-11-05"
STDERR_TAIL_CHARS = 4096

# Hosted defaults (docs/architecture/01-api-contract.md), sent on every call so local runs match.
DEFAULT_FUEL = 25_000_000
DEFAULT_MEMORY_KB = 8_192
# `slice mcp` clamps per-call fuel to its --fuel (at least 100M): raise the ceiling to the largest
# plan cap so Scale-sized budgets behave as on the hosted API. Explicit local_args flags win.
SERVER_CEILING_ARGS = ["--fuel=200000000"]

# Children alive in this process, killed at exit so none are orphaned.
_live: weakref.WeakSet[subprocess.Popen[bytes]] = weakref.WeakSet()


def _kill_live() -> None:
    for child in list(_live):
        with contextlib.suppress(OSError):
            child.kill()


atexit.register(_kill_live)


def resolve_binary(explicit: str | os.PathLike[str] | None = None) -> str:
    """The ``slice`` binary: explicit path, then ``SLICE_BINARY_PATH``, then ``slicevm-cli``."""
    if explicit:
        return os.fspath(explicit)
    env = os.environ.get("SLICE_BINARY_PATH")
    if env:
        return env
    try:
        import slicevm_cli  # noqa: PLC0415
    except ImportError:
        raise SliceApiError(
            "local_runtime_error",
            'local mode needs the Slice binary: install it with `pip install "slicevm[local]"` (or slicevm-cli), '
            "set SLICE_BINARY_PATH, pass binary_path=, or set SLICE_API_KEY to use Slice Cloud",
        ) from None
    try:
        return str(slicevm_cli.binary_path())
    except Exception as err:
        raise SliceApiError("local_runtime_error", str(err)) from err


class _McpSession:
    """One ``slice mcp`` process."""

    def __init__(self, binary: str, args: list[str]) -> None:
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW
        try:
            self._child = subprocess.Popen(
                [binary, "mcp", *args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=flags,
            )
        except OSError as err:
            raise SliceApiError("local_runtime_error", f"failed to start {binary}: {err}") from err
        _live.add(self._child)
        # Insertion order is write order (see request), so the first entry is the request the
        # server is running: it runs one at a time, in the order they arrive.
        self._pending: dict[int, tuple[Future[Any], HostCalls | None]] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._next_id = 1
        self._stderr_tail = ""
        self._exited = False
        self._retired = False
        threading.Thread(target=self._read_stdout, name="slice-mcp-stdout", daemon=True).start()
        threading.Thread(target=self._read_stderr, name="slice-mcp-stderr", daemon=True).start()

    @property
    def alive(self) -> bool:
        return not self._exited and not self._retired

    def handshake(self, timeout_s: float) -> None:
        self.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "slicevm", "version": __version__},
            },
            timeout_s,
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, message: dict[str, Any]) -> None:
        with self._write_lock:
            self._write(json.dumps(message, separators=(",", ":")))

    def _write(self, text: str) -> None:
        """Writes one line; the caller holds ``_write_lock``."""
        stdin = self._child.stdin
        if stdin is None:
            raise SliceApiError("local_runtime_error", "slice mcp is not running")
        try:
            stdin.write((text + "\n").encode("utf-8"))
            stdin.flush()
        except OSError as err:
            # EPIPE after the child died; the reader reports the exit to every waiter.
            raise SliceApiError("local_runtime_error", f"slice mcp is not running: {err}") from err

    def _read_stdout(self) -> None:
        stdout = self._child.stdout
        for raw in stdout or ():
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue  # Not a JSON-RPC frame.
            if not isinstance(msg, dict):
                continue
            if isinstance(msg.get("method"), str):
                rid = msg.get("id")
                if isinstance(rid, (str, int)) and not isinstance(rid, bool):
                    self._on_server_request(msg)
                continue  # Notifications from the server are not used.
            if not isinstance(msg.get("id"), int):
                continue
            with self._lock:
                entry = self._pending.pop(msg["id"], None)
            if entry is None:
                continue
            fut = entry[0]
            err = msg.get("error")
            if isinstance(err, dict):
                fut.set_exception(
                    SliceApiError("local_runtime_error", f"slice mcp error {err.get('code')}: {err.get('message')}")
                )
            else:
                fut.set_result(msg.get("result"))
            self._maybe_close_stdin()
        code = self._child.wait()
        tail = self._stderr_tail.strip()
        self._fail(f"slice mcp exited (code {code}){': ' + tail if tail else ''}")

    def _on_server_request(self, msg: dict[str, Any]) -> None:
        """Answers a ``slice/hostCall`` (runtime 0.18.2). It belongs to the oldest open request, the
        one the server is running, which blocks until the reply arrives. The handler runs on its own
        thread so a slow one never holds up this reader."""
        rid = msg["id"]

        def reply(body: dict[str, Any]) -> None:
            if self._exited:
                return  # The run timed out or the process died; nothing is waiting.
            try:
                text = json.dumps({"jsonrpc": "2.0", "id": rid, **body}, separators=(",", ":"), allow_nan=False)
            except (TypeError, ValueError) as err:
                text = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "error": {"code": -32000, "message": f"host call result is not JSON: {err}"},
                    }
                )
            with contextlib.suppress(SliceApiError), self._write_lock:
                self._write(text)

        if msg["method"] != "slice/hostCall":
            reply({"error": {"code": -32601, "message": f"method not found: {msg['method']}"}})
            return
        raw_params = msg.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        raw_name = params.get("name")
        name: str = raw_name if isinstance(raw_name, str) else ""
        with self._lock:
            first = next(iter(self._pending.values()), None)
        handlers = first[1] if first is not None else None
        handler = handlers.get(name) if handlers is not None and name in handlers else None
        if handler is None:
            reply({"error": {"code": -32601, "message": f"no host call handler named {json.dumps(name)}"}})
            return
        payload = params.get("payload")

        def run() -> None:
            try:
                result = handler(payload)
                if inspect.isawaitable(result):
                    result = asyncio.run(_awaited(result))
            except Exception as err:  # Every handler error goes back to the code.
                reply({"error": {"code": -32000, "message": str(err) or type(err).__name__}})
            else:
                reply({"result": result})

        threading.Thread(target=run, name="slice-host-call", daemon=True).start()

    def _read_stderr(self) -> None:
        stderr = self._child.stderr
        for raw in stderr or ():
            self._stderr_tail = (self._stderr_tail + raw.decode("utf-8", errors="replace"))[-STDERR_TAIL_CHARS:]

    def _fail(self, message: str) -> None:
        self._exited = True
        with self._lock:
            pending, self._pending = self._pending, {}
        for fut, _ in pending.values():
            if not fut.done():
                fut.set_exception(SliceApiError("local_runtime_error", message))

    def _maybe_close_stdin(self) -> None:
        if self._retired:
            with self._lock:
                idle = not self._pending
            if idle and self._child.stdin:
                with contextlib.suppress(OSError):
                    self._child.stdin.close()

    def request(self, method: str, params: Any, timeout_s: float, host_calls: HostCalls | None = None) -> Any:
        if self._exited:
            raise SliceApiError("local_runtime_error", "slice mcp is not running")
        fut: Future[Any] = Future()
        # One step under the write lock: ids, the order of _pending and the order on the pipe agree.
        with self._write_lock:
            with self._lock:
                rid = self._next_id
                self._next_id += 1
                self._pending[rid] = (fut, host_calls)
            try:
                self._write(
                    json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, separators=(",", ":"))
                )
            except BaseException:
                with self._lock:
                    self._pending.pop(rid, None)
                raise
        try:
            return fut.result(timeout=timeout_s)
        except FutureTimeout:
            with self._lock:
                self._pending.pop(rid, None)
            # The server handles one request at a time, so a stuck request blocks every other
            # one: kill the process and let the next call start a new one.
            self.kill()
            raise SliceApiError(
                "timeout", f"slice mcp did not answer {method} within {int(timeout_s * 1000)} ms"
            ) from None

    def kill(self) -> None:
        self._retired = True
        if not self._exited:
            with contextlib.suppress(OSError):
                self._child.kill()

    def close(self, grace_s: float = 2.0) -> None:
        """Closes stdin (the server exits on EOF), escalating to kill after ``grace_s``."""
        self._retired = True
        if self._child.poll() is None:
            if self._child.stdin:
                with contextlib.suppress(OSError):
                    self._child.stdin.close()
            try:
                self._child.wait(timeout=grace_s)
            except subprocess.TimeoutExpired:
                self._child.kill()
                self._child.wait()
        self._exited = True


async def _awaited(value: Awaitable[Any]) -> Any:
    return await value


def _parse_value(value: Any) -> Any:
    """JSON when possible, else the raw string; None and ``"undefined"`` are None."""
    if value is None or value == "undefined":
        return None
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def _result_of(payload: dict[str, Any]) -> Any:
    """The run's value as the hosted gateway builds it: the engine's JSON serialization when there
    is one, else the display string. A string result is itself parsed as JSON when possible."""
    rj = payload.get("returnJson")
    if isinstance(rj, str):
        try:
            v = json.loads(rj)
        except ValueError:
            pass
        else:
            return _parse_value(v) if isinstance(v, str) else v
    return _parse_value(payload.get("value"))


_VIOLATION_CLASSES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"EGRESS_SECRET_LEAK_BLOCKED|Egress DLP", re.I), "EgressDlpViolation"),
    (re.compile(r"WallClockExceeded|wall-clock", re.I), "WallClockExceeded"),
    (re.compile(r"fuel limit", re.I), "CpuFuelExhausted"),
    (re.compile(r"memory ceiling", re.I), "MemoryCeilingExceeded"),
    (re.compile(r"SES Lockdown", re.I), "SesLockdownViolation"),
    (re.compile(r"network authority", re.I), "NetAccessDenied"),
    (re.compile(r"filesystem (read|write) authority", re.I), "FsAccessDenied"),
    (re.compile(r"exec authority|Subprocess execution", re.I), "ExecDenied"),
    (re.compile(r"extension authority", re.I), "ExtensionDenied"),
    (re.compile(r"environment|env authority", re.I), "EnvAccessDenied"),
    (re.compile(r"checkpoint", re.I), "CheckpointDenied"),
    (re.compile(r"interrupt", re.I), "ExecutionInterrupted"),
]
_KNOWN = {c for _, c in _VIOLATION_CLASSES}


def classify_violation(violation: str) -> str:
    """``CpuFuelExhausted: <engine text>``, as in hosted results, so one check works in both modes."""
    m = re.match(r"^([A-Z][A-Za-z]+):", violation)
    if m and m.group(1) in _KNOWN:
        return violation
    for pattern, cls in _VIOLATION_CLASSES:
        if pattern.search(violation):
            return f"{cls}: {violation}"
    return f"SandboxViolation: {violation}"


def _num(v: Any) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def _local_telemetry(p: dict[str, Any]) -> dict[str, Any]:
    restores = int(_num(p.get("restoresPerformed")))
    return {
        "coldBootUs": _num(p.get("spawnTimeNs")) / 1000,
        "casMmapUs": 0,
        "vmExecUs": _num(p["execTimeNs"]) / 1000 if "execTimeNs" in p else _num(p.get("timeUs")),
        "rollbackUs": _num(p.get("restoreTimeNs")) / 1000 / restores if restores > 0 else 0,
        "totalUs": _num(p["totalTimeUs"]) if "totalTimeUs" in p else _num(p.get("timeUs")),
        "fuelConsumed": int(_num(p.get("fuelUsed"))),
        "childFuelUsed": int(_num(p.get("childFuelUsed"))),
        "peakMemoryKb": _num(p.get("peakMemoryBytes")) / 1024,
        "mpkDomain": "none",
        "checkpoints": int(_num(p.get("checkpointsTaken"))),
        "rollbacks": restores,
    }


def _collect_artifacts(payload: dict[str, Any], blocks: list[Any]) -> list[dict[str, Any]]:
    """Rebuilds the hosted artifacts shape (Base64 ``data``) from what ``slice mcp`` returned:
    images as image blocks (matched by hash), text as embedded resources, everything else as a file
    in the session's artifacts directory (read and removed)."""
    images = [base64.b64decode(b["data"]) for b in blocks if isinstance(b, dict) and b.get("type") == "image"]
    texts = {
        b["resource"]["uri"]: b["resource"]["text"]
        for b in blocks
        if isinstance(b, dict)
        and b.get("type") == "resource"
        and isinstance(b.get("resource"), dict)
        and isinstance(b["resource"].get("text"), str)
    }
    out: list[dict[str, Any]] = []
    for meta in payload.get("artifacts") or []:
        data: bytes | None = None
        host_path = meta.get("hostPath")
        uri = f"slice://artifacts/{meta.get('name')}"
        if host_path:
            try:
                data = Path(host_path).read_bytes()
                Path(host_path).unlink()
            except OSError:
                data = None
        elif uri in texts:
            data = texts[uri].encode("utf-8")
        else:
            data = next((img for img in images if hashlib.sha256(img).hexdigest() == meta.get("sha256")), None)
        if data is None or hashlib.sha256(data).hexdigest() != meta.get("sha256"):
            raise SliceApiError(
                "local_runtime_error",
                f"artifact {meta.get('name')} could not be read back from slice mcp "
                "(another call on this client may have written the same name at the same time)",
            )
        out.append(
            {
                "name": meta.get("name"),
                "size": meta.get("size"),
                "contentType": meta.get("contentType"),
                "sha256": meta.get("sha256"),
                "data": base64.b64encode(data).decode("ascii"),
            }
        )
    return out


class LocalBackend:
    mode = "local"

    def __init__(self, binary_path: str | os.PathLike[str] | None, args: list[str], timeout_ms: int) -> None:
        self._binary_path = binary_path
        self._args = list(args)
        self._timeout_s = timeout_ms / 1000
        self._session: _McpSession | None = None
        self._session_lock = threading.Lock()
        self._seq = 0
        self._artifacts_dir: str | None = None

    def _get_session(self) -> _McpSession:
        with self._session_lock:
            if self._session is None or not self._session.alive:
                user = self._args
                ceilings = [
                    a for a in SERVER_CEILING_ARGS if not any(u.startswith(a.split("=")[0] + "=") for u in user)
                ]
                if self._artifacts_dir is None:
                    self._artifacts_dir = tempfile.mkdtemp(prefix="slice-sdk-")
                artifacts_dir = (
                    []
                    if any(u.startswith("--artifacts-dir") for u in user)
                    else [f"--artifacts-dir={self._artifacts_dir}"]
                )
                session = _McpSession(resolve_binary(self._binary_path), [*ceilings, *artifacts_dir, *user])
                try:
                    session.handshake(self._timeout_s)
                except BaseException:
                    session.kill()
                    raise
                self._session = session
            return self._session

    def eval_sandbox(self, code: str, options: dict[str, Any]) -> EvalResult:
        if options.get("casDigest") is not None:
            raise SliceApiError(
                "unsupported", "cas_digest is only supported by Slice Cloud; run the bundle with `slice run` locally"
            )
        if options.get("secrets"):
            raise SliceApiError(
                "unsupported",
                "secrets are only supported by Slice Cloud; locally, use `slice run --secret=NAME@host`",
            )
        host_calls: HostCalls | None = options.get("hostCalls") or None
        if host_calls and options.get("deterministicSeed") is not None:
            raise SliceApiError(
                "unsupported",
                "host_calls cannot be used with deterministic_seed: "
                "the runtime refuses Slice.hostCall in deterministic runs",
            )
        fuel = options.get("fuel")
        memory_kb = options.get("memoryKb")
        args: dict[str, Any] = {
            "code": code,
            "fuel": fuel if fuel is not None else DEFAULT_FUEL,
            "memory": (memory_kb if memory_kb is not None else DEFAULT_MEMORY_KB) * 1024,
        }
        # Per-call hosts are attenuated against the server's own grants: a host must also be allowed
        # with Slice(local_args=["--allow-net=<host>"]) or the call ends in NetAccessDenied.
        if options.get("allowNet"):
            args["allowNet"] = list(options["allowNet"])
        if options.get("auditEgress"):
            args["auditSecrets"] = list(options["auditEgress"])
        for key in ("deterministicSeed", "checkpoints", "timeoutMs"):
            if options.get(key) is not None:
                args[key] = options[key]
        if host_calls:
            args["hostCalls"] = list(host_calls)
        mode = options.get("artifacts", True)
        if mode not in (True, False, "inline", "none"):
            raise SliceApiError("unsupported", f"artifacts {mode!r} is not available in local mode; use True or False")
        # On by default, as on Slice Cloud.
        args["artifacts"] = mode is True or mode == "inline"

        session = self._get_session()
        result = session.request(
            "tools/call", {"name": "slice_eval_ts", "arguments": args}, self._timeout_s, host_calls
        )
        content = result.get("content") if isinstance(result, dict) else None
        blocks: list[Any] = content if isinstance(content, list) else []
        first = blocks[0] if blocks else None
        text = first.get("text") if isinstance(first, dict) and first.get("type") == "text" else None
        try:
            payload = json.loads(text or "")
            if not isinstance(payload, dict):
                raise ValueError(type(payload).__name__)
        except ValueError as err:
            raise SliceApiError("local_runtime_error", f"unexpected slice_eval_ts response: {str(text)[:200]}") from err

        # Contract: an uncaught exception is ok false, violation None, with the message in result.
        # A non-zero exit code is ok false with exit_code set and the script's value in result.
        # The runtime also reports exit code 1 for uncaught errors; the contract keeps exit_code for
        # the code's own process.exit / process.exitCode only.
        err_text = payload.get("error")
        uncaught = isinstance(err_text, str) and err_text.startswith("Uncaught")
        exit_code = payload.get("exitCode") if isinstance(payload.get("exitCode"), int) and not uncaught else None
        violation = classify_violation(payload["violation"]) if payload.get("violation") else None
        error = None if (violation or exit_code is not None) else err_text
        artifacts = _collect_artifacts(payload, blocks[1:])
        skipped = payload.get("skippedArtifacts") or []
        with self._session_lock:
            self._seq += 1
            request_id = f"local_{self._seq}"
        body: dict[str, Any] = {
            "ok": bool(payload.get("ok")),
            "stdout": payload.get("stdout") or [],
            "result": None if violation else (error if error is not None else _result_of(payload)),
            "violation": violation,
            "telemetry": _local_telemetry(payload),
            "deniedCapabilities": payload.get("deniedCapabilities") or [],
        }
        if exit_code is not None:
            body["exitCode"] = exit_code
        if artifacts:
            body["artifacts"] = artifacts
        if skipped:
            body["skippedArtifacts"] = skipped
        return EvalResult.from_wire(body, request_id=request_id)

    def close(self) -> None:
        with self._session_lock:
            session, self._session = self._session, None
            artifacts_dir, self._artifacts_dir = self._artifacts_dir, None
        if session is not None:
            session.close()
        if artifacts_dir:
            shutil.rmtree(artifacts_dir, ignore_errors=True)
