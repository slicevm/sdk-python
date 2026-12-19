"""Shared pieces for agent framework tools (slicevm-langchain, slicevm-openai-agents and your own):
the description the model sees and the run summary it gets back, as in the npm integrations."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .types import ArtifactsMode, EvalResult

IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
DEFAULT_MAX_OUTPUT_CHARS = 20_000

INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"code": {"type": "string", "description": "JavaScript or TypeScript source, at most 64 KB."}},
    "required": ["code"],
    "additionalProperties": False,
}


def default_description(allow_net: Sequence[str] | None = None, secrets: Sequence[str] | None = None) -> str:
    net = f"Network access is limited to {', '.join(allow_net)}." if allow_net else "There is no network access."
    # Bound secrets are the only environment the code has; the model sees their names, never values.
    env = (
        " The environment holds only "
        + ", ".join(f"process.env.{n}" for n in secrets)
        + ": API keys that work in requests to their own services. The code sees a stand-in, never the real "
        "value, so use them only in those requests."
        if secrets
        else ""
    )
    return " ".join(
        [
            "Run JavaScript or TypeScript in an isolated Slice sandbox and get the result.",
            "The result is the value of a top-level return statement or of the last expression; "
            "top-level await works (for example return await main();).",
            "console.log output is captured. "
            "Each call starts from a clean state: variables from earlier calls are gone.",
            "Node built-ins (node:crypto, node:zlib, node:buffer, node:util and others) and Web APIs (fetch, URL, "
            "TextEncoder, crypto.subtle) are available. npm packages are not installed: importing or requiring one "
            "fails with a module-not-found error.",
            f"{net} There is no file system, environment or subprocess access, except that files written under "
            "/artifacts with node:fs (charts, CSV, reports) are returned." + env,
            "A refused call throws an error with a code such as ERR_SLICE_NET_DENIED.",
            "Use it for calculations, data processing and anything that needs exact answers.",
        ]
    )


@dataclass(frozen=True)
class EvalSettings:
    """Sandbox limits a tool applies to every call (``None`` keeps the default)."""

    fuel: int | None = None
    memory_kb: int | None = None
    timeout_ms: int | None = None
    allow_net: Sequence[str] | None = None
    audit_egress: Sequence[str] | None = None
    deterministic_seed: int | None = None
    artifacts: ArtifactsMode | None = None
    secrets: Sequence[str] | None = None

    def kwargs(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass(frozen=True)
class ToolFile:
    """A file the code wrote under /artifacts. ``data`` is Base64 and is not sent to the model."""

    name: str
    size: int
    content_type: str
    sha256: str
    data: str
    url: str | None = None


@dataclass(frozen=True)
class ToolRun:
    """The full run, for the application (the model gets :func:`summary`)."""

    ok: bool
    result: Any
    stdout: list[str]
    error: str | None
    """Why the run stopped: an uncaught error or a sandbox limit."""
    exit_code: int | None = None
    denied_capabilities: list[str] = field(default_factory=list)
    artifacts: list[ToolFile] = field(default_factory=list)
    skipped_artifacts: list[dict[str, str]] = field(default_factory=list)
    run_id: str | None = None


def tool_run(res: EvalResult) -> ToolRun:
    return ToolRun(
        ok=res.ok,
        result=res.result,
        stdout=list(res.stdout),
        error=res.violation,
        exit_code=res.exit_code,
        denied_capabilities=list(res.denied_capabilities),
        artifacts=[ToolFile(a.name, a.size, a.content_type, a.sha256, a.data, a.url) for a in res.artifacts],
        skipped_artifacts=[{"path": s.path, "reason": s.reason} for s in res.skipped_artifacts],
        run_id=res.request_id,
    )


def summary(run: ToolRun, max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS) -> str:
    """What the model sees: the run as JSON without file bytes, stdout cut at ``max_output_chars``."""
    stdout = "\n".join(run.stdout)
    if len(stdout) > max_output_chars:
        stdout = f"{stdout[:max_output_chars]}\n[{len(stdout) - max_output_chars} more characters cut]"
    out: dict[str, Any] = {"ok": run.ok, "result": run.result, "stdout": stdout}
    if run.error:
        out["error"] = run.error
    if run.exit_code is not None:
        out["exitCode"] = run.exit_code
    if run.denied_capabilities:
        out["deniedCapabilities"] = run.denied_capabilities
    if run.artifacts:
        out["files"] = [{"name": a.name, "size": a.size, "contentType": a.content_type} for a in run.artifacts]
    if run.skipped_artifacts:
        out["skippedFiles"] = run.skipped_artifacts
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False)


def image_files(run: ToolRun) -> list[ToolFile]:
    """PNG, JPEG, GIF and WebP files of the run."""
    return [a for a in run.artifacts if a.content_type in IMAGE_TYPES]
