"""Slice Cloud transport: stdlib HTTPS with the npm SDK's retry rules."""

from __future__ import annotations

import json
import random
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from email.message import Message
from typing import Any

from ._seal import SecretsPublicKey, can_seal, seal_secret
from ._version import __version__
from .errors import SliceApiError, code_for_status, is_api_error_code
from .server_timing import parse_server_timing
from .types import (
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
    SecretSetResult,
)

DEFAULT_BASE_URL = "https://api.slicevm.com"
MAX_RETRIES = 3
# `429 rate_limited` (burst bucket or runs in flight) clears within seconds; wait longer for it.
RATE_LIMIT_RETRIES = 8
RETRY_BASE_S = 0.2
RETRY_MAX_S = 5.0
USER_AGENT = f"slicevm-python/{__version__}"
_sleep = time.sleep  # replaced in tests


def retry_delay(attempt: int, retry_after: str | None) -> float:
    """Exponential backoff with jitter; honors ``Retry-After`` in seconds."""
    if retry_after is not None:
        try:
            seconds = float(retry_after)
        except ValueError:
            seconds = -1.0
        if seconds >= 0:
            return min(seconds, RETRY_MAX_S)
    base = RETRY_BASE_S * float(2**attempt)
    return min(base + random.random() * base * 0.25, RETRY_MAX_S)  # noqa: S311 - jitter, not crypto


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class _Response:
    def __init__(self, status: int, headers: Message, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str) -> str | None:
        return self.headers.get(name)

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


def _to_api_error(res: _Response) -> SliceApiError:
    request_id = res.header("x-slice-request-id")
    code: str = code_for_status(res.status)
    message = f"HTTP {res.status}"
    try:
        body = res.json()
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            if is_api_error_code(err.get("code")):
                code = err["code"]
            if isinstance(err.get("message"), str):
                message = err["message"]
    except (ValueError, UnicodeDecodeError):
        pass  # Not JSON (a proxy or load balancer page): keep the status-derived code.
    return SliceApiError(code, message, res.status, request_id)


def _qs(query: dict[str, Any]) -> str:
    pairs = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in query.items() if v is not None}
    return f"?{urllib.parse.urlencode(pairs)}" if pairs else ""


