from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

# Local-mode tests need a real `slice` binary: SLICE_TEST_BINARY, else a sibling runtime checkout
# (<root>/slice next to <root>/sdk-python). They skip without one.
_EXE = "slice.exe" if os.name == "nt" else "slice"
_SIBLING = Path(__file__).resolve().parents[4] / "slice" / "target" / "release" / _EXE
BINARY = os.environ.get("SLICE_TEST_BINARY") or (str(_SIBLING) if _SIBLING.is_file() else "")


def runtime_version() -> tuple[int, int, int]:
    if not BINARY:
        return (0, 0, 0)
    out = subprocess.run([BINARY, "--version"], capture_output=True, text=True, check=True).stdout
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (0, 0, 0)


needs_binary = pytest.mark.skipif(not BINARY, reason="slice binary not found (set SLICE_TEST_BINARY)")


def needs_runtime(version: str) -> pytest.MarkDecorator:
    want = tuple(int(p) for p in version.split("."))
    return pytest.mark.skipif(runtime_version() < want, reason=f"needs runtime {version}")


@dataclass
class Call:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


Reply = tuple[int, dict[str, str], bytes | str | dict[str, Any] | list[Any]]


@dataclass
class FakeApi:
    """A local HTTP server; ``handler(call)`` returns (status, headers, body)."""

    url: str
    calls: list[Call] = field(default_factory=list)
    handler: Callable[[Call], Reply] = lambda call: (200, {}, {})


@pytest.fixture
def fake_api() -> Iterator[FakeApi]:
    api = FakeApi(url="")

    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            call = Call(
                self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, self.rfile.read(length)
            )
            api.calls.append(call)
            status, headers, body = api.handler(call)
            if isinstance(body, (dict, list)):
                data = json.dumps(body).encode()
                headers = {"content-type": "application/json", **headers}
            elif isinstance(body, str):
                data = body.encode()
            else:
                data = body
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = _serve

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    api.url = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield api
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retries back off with time.sleep; tests do not wait."""
    import slicevm.remote

    monkeypatch.setattr(slicevm.remote, "_sleep", lambda _s: None)
