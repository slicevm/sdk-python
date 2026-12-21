"""Result types: the wire shapes of docs/architecture/01-api-contract.md with snake_case names.

Every result keeps the JSON it was built from in ``raw`` (camelCase, as on the wire).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ArtifactsMode = bool | Literal["inline", "store", "none"]
"""``True`` (default): files under /artifacts come back and, on Slice Cloud with a console key, are
kept (1, 7 or 30 days by plan). ``"inline"``: returned, not kept. ``"store"``: must be kept.
``False`` or ``"none"``: /artifacts is unavailable. Local mode: ``True`` or ``False``."""


def _int(v: Any, default: int = 0) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def _float(v: Any, default: float = 0.0) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def _str_or_none(v: Any) -> str | None:
    return v if isinstance(v, str) else None


def _list(v: Any) -> list[Any]:
    return list(v) if isinstance(v, list) else []


@dataclass(frozen=True)
class ServerTimingEntry:
    """One metric of a ``Server-Timing`` header; ``dur`` in milliseconds as sent."""

    name: str
    dur: float | None = None
    desc: str | None = None


@dataclass(frozen=True)
class SandboxTelemetry:
    cold_boot_us: float
    """Isolate spawn time."""
    cas_mmap_us: float
    """.cas archive mmap and index time (0 without a CAS digest)."""
    vm_exec_us: float
    """Bytecode execution time."""
    rollback_us: float
    """Mean checkpoint restore time (0 without rollbacks)."""
    total_us: float
    """Full server-side handling time."""
    fuel_consumed: int
    child_fuel_used: int
    """Part of ``fuel_consumed`` used by nested ``Slice.evalSandbox`` children."""
    peak_memory_kb: float
    mpk_domain: str
    """For example ``"pkey_02"``, or ``"none"`` without Intel MPK (always ``"none"`` locally)."""
    checkpoints: int
    rollbacks: int

    @classmethod
    def from_wire(cls, d: Any) -> SandboxTelemetry:
        d = d if isinstance(d, dict) else {}
        return cls(
            cold_boot_us=_float(d.get("coldBootUs")),
            cas_mmap_us=_float(d.get("casMmapUs")),
            vm_exec_us=_float(d.get("vmExecUs")),
            rollback_us=_float(d.get("rollbackUs")),
            total_us=_float(d.get("totalUs")),
            fuel_consumed=_int(d.get("fuelConsumed")),
            child_fuel_used=_int(d.get("childFuelUsed")),
            peak_memory_kb=_float(d.get("peakMemoryKb")),
            mpk_domain=d.get("mpkDomain") if isinstance(d.get("mpkDomain"), str) else "none",
            checkpoints=_int(d.get("checkpoints")),
            rollbacks=_int(d.get("rollbacks")),
        )


@dataclass(frozen=True)
class Artifact:
    """A file the run wrote under /artifacts. ``data`` is the bytes in Base64."""

    name: str
    """Path relative to /artifacts with forward slashes, for example ``charts/revenue.png``."""
    size: int
    content_type: str
    sha256: str
    data: str
    id: str | None = None
    """Kept on Slice Cloud: ``art_`` plus 32 hex."""
    url: str | None = None
    """Kept: a signed download link, valid until ``url_expires_at`` (15 minutes)."""
    url_expires_at: str | None = None
    expires_at: str | None = None
    """Kept: when the file is deleted."""

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> Artifact:
        return cls(
            name=str(d.get("name", "")),
            size=_int(d.get("size")),
            content_type=str(d.get("contentType", "application/octet-stream")),
            sha256=str(d.get("sha256", "")),
            data=str(d.get("data", "")),
            id=_str_or_none(d.get("id")),
            url=_str_or_none(d.get("url")),
            url_expires_at=_str_or_none(d.get("urlExpiresAt")),
            expires_at=_str_or_none(d.get("expiresAt")),
        )


@dataclass(frozen=True)
class SkippedArtifact:
    """A file under /artifacts that was not returned, and why
    (``symlink``, ``tooLarge``, ``overTotal``, ``tooMany``, ``pathTooLong``, ``auditedSecret``)."""

    path: str
    reason: str


@dataclass(frozen=True)
class ArtifactLimits:
    max_files: int
    max_file_bytes: int
    max_total_bytes: int


@dataclass(frozen=True)
class Limits:
    """The fuel, memory and time the run got after defaults and plan caps (Slice Cloud)."""

    fuel: int
    memory_kb: int
    timeout_ms: int
    artifacts: ArtifactLimits | None = None

    @classmethod
    def from_wire(cls, d: Any) -> Limits | None:
        if not isinstance(d, dict):
            return None
        a = d.get("artifacts")
        return cls(
            fuel=_int(d.get("fuel")),
            memory_kb=_int(d.get("memoryKb")),
            timeout_ms=_int(d.get("timeoutMs")),
            artifacts=ArtifactLimits(_int(a.get("maxFiles")), _int(a.get("maxFileBytes")), _int(a.get("maxTotalBytes")))
            if isinstance(a, dict)
            else None,
        )


@dataclass(frozen=True)
class LimitsCapped:
    """Requested limits that were above the plan and were reduced, as asked."""

    fuel: int | None = None
    memory_kb: int | None = None
    timeout_ms: int | None = None

    @classmethod
    def from_wire(cls, d: Any) -> LimitsCapped | None:
        if not isinstance(d, dict):
            return None
        return cls(
            fuel=d.get("fuel") if isinstance(d.get("fuel"), int) else None,
            memory_kb=d.get("memoryKb") if isinstance(d.get("memoryKb"), int) else None,
            timeout_ms=d.get("timeoutMs") if isinstance(d.get("timeoutMs"), int) else None,
        )


@dataclass(frozen=True)
class EvalResult:
    """One sandbox run (``SandboxResult`` plus transport metadata)."""

    ok: bool
    stdout: list[str]
    result: Any
    """The value of a top-level ``return`` or of the last expression, parsed as JSON when possible."""
    violation: str | None
    """For example ``"CpuFuelExhausted: ..."`` when a sandbox limit or refusal stopped the run."""
    telemetry: SandboxTelemetry
    exit_code: int | None = None
    """Set when the code called ``process.exit(n)`` or set ``process.exitCode``."""
    limits: Limits | None = None
    limits_capped: LimitsCapped | None = None
    denied_capabilities: list[str] = field(default_factory=list)
    """Capability attempts the sandbox refused, including ones the code caught."""
    artifacts: list[Artifact] = field(default_factory=list)
    skipped_artifacts: list[SkippedArtifact] = field(default_factory=list)
    artifacts_not_kept: str | None = None
    """Why the files came back inline only and were not kept (for example ``quota``)."""
    request_id: str | None = None
    """``X-Slice-Request-Id`` on Slice Cloud; ``local_<n>`` in local mode."""
    server_timing: list[ServerTimingEntry] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The result as JSON, camelCase, as the API sends it."""

    @staticmethod
    def _fields(body: dict[str, Any], request_id: str | None, server_timing: list[ServerTimingEntry]) -> dict[str, Any]:
        exit_code = body.get("exitCode")
        return {
            "ok": bool(body.get("ok")),
            "stdout": [str(s) for s in _list(body.get("stdout"))],
            "result": body.get("result"),
            "violation": _str_or_none(body.get("violation")),
            "telemetry": SandboxTelemetry.from_wire(body.get("telemetry")),
            "exit_code": exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None,
            "limits": Limits.from_wire(body.get("limits")),
            "limits_capped": LimitsCapped.from_wire(body.get("limitsCapped")),
            "denied_capabilities": [str(s) for s in _list(body.get("deniedCapabilities"))],
            "artifacts": [Artifact.from_wire(a) for a in _list(body.get("artifacts")) if isinstance(a, dict)],
            "skipped_artifacts": [
                SkippedArtifact(str(s.get("path", "")), str(s.get("reason", "")))
                for s in _list(body.get("skippedArtifacts"))
                if isinstance(s, dict)
            ],
            "artifacts_not_kept": _str_or_none(body.get("artifactsNotKept")),
            "request_id": request_id,
            "server_timing": server_timing,
            "raw": body,
        }

    @classmethod
    def from_wire(
        cls, body: dict[str, Any], request_id: str | None = None, server_timing: list[ServerTimingEntry] | None = None
    ) -> EvalResult:
        return cls(**cls._fields(body, request_id, server_timing or []))


