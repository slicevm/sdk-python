from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest

from slicevm import (
    Artifact,
    EvalResult,
    SliceApiError,
    artifact_bytes,
    artifact_text,
    parse_server_timing,
    save_artifacts,
)
from slicevm.errors import code_for_status, is_api_error_code
from slicevm.local import classify_violation
from slicevm.tool import ToolFile, ToolRun, default_description, image_files, summary, tool_run


def art(name: str, data: bytes, content_type: str = "text/plain") -> Artifact:
    return Artifact(name, len(data), content_type, hashlib.sha256(data).hexdigest(), base64.b64encode(data).decode())


def test_server_timing_contract_example() -> None:
    entries = parse_server_timing(
        'boot;dur=0.00099;desc="Cold Boot", vm;dur=0.0215;desc="VM Execution", total;dur=0.0312'
    )
    assert [(e.name, e.dur, e.desc) for e in entries] == [
        ("boot", 0.00099, "Cold Boot"),
        ("vm", 0.0215, "VM Execution"),
        ("total", 0.0312, None),
    ]


def test_server_timing_edge_cases() -> None:
    assert parse_server_timing(None) == []
    assert parse_server_timing("") == []
    quoted = parse_server_timing('a;desc="x, y; z";dur=1 , b ; desc = plain ')
    assert [(e.name, e.dur, e.desc) for e in quoted] == [("a", 1.0, "x, y; z"), ("b", None, "plain")]
    first = parse_server_timing("m;dur=1;dur=2;desc=a;desc=b, n")
    assert [(e.name, e.dur, e.desc) for e in first] == [("m", 1.0, "a"), ("n", None, None)]
    bad = parse_server_timing('ok;dur=abc, ;dur=1, "q";dur=1, x;dur=inf, y;dur=, z;dur=bad;dur=3')
    assert [(e.name, e.dur) for e in bad] == [("ok", None), ("x", None), ("y", None), ("z", 3.0)]


def test_error_codes() -> None:
    assert code_for_status(404) == "not_found"
    assert code_for_status(418) == "internal"
    assert is_api_error_code("rate_limited") and not is_api_error_code("timeout")
    err = SliceApiError("timeout", "slow", 0, None)
    assert str(err) == "slow" and "timeout" in repr(err)


def test_violations_are_classified_like_the_hosted_api() -> None:
    assert classify_violation(
        "Resource Cage Exhausted: exceeded deterministic CPU instruction fuel limit (1000 ops)"
    ).startswith("CpuFuelExhausted: ")
    assert classify_violation("EgressDlpViolation: already classified") == "EgressDlpViolation: already classified"
    assert classify_violation("something new").startswith("SandboxViolation: ")


def test_artifact_helpers_and_save(tmp_path: Path) -> None:
    a = art("data/rows.csv", b"a,b\n")
    assert artifact_bytes(a) == b"a,b\n"
    assert artifact_text(a) == "a,b\n"
    written = save_artifacts([a, art("top.txt", b"x")], tmp_path)
    assert (tmp_path / "data" / "rows.csv").read_bytes() == b"a,b\n"
    assert len(written) == 2
    result = EvalResult.from_wire(
        {
            "ok": True,
            "artifacts": [{"name": "r.txt", "size": 1, "contentType": "text/plain", "sha256": "", "data": "eA=="}],
        }
    )
    assert save_artifacts(result, tmp_path / "r")[0].read_bytes() == b"x"
    for bad in ("../escape.txt", "/abs.txt", "a\\b.txt", "c:x.txt", "a//b", "./a"):
        with pytest.raises(SliceApiError) as err:
            save_artifacts([art(bad, b"x")], tmp_path)
        assert err.value.code == "bad_request"


def test_tool_summary_matches_the_npm_integrations() -> None:
    res = EvalResult.from_wire(
        {
            "ok": False,
            "stdout": ["x" * 30],
            "result": None,
            "violation": "CpuFuelExhausted: fuel",
            "exitCode": 2,
            "deniedCapabilities": ["net"],
            "artifacts": [
                {"name": "c.png", "size": 3, "contentType": "image/png", "sha256": "s", "data": "AAAA"},
                {"name": "d.csv", "size": 1, "contentType": "text/csv", "sha256": "s", "data": "eA=="},
            ],
            "skippedArtifacts": [{"path": "k", "reason": "auditedSecret"}],
        },
        request_id="req_9",
    )
    run = tool_run(res)
    assert run.run_id == "req_9"
    out = json.loads(summary(run, max_output_chars=10))
    assert out == {
        "ok": False,
        "result": None,
        "stdout": "xxxxxxxxxx\n[20 more characters cut]",
        "error": "CpuFuelExhausted: fuel",
        "exitCode": 2,
        "deniedCapabilities": ["net"],
        "files": [
            {"name": "c.png", "size": 3, "contentType": "image/png"},
            {"name": "d.csv", "size": 1, "contentType": "text/csv"},
        ],
        "skippedFiles": [{"path": "k", "reason": "auditedSecret"}],
    }
    assert [f.name for f in image_files(run)] == ["c.png"]
    plain = summary(
        ToolRun(ok=True, result=2, stdout=[], error=None, artifacts=[ToolFile("a", 1, "text/plain", "s", "")])
    )
    assert json.loads(plain) == {
        "ok": True,
        "result": 2,
        "stdout": "",
        "files": [{"name": "a", "size": 1, "contentType": "text/plain"}],
    }
    assert "There is no network access." in default_description()
    assert "limited to api.example.com" in default_description(["api.example.com"])
    assert "environment holds" not in default_description(["api.example.com"])
    assert "The environment holds only process.env.A, process.env.B: " in default_description(["h"], ["A", "B"])
