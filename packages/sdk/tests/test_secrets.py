from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import slicevm.remote
from slicevm import AsyncSlice, Slice, SliceApiError
from slicevm._seal import b64url, from_b64url

from .conftest import Call, FakeApi

SECRET: dict[str, Any] = {
    "name": "OPENAI_API_KEY",
    "hosts": ["api.openai.com"],
    "mode": "egress",
    "createdAt": "t",
    "updatedAt": "t",
    "lastUsedAt": None,
    "usedBy": [],
}
ENVELOPE = re.compile(r"^v1\.[0-9a-f]{16}\.[A-Za-z0-9_-]{43}\.[A-Za-z0-9_-]{16}\.[A-Za-z0-9_-]{24,}$")


class Gateway:
    """A gateway key pair as the service would hold it."""

    def __init__(self) -> None:
        self.private = X25519PrivateKey.generate()
        raw = self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.raw = raw
        self.public_key = b64url(raw)
        self.key_id = hashlib.sha256(raw).hexdigest()[:16]

    def wire(self, account_id: str = "acc_1") -> dict[str, Any]:
        return {"keyId": self.key_id, "publicKey": self.public_key, "accountId": account_id}

    def open(self, envelope: str, account_id: str, name: str) -> str:
        """Opens an envelope the way the gateway does (cloud/gateway/src/secrets.rs)."""
        v, key_id, eph, nonce, sealed = envelope.split(".")
        assert v == "v1"
        assert key_id == self.key_id
        eph_raw = from_b64url(eph)
        shared = self.private.exchange(X25519PublicKey.from_public_bytes(eph_raw))
        key = HKDF(algorithm=SHA256(), length=32, salt=eph_raw + self.raw, info=b"slice-secret-v1").derive(shared)
        aad = f"slice-secret-v1|{account_id}|{name}".encode()
        return AESGCM(key).decrypt(from_b64url(nonce), from_b64url(sealed), aad).decode("utf-8")


def script(fake_api: FakeApi, replies: list[tuple[int, Any]]) -> None:
    queue = list(replies)

    def handler(_call: Call) -> tuple[int, dict[str, str], Any]:
        status, body = queue.pop(0)
        return status, {}, body

    fake_api.handler = handler


def client(fake_api: FakeApi) -> Slice:
    return Slice(api_key="k", base_url=fake_api.url)


def test_set_seals_on_this_machine_for_this_account_and_name(fake_api: FakeApi) -> None:
    gw = Gateway()
    script(fake_api, [(200, gw.wire()), (201, {"secret": SECRET, "created": True}), (200, {"secret": SECRET})])
    value = "sk-test-0123456789 \u00e9"
    with client(fake_api) as s:
        r = s.secrets.set("OPENAI_API_KEY", value=value, hosts=["api.openai.com"])
        assert r.created is True
        assert r.secret.name == "OPENAI_API_KEY"
        assert r.secret.hosts == ["api.openai.com"]
        assert r.secret.mode == "egress"
        assert r.secret.last_used_at is None

        first, post = fake_api.calls[0], fake_api.calls[1]
        assert (first.method, first.path) == ("GET", "/v1/manage/secrets/public-key")
        assert (post.method, post.path) == ("POST", "/v1/manage/secrets/OPENAI_API_KEY")
        assert b"sk-test" not in post.body
        body = post.json()
        assert sorted(body) == ["envelope", "hosts"]
        assert ENVELOPE.match(body["envelope"])
        assert gw.open(body["envelope"], "acc_1", "OPENAI_API_KEY") == value
        with pytest.raises(InvalidTag):
            gw.open(body["envelope"], "acc_2", "OPENAI_API_KEY")
        with pytest.raises(InvalidTag):
            gw.open(body["envelope"], "acc_1", "OTHER_NAME")

        # The key is cached; each set makes a fresh envelope.
        s.secrets.set("OPENAI_API_KEY", value=value)
        assert len(fake_api.calls) == 3
        again = fake_api.calls[2].json()["envelope"]
        assert again != body["envelope"]
        assert gw.open(again, "acc_1", "OPENAI_API_KEY") == value