@dataclass(frozen=True)
class FunctionRef:
    name: str
    version: int


@dataclass(frozen=True)
class InvokeResult(EvalResult):
    """A function run: the eval result plus which function and version ran."""

    function: FunctionRef | None = None

    @classmethod
    def from_wire(
        cls, body: dict[str, Any], request_id: str | None = None, server_timing: list[ServerTimingEntry] | None = None
    ) -> InvokeResult:
        fn = body.get("function")
        ref = FunctionRef(str(fn.get("name", "")), _int(fn.get("version"))) if isinstance(fn, dict) else None
        return cls(**cls._fields(body, request_id, server_timing or []), function=ref)


@dataclass(frozen=True)
class RunArtifact:
    id: str
    name: str
    content_type: str
    size: int
    expires_at: str


@dataclass(frozen=True)
class FunctionRun:
    """One row of a function's run log."""

    at: str
    run_id: str
    version: int
    via: str
    """``http``, ``console``, ``schedule``, ``mcp:<server id>`` or ``script:<server id>``."""
    key: str
    """The calling key's name, ``console`` or ``schedule``."""
    ok: bool
    stopped: bool
    ms: float
    vm_ms: float
    fuel: int
    mem_kb: float
    error: str | None
    input: Any
    artifacts: list[RunArtifact]

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> FunctionRun:
        return cls(
            at=str(d.get("at", "")),
            run_id=str(d.get("runId", "")),
            version=_int(d.get("version")),
            via=str(d.get("via", "")),
            key=str(d.get("key", "")),
            ok=bool(d.get("ok")),
            stopped=bool(d.get("stopped")),
            ms=_float(d.get("ms")),
            vm_ms=_float(d.get("vmMs")),
            fuel=_int(d.get("fuel")),
            mem_kb=_float(d.get("memKb")),
            error=_str_or_none(d.get("error")),
            input=d.get("input"),
            artifacts=[
                RunArtifact(
                    str(a.get("id", "")),
                    str(a.get("name", "")),
                    str(a.get("contentType", "")),
                    _int(a.get("size")),
                    str(a.get("expiresAt", "")),
                )
                for a in _list(d.get("artifacts"))
                if isinstance(a, dict)
            ],
        )


