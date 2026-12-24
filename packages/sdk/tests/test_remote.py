from __future__ import annotations

import base64
import socket
from typing import Any

import pytest

from slicevm import AsyncSlice, Slice, SliceApiError, artifact_text
from slicevm.remote import retry_delay

from .conftest import Call, FakeApi

OK_BODY: dict[str, Any] = {
    "ok": True,
    "stdout": ["hi"],
    "result": 42,
    "violation": None,
    "telemetry": {
        "coldBootUs": 1.2,
        "casMmapUs": 0,
        "vmExecUs": 30.5,
        "rollbackUs": 0,
        "totalUs": 45.0,
        "fuelConsumed": 1200,
        "childFuelUsed": 0,
        "peakMemoryKb": 64,
        "mpkDomain": "pkey_02",
        "checkpoints": 0,
        "rollbacks": 0,
    },
    "limits": {
        "fuel": 25_000_000,
        "memoryKb": 8192,
        "timeoutMs": 10_000,
        "artifacts": {"maxFiles": 64, "maxFileBytes": 1, "maxTotalBytes": 2},
    },
    "deniedCapabilities": [],
}


def client(api: FakeApi, **kw: Any) -> Slice:
    return Slice(api_key="slice_test_key", base_url=api.url, **kw)


def test_mode_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SLICE_API_KEY", raising=False)
    assert Slice().mode == "local"
    assert Slice(api_key="k").mode == "remote"
    monkeypatch.setenv("SLICE_API_KEY", "k")
    assert Slice().mode == "remote"
    assert Slice(local=True).mode == "local"


def test_eval_sends_the_contract_request_and_returns_the_result_with_timing(fake_api: FakeApi) -> None:
    fake_api.handler = lambda c: (
        200,
        {"x-slice-request-id": "req_abc", "server-timing": 'boot;dur=0.0012;desc="Cold Boot", total;dur=0.045'},
        OK_BODY,
    )
    with client(fake_api) as s:
        res = s.eval_sandbox("21 * 2", fuel=1000, memory_kb=4096, allow_net=["api.example.com"], deterministic_seed=7)
    call = fake_api.calls[0]
    assert (call.method, call.path) == ("POST", "/v1/sandbox/eval")
    assert call.headers["authorization"] == "Bearer slice_test_key"
    assert call.headers["content-type"] == "application/json"
    assert call.headers["user-agent"].startswith("slicevm-python/")
    assert call.json() == {
        "code": "21 * 2",
        "options": {"fuel": 1000, "memoryKb": 4096, "allowNet": ["api.example.com"], "deterministicSeed": 7},
    }
    assert res.ok is True
    assert res.result == 42
    assert res.stdout == ["hi"]
    assert res.request_id == "req_abc"
    assert res.telemetry.mpk_domain == "pkey_02"
    assert res.telemetry.fuel_consumed == 1200
    assert res.limits is not None and res.limits.memory_kb == 8192
    assert res.limits.artifacts is not None and res.limits.artifacts.max_files == 64
    assert [(t.name, t.dur, t.desc) for t in res.server_timing] == [
        ("boot", 0.0012, "Cold Boot"),
        ("total", 0.045, None),
    ]
    assert res.raw["telemetry"]["vmExecUs"] == 30.5


def test_options_are_omitted_when_empty_and_cas_digest_is_top_level(fake_api: FakeApi) -> None:
    fake_api.handler = lambda c: (200, {}, OK_BODY)
    with client(fake_api) as s:
        s.eval_sandbox("1")
        s.eval_sandbox("1", cas_digest="a" * 64)
    assert fake_api.calls[0].json() == {"code": "1"}
    assert fake_api.calls[1].json() == {"code": "1", "casDigest": "a" * 64}


def test_a_violation_is_a_200_with_ok_false_not_an_error(fake_api: FakeApi) -> None:
    body = {
        **OK_BODY,
        "ok": False,
        "result": None,
        "violation": "CpuFuelExhausted: fuel",
        "limitsCapped": {"memoryKb": 131072},
    }
    fake_api.handler = lambda c: (200, {}, body)
    with client(fake_api) as s:
        res = s.eval_sandbox("while(true){}")
    assert res.ok is False
    assert res.violation == "CpuFuelExhausted: fuel"
    assert res.limits_capped is not None and res.limits_capped.memory_kb == 131072


def test_503_is_retried_then_succeeds(fake_api: FakeApi) -> None:
    replies = iter([(503, {}, {"error": {"code": "overloaded", "message": "busy"}})] * 2 + [(200, {}, OK_BODY)])
    fake_api.handler = lambda c: next(replies)
    with client(fake_api) as s:
        assert s.eval_sandbox("1").ok
    assert len(fake_api.calls) == 3


