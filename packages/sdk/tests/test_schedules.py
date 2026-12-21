from __future__ import annotations

import asyncio
from typing import Any

import pytest

from slicevm import AsyncSlice, CronPreview, Schedule, Slice, SliceApiError

from .conftest import Call, FakeApi

SID = "sch_abcdefghijklmnop"
SCHEDULE: dict[str, Any] = {
    "id": SID,
    "function": "report",
    "cron": "0 9 * * MON-FRI",
    "description": "every Monday to Friday at 09:00 UTC",
    "input": {"team": "sales"},
    "enabled": True,
    "pausedReason": None,
    "pauseAfter": 3,
    "failures": 0,
    "next": ["2026-12-22T09:00:00.000Z", "2026-12-23T09:00:00.000Z", "2026-12-24T09:00:00.000Z"],
    "lastRun": {"at": "2026-12-21T09:00:00.000Z", "runId": "r1", "status": "ok", "error": None},
    "createdAt": "t0",
    "updatedAt": "t1",
}


def script(fake_api: FakeApi, replies: list[tuple[int, Any]]) -> None:
    queue = list(replies)

    def handler(_call: Call) -> tuple[int, dict[str, str], Any]:
        status, body = queue.pop(0)
        return status, {}, body

    fake_api.handler = handler


def client(fake_api: FakeApi) -> Slice:
    return Slice(api_key="k", base_url=fake_api.url)


def test_list_account_and_function(fake_api: FakeApi) -> None:
    limits = {"schedules": 5, "minIntervalMinutes": 5, "used": 1}
    script(fake_api, [(200, {"schedules": [SCHEDULE]}), (200, {"schedules": [SCHEDULE], "limits": limits})])
    with client(fake_api) as s:
        all_ = s.schedules.list()
        one = s.schedules.list("report")
    assert [c.path for c in fake_api.calls] == ["/v1/manage/schedules", "/v1/manage/functions/report/schedules"]
    assert all_.limits is None
    sch = all_.schedules[0]
    assert isinstance(sch, Schedule)
    assert (sch.id, sch.function, sch.cron, sch.pause_after, sch.paused_reason) == (
        SID,
        "report",
        "0 9 * * MON-FRI",
        3,
        None,
    )
    assert sch.input == {"team": "sales"}
    assert sch.last_run is not None and sch.last_run.run_id == "r1" and sch.last_run.status == "ok"
    assert len(sch.next) == 3
    assert one.limits is not None
    assert (one.limits.schedules, one.limits.min_interval_minutes, one.limits.used) == (5, 5, 1)


def test_create_sends_one_idempotency_key_across_retries(fake_api: FakeApi) -> None:
    script(fake_api, [(503, {"error": {"code": "overloaded", "message": "busy"}}), (201, {"schedule": SCHEDULE})])
    with client(fake_api) as s:
        sch = s.schedules.create("report", cron="0 9 * * MON-FRI", input={"team": "sales"}, pause_after=5)
    assert sch.id == SID
    first, second = fake_api.calls
    assert first.method == "POST" and first.path == "/v1/manage/functions/report/schedules"
    assert first.json() == {"cron": "0 9 * * MON-FRI", "input": {"team": "sales"}, "pauseAfter": 5}
    key = first.headers["idempotency-key"]
    assert 8 <= len(key) <= 128
    assert second.headers["idempotency-key"] == key


def test_each_create_gets_its_own_key(fake_api: FakeApi) -> None:
    script(fake_api, [(201, {"schedule": SCHEDULE}), (201, {"schedule": SCHEDULE})])
    with client(fake_api) as s:
        s.schedules.create("report", cron="@daily")
        s.schedules.create("report", cron="@daily")
    a, b = fake_api.calls
    assert a.json() == {"cron": "@daily"}
    assert a.headers["idempotency-key"] != b.headers["idempotency-key"]


def test_update_and_delete(fake_api: FakeApi) -> None:
    off = {**SCHEDULE, "enabled": False, "next": []}
    script(
        fake_api,
        [
            (200, {"schedule": off}),
            (200, {"schedule": {**SCHEDULE, "input": None}}),
            (200, {"deleted": SID}),
            (404, {"error": {"code": "not_found", "message": "no such schedule"}}),
        ],
    )
    with client(fake_api) as s:
        assert s.schedules.update(SID, enabled=False).enabled is False
        assert s.schedules.update(SID, input=None).input is None
        assert s.schedules.delete(SID) is True
        assert s.schedules.delete(SID) is False
    calls = fake_api.calls
    assert (calls[0].method, calls[0].path, calls[0].json()) == (
        "POST",
        f"/v1/manage/schedules/{SID}",
        {"enabled": False},
    )
    assert calls[1].json() == {"input": None}
    assert "idempotency-key" not in calls[0].headers
    assert (calls[2].method, calls[2].path) == ("DELETE", f"/v1/manage/schedules/{SID}")