@dataclass(frozen=True)
class FunctionRunPage:
    runs: list[FunctionRun]
    next: str | None
    """Pass as ``before`` for the next page; None on the last one."""
    retention_days: int
    log_inputs: bool
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> FunctionRunPage:
        return cls(
            runs=[FunctionRun.from_wire(r) for r in _list(d.get("runs")) if isinstance(r, dict)],
            next=_str_or_none(d.get("next")),
            retention_days=_int(d.get("retentionDays")),
            log_inputs=bool(d.get("logInputs")),
            raw=d,
        )


@dataclass(frozen=True)
class KeptArtifact:
    """A kept artifact as listed (no bytes; fetch them with ``artifacts.download``)."""

    id: str
    run_id: str
    source: str
    """``eval``, ``fn:<name>`` or ``mcp:<server id>``."""
    name: str
    size: int
    content_type: str
    sha256: str
    created_at: str
    expires_at: str
    url: str
    url_expires_at: str

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> KeptArtifact:
        return cls(
            id=str(d.get("id", "")),
            run_id=str(d.get("runId", "")),
            source=str(d.get("source", "")),
            name=str(d.get("name", "")),
            size=_int(d.get("size")),
            content_type=str(d.get("contentType", "")),
            sha256=str(d.get("sha256", "")),
            created_at=str(d.get("createdAt", "")),
            expires_at=str(d.get("expiresAt", "")),
            url=str(d.get("url", "")),
            url_expires_at=str(d.get("urlExpiresAt", "")),
        )


@dataclass(frozen=True)
class KeptArtifactPage:
    artifacts: list[KeptArtifact]
    next_before: str | None
    """Pass as ``before`` for the next page; None on the last one."""

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> KeptArtifactPage:
        return cls(
            artifacts=[KeptArtifact.from_wire(a) for a in _list(d.get("artifacts")) if isinstance(a, dict)],
            next_before=_str_or_none(d.get("nextBefore")),
        )


SecretMode = Literal["egress", "code"]


@dataclass(frozen=True)
class Secret:
    """An account secret as listed. The value is write-only: no call returns it."""

    name: str
    """The variable the code reads as ``process.env.NAME``."""
    hosts: list[str]
    """The exact hosts the value may be sent to (1 to 5)."""
    mode: SecretMode
    """``egress``: the code sees a stand-in and the value is put in only on requests to ``hosts``.
    ``code``: the code reads the value."""
    created_at: str
    updated_at: str
    last_used_at: str | None
    """Last run that used it (None when never used)."""
    used_by: list[str]
    """Functions bound to it."""

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> Secret:
        return cls(
            name=str(d.get("name", "")),
            hosts=[str(h) for h in _list(d.get("hosts"))],
            mode="code" if d.get("mode") == "code" else "egress",
            created_at=str(d.get("createdAt", "")),
            updated_at=str(d.get("updatedAt", "")),
            last_used_at=_str_or_none(d.get("lastUsedAt")),
            used_by=[str(f) for f in _list(d.get("usedBy"))],
        )


@dataclass(frozen=True)
class SecretList:
    secrets: list[Secret]
    limit: int
    """The plan's limit on secrets."""
    enabled: bool
    """False when secrets are not available to the account."""

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> SecretList:
        return cls(
            secrets=[Secret.from_wire(s) for s in _list(d.get("secrets")) if isinstance(s, dict)],
            limit=_int(d.get("limit")),
            enabled=bool(d.get("enabled")),
        )


