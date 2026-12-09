"""asyncio client: the same methods as :class:`slicevm.Slice`, as coroutines.

Each call runs the synchronous client in a worker thread, so the package keeps zero dependencies.
Calls on one client may run concurrently; in local mode one ``slice mcp`` process answers them in
turn, as it does for the npm SDK.
"""

from __future__ import annotations

import asyncio
import builtins
import os
from collections.abc import Sequence
from types import TracebackType
from typing import Any, Literal

from .client import DEFAULT_TIMEOUT_MS, Slice
from .remote import DEFAULT_BASE_URL
from .types import (
    ArtifactsMode,
    CasUploadResult,
    EvalResult,
    FunctionRunPage,
    InvokeResult,
    KeptArtifact,
    KeptArtifactPage,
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
        via: Literal["all", "http", "console", "mcp", "script"] | None = None,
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
    ) -> EvalResult:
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