class RemoteBackend:
    mode = "remote"

    def __init__(self, api_key: str, base_url: str, timeout_ms: int) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_ms / 1000
        self._opener = urllib.request.build_opener()
        self._no_redirect = urllib.request.build_opener(_NoRedirect)
        # The gateway key secrets are sealed to, fetched on first use and again after 409 stale_key.
        self._secrets_key: SecretsPublicKey | None = None

    def _send(self, opener: urllib.request.OpenerDirector, req: urllib.request.Request, what: str) -> _Response:
        try:
            with opener.open(req, timeout=self._timeout_s) as resp:
                return _Response(resp.status, resp.headers, resp.read())
        except urllib.error.HTTPError as err:
            with err:
                return _Response(err.code, err.headers, err.read())
        except TimeoutError as err:
            raise SliceApiError(
                "timeout", f"request to {what} timed out after {int(self._timeout_s * 1000)} ms"
            ) from err
        except urllib.error.URLError as err:
            if isinstance(err.reason, (TimeoutError, socket.timeout)):
                raise SliceApiError(
                    "timeout", f"request to {what} timed out after {int(self._timeout_s * 1000)} ms"
                ) from err
            raise SliceApiError("network_error", f"request to {what} failed: {err.reason}") from err
        except OSError as err:
            raise SliceApiError("network_error", f"request to {what} failed: {err}") from err

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        content_type: str | None = None,
        *,
        follow_redirects: bool = True,
        extra_headers: dict[str, str] | None = None,
    ) -> _Response:
        """One API call with retries on 503 and on ``429 rate_limited``; raises SliceApiError otherwise."""
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json", "User-Agent": USER_AGENT}
        if content_type:
            headers["Content-Type"] = content_type
        if extra_headers:
            headers.update(extra_headers)
        opener = self._opener if follow_redirects else self._no_redirect
        attempt = 0
        while True:
            req = urllib.request.Request(f"{self._base_url}{path}", data=body, headers=headers, method=method)
            res = self._send(opener, req, path)
            if res.status == 503 and attempt < MAX_RETRIES:
                _sleep(retry_delay(attempt, res.header("retry-after")))
                attempt += 1
                continue
            if res.status == 429:
                err = _to_api_error(res)
                if err.code == "rate_limited" and attempt < RATE_LIMIT_RETRIES:
                    _sleep(retry_delay(attempt, res.header("retry-after")))
                    attempt += 1
                    continue
                raise err
            redirect = not follow_redirects and 300 <= res.status < 400
            if not (200 <= res.status < 300) and not redirect:
                raise _to_api_error(res)
            return res

    def _post_json(self, path: str, payload: Any, extra_headers: dict[str, str] | None = None) -> _Response:
        return self._request(
            "POST", path, json.dumps(payload).encode("utf-8"), "application/json", extra_headers=extra_headers
        )

    def eval_sandbox(self, code: str, options: dict[str, Any]) -> EvalResult:
        if options.get("hostCalls") is not None:
            raise SliceApiError(
                "unsupported",
                "host_calls run only in local mode (Slice(local=True)); Slice Cloud refuses Slice.hostCall",
            )
        sandbox = {k: v for k, v in options.items() if k != "casDigest"}
        request: dict[str, Any] = {"code": code}
        if options.get("casDigest") is not None:
            request["casDigest"] = options["casDigest"]
        if sandbox:
            request["options"] = sandbox
        res = self._post_json("/v1/sandbox/eval", request)
        return EvalResult.from_wire(
            res.json(), res.header("x-slice-request-id"), parse_server_timing(res.header("server-timing"))
        )

    def upload_cas(self, data: bytes) -> CasUploadResult:
        res = self._request("POST", "/v1/cas/upload", bytes(data), "application/octet-stream")
        return CasUploadResult.from_wire(res.json())

    def invoke(self, name: str, input: Any, artifacts: Any) -> InvokeResult:
        payload: dict[str, Any] = {"input": input}
        if artifacts is not None:
            payload["artifacts"] = artifacts
        res = self._post_json(f"/v1/functions/{name}/invoke", payload)
        return InvokeResult.from_wire(
            res.json(), res.header("x-slice-request-id"), parse_server_timing(res.header("server-timing"))
        )

    def runs(self, name: str, query: dict[str, Any]) -> FunctionRunPage:
        return FunctionRunPage.from_wire(self._request("GET", f"/v1/functions/{name}/runs{_qs(query)}").json())

    def list_artifacts(self, query: dict[str, Any]) -> KeptArtifactPage:
        return KeptArtifactPage.from_wire(self._request("GET", f"/v1/artifacts{_qs(query)}").json())

    def list_run_artifacts(self, run_id: str) -> list[KeptArtifact]:
        return KeptArtifactPage.from_wire(self._request("GET", f"/v1/runs/{run_id}/artifacts").json()).artifacts

    def download_artifact(self, artifact_id: str) -> bytes:
        # The API answers 302 to a signed storage link; fetch that without the API key.
        res = self._request("GET", f"/v1/artifacts/{artifact_id}", follow_redirects=False)
        location = res.header("location")
        if not location:
            raise SliceApiError(
                "internal", f"no download link for {artifact_id}", res.status, res.header("x-slice-request-id")
            )
        req = urllib.request.Request(location, headers={"User-Agent": USER_AGENT}, method="GET")
        file = self._send(self._opener, req, f"the download of {artifact_id}")
        if not 200 <= file.status < 300:
            raise SliceApiError(
                "not_found" if file.status == 404 else "internal",
                f"download of {artifact_id} returned HTTP {file.status}",
                file.status,
            )
        return file.body

    def delete_artifact(self, artifact_id: str) -> bool:
        try:
            self._request("DELETE", f"/v1/artifacts/{artifact_id}")
        except SliceApiError as err:
            if err.code == "not_found":
                return False
            raise
        return True

    def delete_run_artifacts(self, run_id: str) -> int:
        body = self._request("DELETE", f"/v1/runs/{run_id}/artifacts").json()
        return int(body.get("deleted", 0)) if isinstance(body, dict) else 0

    def _public_key(self, refresh: bool) -> SecretsPublicKey:
        if self._secrets_key is None or refresh:
            body = self._request("GET", "/v1/manage/secrets/public-key").json()
            body = body if isinstance(body, dict) else {}
            self._secrets_key = SecretsPublicKey(
                key_id=str(body.get("keyId", "")),
                public_key=str(body.get("publicKey", "")),
                account_id=str(body.get("accountId", "")),
            )
        return self._secrets_key

    def list_secrets(self) -> SecretList:
        return SecretList.from_wire(self._request("GET", "/v1/manage/secrets").json())

    def set_secret(self, name: str, value: str | None, hosts: list[str] | None, mode: str | None) -> SecretSetResult:
        attempt = 0
        while True:
            payload: dict[str, Any] = {}
            if value is not None:
                if can_seal():
                    payload["envelope"] = seal_secret(self._public_key(attempt > 0), name, value)
                else:
                    # Without the cryptography package: over HTTPS, sealed by the service on receipt.
                    payload["value"] = value
            if hosts is not None:
                payload["hosts"] = hosts
            if mode is not None:
                payload["mode"] = mode
            try:
                return SecretSetResult.from_wire(self._post_json(f"/v1/manage/secrets/{name}", payload).json())
            except SliceApiError as err:
                # The gateway key was rotated since it was fetched: fetch it again and seal once more.
                if attempt == 0 and "envelope" in payload and err.code == "stale_key":
                    attempt += 1
                    continue
                raise

    def delete_secret(self, name: str, force: bool) -> bool:
        try:
            self._request("DELETE", f"/v1/manage/secrets/{name}{'?force=1' if force else ''}")
        except SliceApiError as err:
            if err.code == "not_found":
                return False
            raise
        return True

    def list_schedules(self, function: str | None) -> ScheduleList:
        path = "/v1/manage/schedules" if function is None else f"/v1/manage/functions/{function}/schedules"
        return ScheduleList.from_wire(self._request("GET", path).json())

    def create_schedule(self, function: str, payload: dict[str, Any]) -> Schedule:
        # One key per call: a retry after a 503 sends the same key, so it cannot add the schedule twice.
        key = {"Idempotency-Key": str(uuid.uuid4())}
        body = self._post_json(f"/v1/manage/functions/{function}/schedules", payload, key).json()
        return Schedule.from_wire(body.get("schedule") or {})

    def update_schedule(self, schedule_id: str, payload: dict[str, Any]) -> Schedule:
        body = self._post_json(f"/v1/manage/schedules/{schedule_id}", payload).json()
        return Schedule.from_wire(body.get("schedule") or {})

    def delete_schedule(self, schedule_id: str) -> bool:
        try:
            self._request("DELETE", f"/v1/manage/schedules/{schedule_id}")
        except SliceApiError as err:
            if err.code == "not_found":
                return False
            raise
        return True

    def preview_cron(self, cron: str) -> CronPreview:
        return CronPreview.from_wire(self._request("GET", f"/v1/manage/schedules/preview{_qs({'cron': cron})}").json())

    def close(self) -> None:
        """Stateless: nothing to release."""