@dataclass(frozen=True)
class SecretSetResult:
    secret: Secret
    created: bool
    """True when the secret was new."""

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> SecretSetResult:
        raw = d.get("secret")
        return cls(secret=Secret.from_wire(raw if isinstance(raw, dict) else {}), created=bool(d.get("created")))


@dataclass(frozen=True)
class ScheduleRun:
    """A schedule's last run."""

    at: str
    run_id: str | None
    status: str
    """``ok``, ``error``, ``stopped`` or ``skipped:<reason>``."""
    error: str | None


@dataclass(frozen=True)
class Schedule:
    """A function's schedule: a cron in UTC with a fixed input."""

    id: str
    """``sch_`` and 16 characters."""
    function: str
    """The function it runs."""
    cron: str
    """Five fields in UTC, or ``@hourly``, ``@daily``, ``@weekly``, ``@monthly``."""
    description: str
    """The cron in words, for example ``every Monday to Friday at 09:00 UTC``."""
    input: Any
    """The fixed input each run gets (None when none)."""
    enabled: bool
    paused_reason: Literal["failures", "plan"] | None
    """Why it is off: ``failures`` (it paused itself), ``plan`` (the plan no longer allows it), or None."""
    pause_after: int
    """Failed runs in a row that pause it: 0 (never) to 100, default 3."""
    failures: int
    """Failed runs in a row so far."""
    next: list[str]
    """The next three runs (ISO 8601), empty while it is off."""
    last_run: ScheduleRun | None
    created_at: str
    updated_at: str
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> Schedule:
        reason = d.get("pausedReason")
        last = d.get("lastRun")
        return cls(
            id=str(d.get("id", "")),
            function=str(d.get("function", "")),
            cron=str(d.get("cron", "")),
            description=str(d.get("description", "")),
            input=d.get("input"),
            enabled=bool(d.get("enabled")),
            paused_reason=reason if reason in ("failures", "plan") else None,
            pause_after=_int(d.get("pauseAfter"), 3),
            failures=_int(d.get("failures")),
            next=[str(t) for t in _list(d.get("next"))],
            last_run=ScheduleRun(
                at=str(last.get("at", "")),
                run_id=_str_or_none(last.get("runId")),
                status=str(last.get("status", "")),
                error=_str_or_none(last.get("error")),
            )
            if isinstance(last, dict)
            else None,
            created_at=str(d.get("createdAt", "")),
            updated_at=str(d.get("updatedAt", "")),
            raw=d,
        )


@dataclass(frozen=True)
class ScheduleLimits:
    """The plan's schedule limits and how many the account has."""

    schedules: int
    min_interval_minutes: int
    """The shortest interval the plan allows between two runs."""
    used: int


@dataclass(frozen=True)
class ScheduleList:
    schedules: list[Schedule]
    limits: ScheduleLimits | None
    """Set when listing one function's schedules."""

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> ScheduleList:
        lim = d.get("limits")
        return cls(
            schedules=[Schedule.from_wire(s) for s in _list(d.get("schedules")) if isinstance(s, dict)],
            limits=ScheduleLimits(
                schedules=_int(lim.get("schedules")),
                min_interval_minutes=_int(lim.get("minIntervalMinutes")),
                used=_int(lim.get("used")),
            )
            if isinstance(lim, dict)
            else None,
        )


@dataclass(frozen=True)
class CronPreview:
    """A cron in words, its next runs and whether the plan allows it (``schedules.preview``)."""

    valid: bool
    error: str | None
    """Why the cron is not valid (None when it is)."""
    cron: str
    description: str
    next: list[str]
    """The next three runs (ISO 8601)."""
    shortest_interval_minutes: int | None
    """The shortest gap between two runs (None when it runs once a year or less)."""
    allowed: bool
    """Whether the account's plan allows this interval."""
    min_interval_minutes: int | None
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> CronPreview:
        def int_or_none(v: Any) -> int | None:
            return _int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

        return cls(
            valid=bool(d.get("valid")),
            error=_str_or_none(d.get("error")),
            cron=str(d.get("cron", "")),
            description=str(d.get("description", "")),
            next=[str(t) for t in _list(d.get("next"))],
            shortest_interval_minutes=int_or_none(d.get("shortestIntervalMinutes")),
            allowed=bool(d.get("allowed")),
            min_interval_minutes=int_or_none(d.get("minIntervalMinutes")),
            raw=d,
        )


@dataclass(frozen=True)
class CasUploadResult:
    cas_digest: str
    bytes: int
    modules: int

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> CasUploadResult:
        return cls(cas_digest=str(d.get("casDigest", "")), bytes=_int(d.get("bytes")), modules=_int(d.get("modules")))