def test_preview_encodes_the_cron(fake_api: FakeApi) -> None:
    ok = {
        "valid": True,
        "cron": "*/5 * * * *",
        "description": "every 5 minutes",
        "next": ["a", "b", "c"],
        "shortestIntervalMinutes": 5,
        "allowed": False,
        "minIntervalMinutes": 60,
    }
    script(fake_api, [(200, ok), (200, {"valid": False, "error": "bad minute field"})])
    with client(fake_api) as s:
        p = s.schedules.preview("*/5 * * * *")
        bad = s.schedules.preview("99 * * * *")
    assert fake_api.calls[0].path == "/v1/manage/schedules/preview?cron=%2A%2F5+%2A+%2A+%2A+%2A"
    assert isinstance(p, CronPreview)
    assert (p.valid, p.allowed, p.shortest_interval_minutes, p.min_interval_minutes) == (True, False, 5, 60)
    assert (bad.valid, bad.error, bad.shortest_interval_minutes) == (False, "bad minute field", None)


def test_plan_limit_is_an_error(fake_api: FakeApi) -> None:
    script(fake_api, [(409, {"error": {"code": "limit", "message": "Free allows 1 schedule"}})])
    with client(fake_api) as s, pytest.raises(SliceApiError) as exc:
        s.schedules.create("report", cron="@hourly")
    assert (exc.value.code, exc.value.status) == ("limit", 409)


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.schedules.list("Bad Name"),
        lambda s: s.schedules.create("report", cron=""),
        lambda s: s.schedules.create("report", cron="x" * 101),
        lambda s: s.schedules.create("report", cron="@daily", input={"a": "x" * 17000}),
        lambda s: s.schedules.create("report", cron="@daily", input={1, 2}),
        lambda s: s.schedules.create("report", cron="@daily", input=float("nan")),
        lambda s: s.schedules.create("report", cron="@daily", enabled="yes"),
        lambda s: s.schedules.create("report", cron="@daily", pause_after=101),
        lambda s: s.schedules.create("report", cron="@daily", pause_after=True),
        lambda s: s.schedules.update(SID),
        lambda s: s.schedules.update("sch_short", enabled=True),
        lambda s: s.schedules.delete("../secrets"),
        lambda s: s.schedules.preview("   "),
    ],
)
def test_bad_arguments_send_nothing(fake_api: FakeApi, call: Any) -> None:
    with client(fake_api) as s, pytest.raises(SliceApiError) as exc:
        call(s)
    assert exc.value.code == "bad_request"
    assert fake_api.calls == []


def test_run_log_filters_scheduled_runs(fake_api: FakeApi) -> None:
    run = {"at": "t", "runId": "r1", "version": 2, "via": "schedule", "key": "schedule", "ok": True}
    script(fake_api, [(200, {"runs": [run], "next": None, "retentionDays": 30, "logInputs": False})])
    with client(fake_api) as s:
        page = s.functions.runs("report", via="schedule")
    assert fake_api.calls[0].path == "/v1/functions/report/runs?via=schedule"
    assert (page.runs[0].via, page.runs[0].key) == ("schedule", "schedule")


def test_async_client(fake_api: FakeApi) -> None:
    script(fake_api, [(201, {"schedule": SCHEDULE}), (200, {"schedules": [SCHEDULE]}), (200, {"deleted": SID})])

    async def main() -> None:
        async with AsyncSlice(api_key="k", base_url=fake_api.url) as s:
            sch = await s.schedules.create("report", cron="0 9 * * MON-FRI", input={"team": "sales"})
            assert sch.id == SID
            assert len((await s.schedules.list()).schedules) == 1
            assert await s.schedules.delete(SID) is True

    asyncio.run(main())
    assert fake_api.calls[0].json() == {"cron": "0 9 * * MON-FRI", "input": {"team": "sales"}}
    assert "idempotency-key" in fake_api.calls[0].headers


def test_local_mode_is_unsupported() -> None:
    with Slice(local=True, binary_path="slice-not-used") as s:
        for call in (
            lambda: s.schedules.list(),
            lambda: s.schedules.create("report", cron="@daily"),
            lambda: s.schedules.preview("@daily"),
        ):
            with pytest.raises(SliceApiError) as exc:
                call()
            assert exc.value.code == "unsupported"
            assert "Slice Cloud" in exc.value.message