def test_503_gives_up_after_3_retries(fake_api: FakeApi) -> None:
    fake_api.handler = lambda c: (
        503,
        {"x-slice-request-id": "req_x"},
        {"error": {"code": "overloaded", "message": "busy"}},
    )
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert (err.value.code, err.value.status, err.value.request_id) == ("overloaded", 503, "req_x")
    assert len(fake_api.calls) == 4


def test_429_rate_limited_is_retried_up_to_8_times_other_429s_are_not(fake_api: FakeApi) -> None:
    fake_api.handler = lambda c: (
        429,
        {"retry-after": "1"},
        {"error": {"code": "rate_limited", "message": "slow down"}},
    )
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert err.value.code == "rate_limited"
    assert len(fake_api.calls) == 9
    fake_api.calls.clear()
    fake_api.handler = lambda c: (429, {}, {"error": {"code": "quota_exceeded", "message": "monthly runs used"}})
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert err.value.code == "quota_exceeded"
    assert len(fake_api.calls) == 1


def test_retry_delay_honors_retry_after_and_caps() -> None:
    assert retry_delay(0, "2") == 2
    assert retry_delay(0, "60") == 5
    assert 0.2 <= retry_delay(0, None) <= 0.25
    assert retry_delay(10, None) == 5
    assert 0.2 <= retry_delay(0, "soon") <= 0.25


def test_api_errors_and_non_json_bodies(fake_api: FakeApi) -> None:
    fake_api.handler = lambda c: (
        401,
        {"x-slice-request-id": "req_1"},
        {"error": {"code": "unauthorized", "message": "bad key"}},
    )
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert (err.value.code, err.value.message, err.value.status, err.value.request_id) == (
        "unauthorized",
        "bad key",
        401,
        "req_1",
    )
    fake_api.handler = lambda c: (502, {}, "<html>bad gateway</html>")
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert (err.value.code, err.value.message) == ("internal", "HTTP 502")
    fake_api.handler = lambda c: (413, {}, "too big")
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert err.value.code == "payload_too_large"


def test_network_failures_become_network_error() -> None:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    with Slice(api_key="k", base_url=f"http://127.0.0.1:{port}") as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert err.value.code == "network_error"
    assert err.value.status == 0


def test_timeouts_become_timeout_errors(fake_api: FakeApi) -> None:
    import time

    def slow(c: Call) -> Any:
        time.sleep(0.5)
        return (200, {}, OK_BODY)

    fake_api.handler = slow
    with client(fake_api, timeout_ms=100) as s, pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert err.value.code == "timeout"


def test_upload_cas_posts_raw_bytes(fake_api: FakeApi) -> None:
    fake_api.handler = lambda c: (200, {}, {"casDigest": "d" * 64, "bytes": 3, "modules": 1})
    with client(fake_api) as s:
        res = s.upload_cas(b"\x01\x02\x03")
    assert fake_api.calls[0].headers["content-type"] == "application/octet-stream"
    assert fake_api.calls[0].body == b"\x01\x02\x03"
    assert (res.cas_digest, res.bytes, res.modules) == ("d" * 64, 3, 1)


def test_empty_code_and_closed_clients_are_rejected(fake_api: FakeApi) -> None:
    s = client(fake_api)
    with pytest.raises(SliceApiError) as err:
        s.eval_sandbox("")
    assert err.value.code == "bad_request"
    s.close()
    s.close()
    with pytest.raises(SliceApiError) as err:
        s.eval_sandbox("1")
    assert err.value.code == "unsupported"
    assert fake_api.calls == []


def test_host_calls_are_local_only_and_send_no_request(fake_api: FakeApi) -> None:
    with pytest.raises(SliceApiError) as err:
        client(fake_api).eval_sandbox("1", host_calls={"a": lambda p: 1})
    assert err.value.code == "unsupported"
    assert fake_api.calls == []


def test_artifacts_option_is_sent_and_inline_files_decode(fake_api: FakeApi) -> None:
    data = base64.b64encode(b"a,b\n1,2\n").decode()
    body = {
        **OK_BODY,
        "artifacts": [
            {
                "name": "rows.csv",
                "size": 8,
                "contentType": "text/csv",
                "sha256": "x",
                "data": data,
                "id": "art_1",
                "url": "https://r2/x",
            }
        ],
        "skippedArtifacts": [{"path": "leak.txt", "reason": "auditedSecret"}],
        "artifactsNotKept": "quota",
    }
    fake_api.handler = lambda c: (200, {}, body)
    with client(fake_api) as s:
        res = s.eval_sandbox("1", artifacts="inline")
    assert fake_api.calls[0].json()["options"] == {"artifacts": "inline"}
    assert artifact_text(res.artifacts[0]) == "a,b\n1,2\n"
    assert (res.artifacts[0].id, res.artifacts[0].url) == ("art_1", "https://r2/x")
    assert [(s.path, s.reason) for s in res.skipped_artifacts] == [("leak.txt", "auditedSecret")]
    assert res.artifacts_not_kept == "quota"


