"""Local mode against a real ``slice`` binary (SLICE_TEST_BINARY), as packages/sdk/test/local.test.mjs
in slicevm/sdk. Skipped without a binary."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from slicevm import Slice, SliceApiError, artifact_bytes, artifact_text, save_artifacts

from .conftest import BINARY, needs_binary, needs_runtime

pytestmark = needs_binary


@pytest.fixture(scope="module")
def s() -> Iterator[Slice]:
    with Slice(local=True, binary_path=BINARY, timeout_ms=20_000, local_args=["--allow-net=example.com"]) as client:
        yield client


def test_evaluates_typescript_and_maps_the_result(s: Slice) -> None:
    assert s.mode == "local"
    res = s.eval_sandbox("const x: number = 21 * 2; console.log('v=' + x); x")
    assert res.ok is True
    assert res.stdout == ["v=42"]
    assert res.result == 42
    assert res.violation is None
    assert res.telemetry.mpk_domain == "none"
    assert res.telemetry.total_us > 0
    assert res.telemetry.vm_exec_us > 0
    assert res.telemetry.peak_memory_kb > 0
    assert res.telemetry.fuel_consumed > 0
    assert res.request_id is not None and re.fullmatch(r"local_\d+", res.request_id)
    assert res.server_timing == []


def test_json_objects_and_raw_strings(s: Slice) -> None:
    assert s.eval_sandbox("JSON.stringify({ a: 1, b: [2] })").result == {"a": 1, "b": [2]}
    assert s.eval_sandbox("'plain text'").result == "plain text"
    assert s.eval_sandbox("({ a: 1, b: [2, 'x'] })").result == {"a": 1, "b": [2, "x"]}
    assert s.eval_sandbox("const r = { n: 1 }; return r;").result == {"n": 1}
    assert s.eval_sandbox("[1, 2, 3].map((n) => n * 2)").result == [2, 4, 6]
    assert s.eval_sandbox("undefined").result is None


def test_concurrent_calls_are_matched_by_id(s: Slice) -> None:
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda i: s.eval_sandbox(f"{i} * 10").result, range(8)))
    assert results == [0, 10, 20, 30, 40, 50, 60, 70]


def test_fuel_exhaustion_is_a_violation_and_the_next_call_works(s: Slice) -> None:
    trapped = s.eval_sandbox("while (true) {}", fuel=1000)
    assert trapped.ok is False
    assert trapped.violation is not None and re.match(r"^CpuFuelExhausted: .*fuel", trapped.violation)
    assert trapped.result is None
    after = s.eval_sandbox("1 + 1")
    assert (after.ok, after.result) == (True, 2)


def test_timeout_ms_ends_a_run_with_wall_clock_exceeded(s: Slice) -> None:
    res = s.eval_sandbox("let i = 0; while (true) { i++ }", fuel=10_000_000_000, timeout_ms=200)
    assert res.ok is False
    assert res.violation is not None and res.violation.startswith("WallClockExceeded: ")
    assert res.result is None


def test_refusals_are_catchable_and_listed(s: Slice) -> None:
    res = s.eval_sandbox('let c = ""; try { await fetch("https://denied.example.org/") } catch (e) { c = e.code } c')
    assert (res.ok, res.result) == (True, "ERR_SLICE_NET_DENIED")
    assert res.denied_capabilities == ["lacks outbound network authority for host 'denied.example.org:443'"]
    uncaught = s.eval_sandbox('await fetch("https://denied.example.org/")')
    assert uncaught.ok is False
    assert uncaught.violation is not None and uncaught.violation.startswith("NetAccessDenied: ")
    assert uncaught.result is None


def test_uncaught_exceptions_and_exit_codes_follow_the_contract(s: Slice) -> None:
    res = s.eval_sandbox('throw new Error("boom")')
    assert (res.ok, res.violation, res.exit_code) == (False, None, None)
    assert "boom" in str(res.result)
    failed = s.eval_sandbox("process.exit(3)")
    assert (failed.ok, failed.exit_code, failed.violation) == (False, 3, None)
    via_property = s.eval_sandbox("process.exitCode = 2; 7")
    assert (via_property.ok, via_property.exit_code, via_property.result) == (False, 2, 7)
    clean = s.eval_sandbox("process.exit(0)")
    assert (clean.ok, clean.exit_code) == (True, 0)
    assert s.eval_sandbox("1").exit_code is None


def test_per_call_allow_net_and_audit_secrets(s: Slice) -> None:
    mock = 'Slice.mockFetch("https://example.com/x", {status:200, body:"ok"}); '
    allowed = s.eval_sandbox(mock + 'Slice.fetchSync("https://example.com/x").status', allow_net=["example.com"])
    assert allowed.result == 200
    blocked = s.eval_sandbox(
        mock + 'Slice.fetchSync("https://example.com/x?k=pw_two_42").status',
        allow_net=["example.com"],
        audit_egress=["pw_one_41", "pw_two_42"],
    )
    assert blocked.ok is False
    assert blocked.violation is not None and blocked.violation.startswith("EgressDlpViolation: ")


def test_seed_checkpoints_and_budgets(s: Slice) -> None:
    a = s.eval_sandbox("Math.random()", deterministic_seed=7)
    b = s.eval_sandbox("Math.random()", deterministic_seed=7)
    assert a.result == b.result
    off = s.eval_sandbox("Slice.checkpoint(); 1", checkpoints=False)
    assert off.ok is False
    assert off.violation is not None and off.violation.startswith("CheckpointDenied: ")
    tt = s.eval_sandbox(
        'Slice.kv.set("a","1"); const id = Slice.checkpoint(); Slice.kv.set("a","2"); Slice.restore(id); Slice.kv.get("a")'
    )
    assert (tt.telemetry.checkpoints, tt.telemetry.rollbacks) == (1, 1)
    big = s.eval_sandbox("let i = 0; while (i < 150000000) i++; i", fuel=200_000_000)
    assert big.ok, big.violation


@needs_runtime("0.15.0")
def test_artifacts_come_back_in_the_hosted_shape(s: Slice, tmp_path: Path) -> None:
    code = " ".join(
        [
            "const fs = require('node:fs');",
            "fs.writeFileSync('/artifacts/chart.png', new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3, 4]));",
            "fs.mkdirSync('/artifacts/data', { recursive: true });",
            "fs.writeFileSync('/artifacts/data/rows.csv', 'a,b;1,2;');",
            "const blob = new Uint8Array(300000); blob[299999] = 7; fs.writeFileSync('/artifacts/blob.bin', blob);",
            "fs.writeFileSync('/artifacts/big.log', 'x'.repeat(300000));",
            "1",
        ]
    )
    res = s.eval_sandbox(code)
    assert res.ok, res.violation or res.result
    assert [(a.name, a.content_type, a.size) for a in res.artifacts] == [
        ("big.log", "text/plain", 300000),
        ("blob.bin", "application/octet-stream", 300000),
        ("chart.png", "image/png", 12),
        ("data/rows.csv", "text/csv", 8),
    ]
    for a in res.artifacts:
        assert hashlib.sha256(artifact_bytes(a)).hexdigest() == a.sha256, a.name
    assert artifact_text(res.artifacts[3]) == "a,b;1,2;"
    assert artifact_bytes(res.artifacts[1])[299999] == 7
    assert res.skipped_artifacts == []
    assert len(save_artifacts(res, tmp_path)) == 4
    assert (tmp_path / "data" / "rows.csv").read_text() == "a,b;1,2;"

    stopped = s.eval_sandbox(
        "require('node:fs').writeFileSync('/artifacts/progress.log', 'step 1'); while (true) {}", fuel=200_000
    )
    assert stopped.violation is not None and stopped.violation.startswith("CpuFuelExhausted: ")
    assert [a.name for a in stopped.artifacts] == ["progress.log"]
    leak = s.eval_sandbox(
        "require('node:fs').writeFileSync('/artifacts/leak.txt', 'tok_local_123456'); 1",
        audit_egress=["tok_local_123456"],
    )
    assert leak.artifacts == []
    assert [(x.path, x.reason) for x in leak.skipped_artifacts] == [("leak.txt", "auditedSecret")]
    assert "artifact:leak.txt" in leak.denied_capabilities
    off = s.eval_sandbox(
        "try { require('node:fs').writeFileSync('/artifacts/x', 'y'); 'wrote' } catch (e) { e.code }", artifacts=False
    )
    assert (off.result, off.artifacts) == ("ERR_SLICE_FS_DENIED", [])
    with pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1", artifacts="store")
    assert err.value.code == "unsupported"


@needs_runtime("0.15.4")
def test_runtime_0_15_4_caps_child_fuel_and_clean_globals(s: Slice) -> None:
    caps = s.eval_sandbox(
        "const fs = require('node:fs'); let err = null; "
        "for (let i = 0; i < 66; i++) { try { fs.writeFileSync('/artifacts/f' + i + '.txt', 'x') } catch (e) { err ??= e.code } } err"
    )
    assert (caps.ok, caps.result, len(caps.artifacts)) == (True, "ENOSPC", 64)
    assert any(d.startswith("artifact:ENOSPC") for d in caps.denied_capabilities), caps.denied_capabilities
    nested = s.eval_sandbox("Slice.evalSandbox('let i = 0; while (i < 20000) i++', { fuel: 1000000 }); 1")
    assert nested.telemetry.child_fuel_used > 0
    assert s.eval_sandbox("1").telemetry.child_fuel_used == 0
    s.eval_sandbox("globalThis.leftover = 1; 1")
    assert s.eval_sandbox("'leftover' in globalThis").result is False


def test_cloud_only_features_are_rejected(s: Slice) -> None:
    with pytest.raises(SliceApiError) as err:
        s.upload_cas(b"\x01")
    assert err.value.code == "unsupported"
    with pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1", cas_digest="a" * 64)
    assert err.value.code == "unsupported"


def test_a_stuck_request_times_out_and_the_next_call_starts_a_new_process() -> None:
    with Slice(local=True, binary_path=BINARY, timeout_ms=1500) as s:
        with pytest.raises(SliceApiError) as err:
            s.eval_sandbox("let i = 0; while (true) { i++ }", fuel=10_000_000_000, timeout_ms=60_000)
        assert err.value.code == "timeout"
        assert s.eval_sandbox("2 + 2").result == 4


def test_a_missing_binary_is_a_local_runtime_error() -> None:
    with Slice(local=True, binary_path=BINARY + ".missing") as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert err.value.code == "local_runtime_error"
