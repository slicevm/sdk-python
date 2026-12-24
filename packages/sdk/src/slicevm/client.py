"""The client: :class:`Slice` picks local mode or Slice Cloud exactly as ``createSlice()`` does."""

from __future__ import annotations

import builtins
import json
import os
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from types import TracebackType
from typing import Any, Literal

from .errors import SliceApiError
from .local import LocalBackend
from .remote import DEFAULT_BASE_URL, RemoteBackend
from .types import (
    ArtifactsMode,
    CasUploadResult,
    CronPreview,
    EvalResult,
    FunctionRunPage,
    InvokeResult,
    KeptArtifact,
    KeptArtifactPage,
    Schedule,
    ScheduleList,
    SecretList,
    SecretMode,
    SecretSetResult,
)

DEFAULT_TIMEOUT_MS = 30_000
_SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
MAX_SECRET_BYTES = 4096
_FUNCTION_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_SCHEDULE_ID = re.compile(r"^sch_[a-z2-7]{16}$")
_HOST_CALL_NAME = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")

HostCallHandler = Callable[[Any], Any]
"""A function the code can call with ``Slice.hostCall(name, payload)`` in local mode (runtime
0.18.2). It gets the payload the code sent (``None`` for none) and returns a JSON value; it may be a
coroutine function."""


def _check_host_calls(host_calls: Any) -> dict[str, HostCallHandler]:
    if not isinstance(host_calls, Mapping):
        raise SliceApiError("bad_request", "host_calls must be a mapping of name to function")
    out: dict[str, HostCallHandler] = {}
    for name, handler in host_calls.items():
        if not isinstance(name, str) or not _HOST_CALL_NAME.fullmatch(name):
            raise SliceApiError(
                "bad_request", f"host_calls name {name!r} must be 1 to 128 letters, digits or _ . : / -"
            )
        if not callable(handler):
            raise SliceApiError("bad_request", f"host_calls[{name!r}] must be callable")
        out[name] = handler
    return out


MAX_CRON_LENGTH = 100
MAX_SCHEDULE_INPUT_BYTES = 16 * 1024