def test_functions_invoke_and_runs(fake_api: FakeApi) -> None:
    def handler(c: Call) -> Any:
        if c.method == "POST":
            return (200, {"x-slice-request-id": "req_fn"}, {**OK_BODY, "function": {"name": "adder", "version": 3}})
        return (200, {}, {"runs": [{"at": "t", "runId": "req_fn", "version": 3, "via": "http", "key": "ci", "ok": True, "stopped": False,
                                    "ms": 2.5, "vmMs": 0.4, "fuel": 99, "memKb": 12, "error": None, "input": {"a": 1}, "artifacts": []}],
                          "next": None, "retentionDays": 30, "logInputs": True})  # fmt: skip

    fake_api.handler = handler
    with client(fake_api) as s:
        res = s.functions.invoke("adder", {"a": 1, "b": 2}, artifacts=False)
        page = s.functions.runs("adder", limit=10, status="failed", via="http")
    assert fake_api.calls[0].path == "/v1/functions/adder/invoke"
    assert fake_api.calls[0].json() == {"input": {"a": 1, "b": 2}, "artifacts": False}
    assert res.function is not None and (res.function.name, res.function.version) == ("adder", 3)
    assert res.request_id == "req_fn"
    assert fake_api.calls[1].path == "/v1/functions/adder/runs?limit=10&status=failed&via=http"
    assert page.runs[0].run_id == "req_fn" and page.runs[0].input == {"a": 1}
    assert (page.next, page.retention_days, page.log_inputs) == (None, 30, True)
    with client(fake_api) as s:
        s.functions.invoke("adder")
    assert fake_api.calls[2].json() == {"input": None}


def test_artifacts_list_download_delete(fake_api: FakeApi) -> None:
    kept = {"id": "art_1", "runId": "req_1", "source": "eval", "name": "a.png", "size": 3, "contentType": "image/png", "sha256": "s",
            "createdAt": "c", "expiresAt": "e", "url": "u", "urlExpiresAt": "x"}  # fmt: skip

    def handler(c: Call) -> Any:
        if c.path.startswith("/v1/artifacts?"):
            return (200, {}, {"artifacts": [kept], "nextBefore": "cur"})
        if c.path == "/v1/runs/req_1/artifacts" and c.method == "GET":
            return (200, {}, {"artifacts": [kept], "nextBefore": None})
        if c.path == "/v1/artifacts/art_1" and c.method == "GET":
            return (302, {"location": f"{fake_api.url}/signed/art_1"}, b"")
        if c.path == "/signed/art_1":
            return (200, {"content-type": "image/png"}, b"\x89PN")
        if c.path == "/v1/artifacts/art_1" and c.method == "DELETE":
            return (200, {}, {"deleted": True})
        if c.path == "/v1/artifacts/art_2" and c.method == "DELETE":
            return (404, {}, {"error": {"code": "not_found", "message": "no such artifact"}})
        if c.path == "/v1/runs/req_1/artifacts" and c.method == "DELETE":
            return (200, {}, {"deleted": 2})
        return (500, {}, "unexpected")

    fake_api.handler = handler
    with client(fake_api) as s:
        page = s.artifacts.list(run_id="req_1", limit=5)
        assert fake_api.calls[-1].path == "/v1/artifacts?runId=req_1&limit=5"
        assert (page.artifacts[0].run_id, page.next_before) == ("req_1", "cur")
        assert s.artifacts.list_run("req_1")[0].id == "art_1"
        assert s.artifacts.download("art_1") == b"\x89PN"
        signed = fake_api.calls[-1]
        assert signed.path == "/signed/art_1"
        assert "authorization" not in signed.headers, "the signed link is fetched without the API key"
        assert s.artifacts.delete("art_1") is True
        assert s.artifacts.delete("art_2") is False
        assert s.artifacts.delete_run("req_1") == 2
        with pytest.raises(SliceApiError) as err:
            s.artifacts.download("../x")
        assert err.value.code == "bad_request"
        with pytest.raises(SliceApiError) as err:
            s.functions.invoke("Bad Name")
        assert err.value.code == "bad_request"


def test_functions_and_artifacts_need_remote_mode() -> None:
    s = Slice(local=True)
    for call in (lambda: s.functions.invoke("adder"), lambda: s.artifacts.list(), lambda: s.upload_cas(b"x")):
        with pytest.raises(SliceApiError) as err:
            call()
        assert err.value.code == "unsupported"


async def _async_eval(url: str) -> tuple[bool, Any]:
    async with AsyncSlice(api_key="k", base_url=url) as s:
        res = await s.eval_sandbox("1")
        page = await s.artifacts.list()
        return res.ok, page.next_before


def test_async_client(fake_api: FakeApi) -> None:
    import asyncio

    fake_api.handler = lambda c: (200, {}, OK_BODY if c.method == "POST" else {"artifacts": [], "nextBefore": None})
    assert asyncio.run(_async_eval(fake_api.url)) == (True, None)
