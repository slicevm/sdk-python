"""asyncio client: the same methods as :class:`slicevm.Slice`, as coroutines.

Each call runs the synchronous client in a worker thread.
Calls on one client may run concurrently; in local mode one ``slice mcp`` process answers them in
turn, as it does for the npm SDK.
"""

from __future__ import annotations

import asyncio
import builtins
import inspect
import os
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any, Literal

from .client import DEFAULT_TIMEOUT_MS, UNSET, HostCallHandler, Slice
from .remote import DEFAULT_BASE_URL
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


class AsyncFunctionsApi:
    def __init__(self, client: Slice) -> None:
        self._client = client

    async def invoke(self, name: str, input: Any = None, *, artifacts: ArtifactsMode | None = None) -> InvokeResult:
        return await asyncio.to_thread(self._client.functions.invoke, name, input, artifacts=artifacts)

    async def runs(
        self,
        name: str,
        *,
        limit: int | None = None,
        before: str | None = None,
        status: Literal["all", "ok", "failed", "stopped"] | None = None,
        via: Literal["all", "http", "console", "schedule", "mcp", "script"] | None = None,
    ) -> FunctionRunPage:
        return await asyncio.to_thread(
            self._client.functions.runs, name, limit=limit, before=before, status=status, via=via
        )


class AsyncArtifactsApi:
    def __init__(self, client: Slice) -> None:
        self._client = client

    async def list(
        self, *, run_id: str | None = None, before: str | None = None, limit: int | None = None
    ) -> KeptArtifactPage:
        return await asyncio.to_thread(self._client.artifacts.list, run_id=run_id, before=before, limit=limit)

    async def list_run(self, run_id: str) -> builtins.list[KeptArtifact]:
        return await asyncio.to_thread(self._client.artifacts.list_run, run_id)

    async def download(self, artifact_id: str) -> bytes:
        return await asyncio.to_thread(self._client.artifacts.download, artifact_id)

    async def delete(self, artifact_id: str) -> bool:
        return await asyncio.to_thread(self._client.artifacts.delete, artifact_id)

    async def delete_run(self, run_id: str) -> int:
        return await asyncio.to_thread(self._client.artifacts.delete_run, run_id)


class AsyncSecretsApi:
    def __init__(self, client: Slice) -> None:
        self._client = client

    async def list(self) -> SecretList:
        return await asyncio.to_thread(self._client.secrets.list)

    async def set(
        self,
        name: str,
        *,
        value: str | None = None,
        hosts: Sequence[str] | None = None,
        mode: SecretMode | None = None,
    ) -> SecretSetResult:
        return await asyncio.to_thread(self._client.secrets.set, name, value=value, hosts=hosts, mode=mode)

    async def delete(self, name: str, *, force: bool = False) -> bool:
        return await asyncio.to_thread(self._client.secrets.delete, name, force=force)


class AsyncSchedulesApi:
    def __init__(self, client: Slice) -> None:
        self._client = client

    async def list(self, function: str | None = None) -> ScheduleList:
        return await asyncio.to_thread(self._client.schedules.list, function)

    async def create(
        self,
        function: str,
        *,
        cron: str,
        input: Any = UNSET,
        enabled: bool | None = None,
        pause_after: int | None = None,
    ) -> Schedule:
        return await asyncio.to_thread(
            self._client.schedules.create, function, cron=cron, input=input, enabled=enabled, pause_after=pause_after
        )

    async def update(
        self,
        schedule_id: str,
        *,
        cron: str | None = None,
        input: Any = UNSET,
        enabled: bool | None = None,
        pause_after: int | None = None,
    ) -> Schedule:
        return await asyncio.to_thread(
            self._client.schedules.update,
            schedule_id,
            cron=cron,
            input=input,
            enabled=enabled,
            pause_after=pause_after,
        )

    async def delete(self, schedule_id: str) -> bool:
        return await asyncio.to_thread(self._client.schedules.delete, schedule_id)

    async def preview(self, cron: str) -> CronPreview:
        return await asyncio.to_thread(self._client.schedules.preview, cron)


def _on_loop(handler: Any, loop: asyncio.AbstractEventLoop) -> Any:
    """Runs a coroutine handler on ``loop`` (the caller's) from the host call's thread, so it can
    share that loop's clients and sessions. Plain functions run on the host call's thread."""
    if not callable(handler):
        return handler  # Rejected by Slice.eval_sandbox with bad_request.

    def call(payload: Any) -> Any:
        result = handler(payload)
        if inspect.isawaitable(result):
            return asyncio.run_coroutine_threadsafe(_awaited(result), loop).result()
        return result

    return call


async def _awaited(value: Any) -> Any:
    return await value


class AsyncSlice:
    """The async client. Takes the same arguments as :class:`slicevm.Slice`; use ``async with``."""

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
        self.sync = Slice(
            api_key=api_key,
            base_url=base_url,
            local=local,
            binary_path=binary_path,
            local_args=local_args,
            timeout_ms=timeout_ms,
        )
        self.functions = AsyncFunctionsApi(self.sync)
        self.artifacts = AsyncArtifactsApi(self.sync)
        self.secrets = AsyncSecretsApi(self.sync)
        self.schedules = AsyncSchedulesApi(self.sync)

    @property
    def mode(self) -> Literal["local", "remote"]:
        return self.sync.mode

    async def eval_sandbox(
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
        """As :meth:`Slice.eval_sandbox`. Coroutine handlers in ``host_calls`` run on this event loop."""
        if host_calls is not None and isinstance(host_calls, Mapping):
            loop = asyncio.get_running_loop()
            host_calls = {name: _on_loop(handler, loop) for name, handler in host_calls.items()}
        return await asyncio.to_thread(
            self.sync.eval_sandbox,
            code,
            fuel=fuel,
            memory_kb=memory_kb,
            timeout_ms=timeout_ms,
            allow_net=allow_net,
            audit_egress=audit_egress,
            deterministic_seed=deterministic_seed,
            checkpoints=checkpoints,
            artifacts=artifacts,
            cas_digest=cas_digest,
            secrets=secrets,
            host_calls=host_calls,
        )

    async def upload_cas(self, data: bytes | bytearray | memoryview) -> CasUploadResult:
        return await asyncio.to_thread(self.sync.upload_cas, data)

    async def close(self) -> None:
        await asyncio.to_thread(self.sync.close)

    async def __aenter__(self) -> AsyncSlice:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self.close()
