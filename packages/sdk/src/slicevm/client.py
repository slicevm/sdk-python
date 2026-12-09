"""The client: :class:`Slice` picks local mode or Slice Cloud exactly as ``createSlice()`` does."""

from __future__ import annotations

import builtins
import os
import re
import threading
from collections.abc import Sequence
from types import TracebackType
from typing import Any, Literal

from .errors import SliceApiError
from .local import LocalBackend
from .remote import DEFAULT_BASE_URL, RemoteBackend
from .types import (
    ArtifactsMode,
    CasUploadResult,
    EvalResult,
    FunctionRunPage,
    InvokeResult,
    KeptArtifact,
    KeptArtifactPage,
)

DEFAULT_TIMEOUT_MS = 30_000
_FUNCTION_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _function_name(name: object) -> str:
    if not isinstance(name, str) or not _FUNCTION_NAME.match(name):
        raise SliceApiError("bad_request", f"{name!r} is not a function name")
    return name


def _id(value: object, what: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise SliceApiError("bad_request", f"{value!r} is not {what}")
    return value


class FunctionsApi:
    """Functions deployed on Slice Cloud (console keys)."""

    def __init__(self, client: Slice) -> None:
        self._client = client

    def invoke(self, name: str, input: Any = None, *, artifacts: ArtifactsMode | None = None) -> InvokeResult:
        """Runs the function's live version. Needs ``functions:invoke`` or ``functions:invoke:<name>``."""
        return self._client._remote("functions.invoke").invoke(_function_name(name), input, artifacts)

    def runs(
        self,
        name: str,
        *,
        limit: int | None = None,
        before: str | None = None,
        status: Literal["all", "ok", "failed", "stopped"] | None = None,
        via: Literal["all", "http", "console", "mcp", "script"] | None = None,
    ) -> FunctionRunPage:
        """The function's run log, newest first, kept 30 days. Needs ``runs:read``. Not charged."""
        query = {"limit": limit, "before": before, "status": status, "via": via}
        return self._client._remote("functions.runs").runs(_function_name(name), query)


class ArtifactsApi:
    """Kept artifacts on Slice Cloud (console keys). None of these is charged."""

    def __init__(self, client: Slice) -> None:
        self._client = client

    def list(
        self, *, run_id: str | None = None, before: str | None = None, limit: int | None = None
    ) -> KeptArtifactPage:
        """Recent kept artifacts, newest first. Needs ``artifacts:read``."""
        if run_id is not None:
            _id(run_id, "a run id")
        return self._client._remote("artifacts.list").list_artifacts(
            {"runId": run_id, "before": before, "limit": limit}
        )

    def list_run(self, run_id: str) -> builtins.list[KeptArtifact]:
        """One run's kept artifacts (``run_id`` is the call's ``request_id``). Needs ``artifacts:read``."""
        return self._client._remote("artifacts.list_run").list_run_artifacts(_id(run_id, "a run id"))

    def download(self, artifact_id: str) -> bytes:
        """The bytes of a kept artifact. Needs ``artifacts:read``."""
        return self._client._remote("artifacts.download").download_artifact(_id(artifact_id, "an artifact id"))

    def delete(self, artifact_id: str) -> bool:
        """Deletes one kept artifact; False when it did not exist. Needs ``artifacts:delete``."""
        return self._client._remote("artifacts.delete").delete_artifact(_id(artifact_id, "an artifact id"))

    def delete_run(self, run_id: str) -> int:
        """Deletes a run's kept artifacts and returns how many. Needs ``artifacts:delete``."""
        return self._client._remote("artifacts.delete_run").delete_run_artifacts(_id(run_id, "a run id"))


class Slice:
    """A Slice client.

    Mode selection:

    1. ``local=True`` forces local mode.
    2. Otherwise Slice Cloud when ``api_key`` or ``SLICE_API_KEY`` is set.
    3. Otherwise local mode: a ``slice mcp`` process on this machine (``pip install "slicevm[local]"``).

    Use it as a context manager, or call :meth:`close` (it stops the local process).
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        local: bool = False,
        binary_path: str | os.PathLike[str] | None = None,
        local_args: Sequence[str] = (),
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> None:
        """
        Args:
            api_key: Slice Cloud API key. Falls back to ``SLICE_API_KEY``.
            base_url: Slice Cloud origin.
            local: force local mode even when an API key is available.
            binary_path: local mode: the ``slice`` binary. Default ``SLICE_BINARY_PATH``, then ``slicevm-cli``.
            local_args: local mode: extra ``slice mcp`` flags for the whole process, for example
                ``["--allow-net=api.example.com", "--audit-egress=sk_live_123"]``.
            timeout_ms: per-request timeout in milliseconds.
        """
        key = api_key if api_key is not None else os.environ.get("SLICE_API_KEY")
        self._backend: LocalBackend | RemoteBackend
        if not local and key:
            self._backend = RemoteBackend(key, base_url, timeout_ms)
        else:
            self._backend = LocalBackend(binary_path, list(local_args), timeout_ms)
        self._closed = False
        self._close_lock = threading.Lock()
        self.functions = FunctionsApi(self)
        self.artifacts = ArtifactsApi(self)

    @property
    def mode(self) -> Literal["local", "remote"]:
        return "remote" if isinstance(self._backend, RemoteBackend) else "local"

    def _ensure_open(self) -> None:
        if self._closed:
            raise SliceApiError("unsupported", "client is closed")

    def _remote(self, what: str) -> RemoteBackend:
        self._ensure_open()
        if not isinstance(self._backend, RemoteBackend):
            raise SliceApiError("unsupported", f"{what} needs Slice Cloud (set api_key or SLICE_API_KEY)")
        return self._backend

    def eval_sandbox(
        self,
        code: str,
        *,
        fuel: int | None = None,
        memory_kb: int | None = None,
        timeout_ms: int | None = None,
        allow_net: Sequence[str] | None = None,
        audit_egress: Sequence[str] | None = None,
        deterministic_seed: int | None = None,
        checkpoints: bool | None = None,
        artifacts: ArtifactsMode | None = None,
        cas_digest: str | None = None,
    ) -> EvalResult:
        """Runs JavaScript or TypeScript in a fresh sandbox.

        Args:
            code: the source; the result is the value of a top-level ``return`` or of the last expression.
            fuel: guest steps and work inside built-ins. Slice Cloud: default and maximum are the plan's.
                Local: default 25,000,000.
            memory_kb: memory cage in KB. Slice Cloud: the plan's. Local: default 8,192.
            timeout_ms: wall-clock limit of the run (not the client's request timeout).
            allow_net: hosts the code may reach (``host`` or ``host:port``). Default none.
            audit_egress: secrets blocked in any outgoing request, raw or Base64.
            deterministic_seed: seeds the PRNG and the virtual clock.
            checkpoints: allow ``Slice.checkpoint()`` / ``Slice.restore()``. Default True.
            artifacts: what happens to files written under /artifacts (see :data:`ArtifactsMode`).
            cas_digest: a bundle uploaded with :meth:`upload_cas` (Slice Cloud only).
        """
        self._ensure_open()
        if not isinstance(code, str) or not code:
            raise SliceApiError("bad_request", "code must be a non-empty string")
        options: dict[str, Any] = {
            "fuel": fuel,
            "memoryKb": memory_kb,
            "timeoutMs": timeout_ms,
            "allowNet": list(allow_net) if allow_net is not None else None,
            "auditEgress": list(audit_egress) if audit_egress is not None else None,
            "deterministicSeed": deterministic_seed,
            "checkpoints": checkpoints,
            "artifacts": artifacts,
            "casDigest": cas_digest,
        }
        return self._backend.eval_sandbox(code, {k: v for k, v in options.items() if v is not None})

    def upload_cas(self, data: bytes | bytearray | memoryview) -> CasUploadResult:
        """Uploads a ``.cas`` bundle made by ``slice pack``. Slice Cloud only."""
        self._ensure_open()
        if not isinstance(self._backend, RemoteBackend):
            raise SliceApiError(
                "unsupported", "upload_cas is only available on Slice Cloud (set api_key or SLICE_API_KEY)"
            )
        return self._backend.upload_cas(bytes(data))

    def close(self) -> None:
        """Releases resources (stops the local ``slice mcp`` process). Safe to call twice."""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        self._backend.close()

    def __enter__(self) -> Slice:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"Slice(mode={self.mode!r}{', closed' if self._closed else ''})"