class _Unset:
    """Marks an argument that was not passed (``None`` is a valid schedule input)."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Any = _Unset()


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
        via: Literal["all", "http", "console", "schedule", "mcp", "script"] | None = None,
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


def _secret_name(name: object) -> str:
    if not isinstance(name, str) or not _SECRET_NAME.match(name):
        raise SliceApiError(
            "bad_request", f"{name!r} is not a secret name (A to Z, digits and _, starting with a letter, at most 64)"
        )
    return name


class SecretsApi:
    """Account secrets on Slice Cloud (console keys).

    Values are sealed on this machine to the gateway's key before they are sent (with the
    ``cryptography`` package, a dependency of ``slicevm``), and no call returns them. Functions bind
    secrets by name in their settings; a run then gets ``process.env.NAME``.
    """

    def __init__(self, client: Slice) -> None:
        self._client = client

    def list(self) -> SecretList:
        """Names, hosts, modes and use. Needs ``account:read``."""
        return self._client._remote("secrets.list").list_secrets()

    def set(
        self,
        name: str,
        *,
        value: str | None = None,
        hosts: Sequence[str] | None = None,
        mode: SecretMode | None = None,
    ) -> SecretSetResult:
        """Adds a secret or changes one. A new secret needs ``value`` and ``hosts``; a change keeps
        what it leaves out. Values are at most 4096 bytes as UTF-8. Needs ``secrets:write``."""
        name = _secret_name(name)
        if value is not None:
            if not isinstance(value, str) or not value:
                raise SliceApiError("bad_request", "value must be a non-empty string")
            if len(value.encode("utf-8")) > MAX_SECRET_BYTES:
                raise SliceApiError("bad_request", f"value is over {MAX_SECRET_BYTES} bytes")
        host_list: builtins.list[str] | None = None
        if hosts is not None:
            if isinstance(hosts, str) or not all(isinstance(h, str) for h in hosts):
                raise SliceApiError("bad_request", "hosts must be a list of host names")
            host_list = builtins.list(hosts)
        if mode is not None and mode not in ("egress", "code"):
            raise SliceApiError("bad_request", 'mode must be "egress" or "code"')
        if value is None and host_list is None and mode is None:
            raise SliceApiError("bad_request", "secrets.set needs a value, hosts or a mode")
        return self._client._remote("secrets.set").set_secret(name, value, host_list, mode)

    def delete(self, name: str, *, force: bool = False) -> bool:
        """Deletes a secret; False when it did not exist. A secret functions use is ``409 in_use``
        unless ``force`` (their runs then fail with ``secret_missing``). Needs ``secrets:write``."""
        return self._client._remote("secrets.delete").delete_secret(_secret_name(name), bool(force))


def _schedule_id(value: object) -> str:
    if not isinstance(value, str) or not _SCHEDULE_ID.match(value):
        raise SliceApiError("bad_request", f"{value!r} is not a schedule id (sch_...)")
    return value


def _cron(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_CRON_LENGTH:
        raise SliceApiError("bad_request", f"cron must be a non-empty string of at most {MAX_CRON_LENGTH} characters")
    return value


def _schedule_payload(cron: object, input: Any, enabled: object, pause_after: object) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if cron is not None:
        payload["cron"] = _cron(cron)
    if input is not UNSET:
        try:
            text = json.dumps(input, allow_nan=False)
        except (TypeError, ValueError) as err:
            raise SliceApiError("bad_request", f"input must be JSON: {err}") from err
        if len(text.encode("utf-8")) > MAX_SCHEDULE_INPUT_BYTES:
            raise SliceApiError("bad_request", "input is limited to 16 KB of JSON")
        payload["input"] = input
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise SliceApiError("bad_request", "enabled must be True or False")
        payload["enabled"] = enabled
    if pause_after is not None:
        if isinstance(pause_after, bool) or not isinstance(pause_after, int) or not 0 <= pause_after <= 100:
            raise SliceApiError("bad_request", "pause_after must be a whole number from 0 (never pause) to 100")
        payload["pauseAfter"] = pause_after
    return payload


class SchedulesApi:
    """Function schedules on Slice Cloud (console keys): a cron in UTC with a fixed input.

    Each run is an ordinary run of the function's live version: it counts toward the monthly runs
    and shows in the run log with ``via="schedule"``. Plans: Free 1 schedule at most hourly, Pro 5
    every 5 minutes, Growth 20 and Scale 50 every minute; past a limit the call fails with ``limit``.
    None of these calls is charged.
    """

    def __init__(self, client: Slice) -> None:
        self._client = client

    def list(self, function: str | None = None) -> ScheduleList:
        """Every schedule of the account, or one function's with the plan's ``limits``. Needs ``account:read``."""
        fn = None if function is None else _function_name(function)
        return self._client._remote("schedules.list").list_schedules(fn)

    def create(
        self,
        function: str,
        *,
        cron: str,
        input: Any = UNSET,
        enabled: bool | None = None,
        pause_after: int | None = None,
    ) -> Schedule:
        """Adds a schedule to a function. ``cron`` is five fields in UTC (or ``@hourly``, ``@daily``,
        ``@weekly``, ``@monthly``); ``input`` is any JSON, at most 16 KB; ``pause_after`` failed runs
        in a row turn it off (0 never, default 3). Needs ``functions:write``."""
        fn = _function_name(function)
        payload = _schedule_payload(_cron(cron), input, enabled, pause_after)
        return self._client._remote("schedules.create").create_schedule(fn, payload)

    def update(
        self,
        schedule_id: str,
        *,
        cron: str | None = None,
        input: Any = UNSET,
        enabled: bool | None = None,
        pause_after: int | None = None,
    ) -> Schedule:
        """Changes what it is given and keeps the rest; ``input=None`` clears the input. Turning a
        schedule on clears its failure count. Needs ``functions:write``."""
        sid = _schedule_id(schedule_id)
        payload = _schedule_payload(cron, input, enabled, pause_after)
        if not payload:
            raise SliceApiError("bad_request", "schedules.update needs cron, input, enabled or pause_after")
        return self._client._remote("schedules.update").update_schedule(sid, payload)

    def delete(self, schedule_id: str) -> bool:
        """Deletes a schedule; False when it did not exist. Needs ``functions:write``."""
        return self._client._remote("schedules.delete").delete_schedule(_schedule_id(schedule_id))

    def preview(self, cron: str) -> CronPreview:
        """The cron in words, its next three runs and whether the plan allows it. Not stored.
        Needs ``account:read``."""
        return self._client._remote("schedules.preview").preview_cron(_cron(cron))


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
        self.secrets = SecretsApi(self)
        self.schedules = SchedulesApi(self)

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
        secrets: Sequence[str] | None = None,
        host_calls: Mapping[str, HostCallHandler] | None = None,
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
            secrets: names of the account's secrets to bind for this run, at most 16 (Slice Cloud
                only). Each is ``process.env.NAME`` in the code and is sent only to the secret's own
                hosts, which must also be in ``allow_net``. Needs a key with ``secrets:use`` or
                ``secrets:use:<NAME>``.
            host_calls: local mode only (runtime 0.18.2): functions the code may call by name with
                ``Slice.hostCall(name, payload)``, over the ``slice mcp`` stdio pipe. Each gets the
                payload (untrusted input from the code; ``None`` for none) and returns a JSON value,
                which the code receives; an exception rejects the code's call with an ``Error``
                carrying its message. Calls run one at a time on their own thread; the client's
                ``timeout_ms`` bounds the run including time in handlers. Not with
                ``deterministic_seed``. Slice Cloud raises ``unsupported``.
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
            "secrets": list(secrets) if secrets is not None else None,
            "hostCalls": _check_host_calls(host_calls) if host_calls is not None else None,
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