def test_change_without_value_sends_only_the_change(fake_api: FakeApi) -> None:
    script(fake_api, [(200, {"secret": {**SECRET, "mode": "code"}, "created": False})])
    with client(fake_api) as s:
        r = s.secrets.set("OPENAI_API_KEY", mode="code")
    assert r.created is False
    assert r.secret.mode == "code"
    assert len(fake_api.calls) == 1
    assert fake_api.calls[0].json() == {"mode": "code"}


def test_stale_key_fetches_the_key_again_once(fake_api: FakeApi) -> None:
    old, rotated = Gateway(), Gateway()
    stale = (409, {"error": {"code": "stale_key", "message": "sealed to an old key"}})
    script(fake_api, [(200, old.wire()), stale, (200, rotated.wire()), (201, {"secret": SECRET, "created": True})])
    with client(fake_api) as s:
        s.secrets.set("OPENAI_API_KEY", value="v", hosts=["api.openai.com"])
    assert len(fake_api.calls) == 4
    assert rotated.open(fake_api.calls[3].json()["envelope"], "acc_1", "OPENAI_API_KEY") == "v"

    fake_api.calls.clear()
    script(fake_api, [(200, rotated.wire()), stale, (200, rotated.wire()), stale])
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.secrets.set("OPENAI_API_KEY", value="v")
    assert (err.value.code, err.value.status) == ("stale_key", 409)
    assert len(fake_api.calls) == 4


def test_key_that_does_not_match_its_id_is_refused(fake_api: FakeApi) -> None:
    gw = Gateway()
    script(fake_api, [(200, {**gw.wire(), "keyId": "0" * 16})])
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.secrets.set("OPENAI_API_KEY", value="v", hosts=["h"])
    assert err.value.code == "internal"
    assert len(fake_api.calls) == 1


def test_without_cryptography_the_value_goes_over_https(fake_api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slicevm.remote, "can_seal", lambda: False)
    script(fake_api, [(201, {"secret": SECRET, "created": True})])
    with client(fake_api) as s:
        s.secrets.set("OPENAI_API_KEY", value="v", hosts=["api.openai.com"])
    assert len(fake_api.calls) == 1
    assert fake_api.calls[0].json() == {"value": "v", "hosts": ["api.openai.com"]}


def test_list_and_delete(fake_api: FakeApi) -> None:
    script(
        fake_api,
        [
            (
                200,
                {
                    "secrets": [{**SECRET, "usedBy": ["chat"], "lastUsedAt": "2026-12-19T00:00:00Z"}],
                    "limit": 25,
                    "enabled": True,
                },
            ),
            (200, {"deleted": "OPENAI_API_KEY"}),
            (200, {"deleted": "OPENAI_API_KEY"}),
            (404, {"error": {"code": "not_found", "message": "no such secret"}}),
        ],
    )
    with client(fake_api) as s:
        page = s.secrets.list()
        assert (page.limit, page.enabled) == (25, True)
        assert page.secrets[0].used_by == ["chat"]
        assert page.secrets[0].last_used_at == "2026-12-19T00:00:00Z"
        assert s.secrets.delete("OPENAI_API_KEY") is True
        assert s.secrets.delete("OPENAI_API_KEY", force=True) is True
        assert s.secrets.delete("GONE") is False
    paths = [(c.method, c.path) for c in fake_api.calls]
    assert paths == [
        ("GET", "/v1/manage/secrets"),
        ("DELETE", "/v1/manage/secrets/OPENAI_API_KEY"),
        ("DELETE", "/v1/manage/secrets/OPENAI_API_KEY?force=1"),
        ("DELETE", "/v1/manage/secrets/GONE"),
    ]


