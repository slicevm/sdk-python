"""Python SDK for Slice sandboxes: run untrusted JavaScript and TypeScript locally through the
slice binary, or on Slice Cloud (api.slicevm.com).

    from slicevm import Slice

    with Slice() as slice:
        res = slice.eval_sandbox("const xs: number[] = [10, 20, 30]; xs.reduce((a, b) => a + b, 0)")
        print(res.result)  # 60
"""

from ._version import __version__
from .aio import AsyncSlice
from .artifacts import artifact_bytes, artifact_text, save_artifacts
from .client import ArtifactsApi, FunctionsApi, HostCallHandler, SchedulesApi, SecretsApi, Slice
from .errors import ApiErrorCode, ClientErrorCode, SliceApiError, SliceErrorCode
from .server_timing import parse_server_timing
from .types import (
    Artifact,
    ArtifactLimits,
    ArtifactsMode,
    CasUploadResult,
    CronPreview,
    EvalResult,
    FunctionRef,
    FunctionRun,
    FunctionRunPage,
    InvokeResult,
    KeptArtifact,
    KeptArtifactPage,
    Limits,
    LimitsCapped,
    RunArtifact,
    SandboxTelemetry,
    Schedule,
    ScheduleLimits,
    ScheduleList,
    ScheduleRun,
    Secret,
    SecretList,
    SecretMode,
    SecretSetResult,
    ServerTimingEntry,
    SkippedArtifact,
)

__all__ = [
    "ApiErrorCode",
    "Artifact",
    "ArtifactLimits",
    "ArtifactsApi",
    "ArtifactsMode",
    "AsyncSlice",
    "CasUploadResult",
    "ClientErrorCode",
    "CronPreview",
    "EvalResult",
    "FunctionRef",
    "FunctionRun",
    "FunctionRunPage",
    "FunctionsApi",
    "HostCallHandler",
    "InvokeResult",
    "KeptArtifact",
    "KeptArtifactPage",
    "Limits",
    "LimitsCapped",
    "RunArtifact",
    "SandboxTelemetry",
    "Schedule",
    "ScheduleLimits",
    "ScheduleList",
    "ScheduleRun",
    "SchedulesApi",
    "Secret",
    "SecretList",
    "SecretMode",
    "SecretSetResult",
    "SecretsApi",
    "ServerTimingEntry",
    "SkippedArtifact",
    "Slice",
    "SliceApiError",
    "SliceErrorCode",
    "__version__",
    "artifact_bytes",
    "artifact_text",
    "parse_server_timing",
    "save_artifacts",
]