@pytest.mark.parametrize(
    ("status", "code"),
    [(409, "in_use"), (409, "limit"), (409, "no_plan"), (403, "secrets_unavailable"), (400, "unknown_secret")],
)
def test_secrets_errors_keep_their_codes(fake_api: FakeApi, status: int, code: str) -> None:
    script(fake_api, [(status, {"error": {"code": code, "message": code}})])
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.secrets.delete("OPENAI_API_KEY")
    assert (err.value.code, err.value.status) == (code, status)


def test_unknown_409_is_conflict(fake_api: FakeApi) -> None:
    script(fake_api, [(409, {"error": {"code": "something_new", "message": "x"}})])
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        s.secrets.list()
    assert err.value.code == "conflict"


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.secrets.set("openai_key", value="v", hosts=["h"]),
        lambda s: s.secrets.set("A" * 65, value="v", hosts=["h"]),
        lambda s: s.secrets.set("K", value="", hosts=["h"]),
        lambda s: s.secrets.set("K", value="x" * 4097, hosts=["h"]),
        lambda s: s.secrets.set("K", value="\u00e9" * 2049),
        lambda s: s.secrets.set("K", hosts="h"),
        lambda s: s.secrets.set("K", mode="plain"),
        lambda s: s.secrets.set("K"),
        lambda s: s.secrets.delete("bad name"),
    ],
)
def test_input_is_checked_before_any_request(fake_api: FakeApi, call: Callable[[Slice], Any]) -> None:
    with client(fake_api) as s, pytest.raises(SliceApiError) as err:
        call(s)
    assert err.value.code == "bad_request"
    assert fake_api.calls == []


def test_eval_sends_secrets_by_name_and_surfaces_secret_missing(fake_api: FakeApi) -> None:
    script(
        fake_api,
        [
            (200, {"ok": True, "stdout": [], "result": 401, "violation": None}),
            (409, {"error": {"code": "secret_missing", "message": "secret NOT_THERE is not set"}}),
        ],
    )
    with client(fake_api) as s:
        s.eval_sandbox("1", allow_net=["api.openai.com"], secrets=("OPENAI_API_KEY",))
        with pytest.raises(SliceApiError) as err:
            s.eval_sandbox("1", secrets=["NOT_THERE"])
    assert json.loads(fake_api.calls[0].body) == {
        "code": "1",
        "options": {"allowNet": ["api.openai.com"], "secrets": ["OPENAI_API_KEY"]},
    }
    assert (err.value.code, err.value.status) == ("secret_missing", 409)


def test_eval_secrets_need_slice_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SLICE_API_KEY", raising=False)
    with pytest.raises(SliceApiError) as err:
        Slice(local=True).eval_sandbox("1", secrets=["OPENAI_API_KEY"])
    assert err.value.code == "unsupported"


def test_secrets_need_slice_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SLICE_API_KEY", raising=False)
    s = Slice(local=True)
    with pytest.raises(SliceApiError) as err:
        s.secrets.list()
    assert err.value.code == "unsupported"


def test_async_client(fake_api: FakeApi) -> None:
    gw = Gateway()
    script(
        fake_api,
        [
            (200, {"secrets": [], "limit": 5, "enabled": True}),
            (200, gw.wire()),
            (201, {"secret": SECRET, "created": True}),
            (200, {"deleted": "OPENAI_API_KEY"}),
        ],
    )

    async def run() -> None:
        async with AsyncSlice(api_key="k", base_url=fake_api.url) as s:
            assert (await s.secrets.list()).limit == 5
            assert (await s.secrets.set("OPENAI_API_KEY", value="v", hosts=["api.openai.com"])).created is True
            assert await s.secrets.delete("OPENAI_API_KEY", force=True) is True

    asyncio.run(run())
    assert gw.open(json.loads(fake_api.calls[2].body)["envelope"], "acc_1", "OPENAI_API_KEY") == "v"
