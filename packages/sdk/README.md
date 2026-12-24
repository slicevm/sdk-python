# slicevm

One Python API for running untrusted JavaScript and TypeScript in a [Slice](https://slicevm.com)
sandbox, locally during development and on `https://api.slicevm.com` in production. Typed, sync and
asyncio, Python 3.10 or later; its one dependency is `cryptography`, for sealing secret values.

```sh
pip install "slicevm[local]"   # with the slice binary for local mode
pip install slicevm            # Slice Cloud only
```

```python
import os
from slicevm import Slice, SliceApiError

with Slice() as slice:  # Slice Cloud if SLICE_API_KEY is set, else local
    try:
        res = slice.eval_sandbox(
            "const x: number = 21 * 2; console.log(x); x",
            fuel=1_000_000,
            memory_kb=4096,
            audit_egress=[os.environ["STRIPE_SECRET_KEY"]],
        )
    except SliceApiError as err:
        if err.code == "quota_exceeded":
            ...  # upgrade the plan
        raise
    print(res.ok, res.result, res.stdout, res.telemetry.vm_exec_us)
    if res.violation:
        print("sandbox trapped:", res.violation)
```

Functions you deploy with [`slice cloud deploy`](https://slicevm.com/docs/cloud/cli/) or the
console are one call away: `slice.functions.invoke("sales_chart", {"region": "emea", "amounts": [120, 240]})`.

## Mode selection

`Slice(*, api_key=None, base_url="https://api.slicevm.com", local=False, binary_path=None, local_args=(), timeout_ms=30_000)`

1. `local=True` always uses local mode.
2. Otherwise Slice Cloud when `api_key` or the `SLICE_API_KEY` environment variable is set.
3. Otherwise local mode.

`slice.mode` is `"local"` or `"remote"`. Use the client as a context manager or call `close()`.

## API

- `eval_sandbox(code, *, fuel, memory_kb, timeout_ms, allow_net, audit_egress, deterministic_seed,
  checkpoints, artifacts, cas_digest, secrets, host_calls)` returns an `EvalResult`: `ok`, `stdout`, `result`,
  `violation`, `exit_code`, `telemetry`, `limits`, `limits_capped`, `denied_capabilities`,
  `artifacts`, `skipped_artifacts`, `artifacts_not_kept`, `request_id`, `server_timing`, and
  `raw` (the JSON as the API sends it). On Slice Cloud a run that asks for nothing gets the
  plan maximum; `limits` reports what it got and `limits_capped` what was reduced.
  `denied_capabilities` lists every refused network, file, subprocess or environment attempt,
  including ones the code caught.
- `upload_cas(data)` uploads a `.cas` bundle made by `slice pack` (Slice Cloud, paid plans) and
  returns `cas_digest`, `bytes` and `modules`.
- `functions.invoke(name, input=None, *, artifacts=None)` runs a deployed function and returns an
  `InvokeResult` (the eval result plus `function.name` and `function.version`). Needs a console
  key with `functions:invoke` or `functions:invoke:<name>`.
- `functions.runs(name, *, limit, before, status, via)` reads the function's run log (30 days,
  newest first): `runs`, `next`, `retention_days`, `log_inputs`. Pass `next` as `before` for the
  next page. `via` is `all`, `http`, `console`, `schedule`, `mcp` or `script`. Needs `runs:read`.
  Not charged.
- `secrets.list()`, `secrets.set(name, *, value, hosts, mode)` and `secrets.delete(name, *, force)`
  manage account secrets (see "Secrets" below).
- `schedules.list(function=None)`, `schedules.create(function, *, cron, input, enabled,
  pause_after)`, `schedules.update(schedule_id, ...)`, `schedules.delete(schedule_id)` and
  `schedules.preview(cron)` manage function schedules (see "Schedules" below).
- `close()` stops the local process. Safe to call twice.
- `parse_server_timing(header)` parses a `Server-Timing` header (`dur` in milliseconds).

A sandbox violation (fuel, memory, time, a refused capability, egress DLP) is not an exception:
you get `ok == False` and `violation` set, for example `"CpuFuelExhausted: ..."`, in both modes.

### asyncio

```python
from slicevm import AsyncSlice

async with AsyncSlice() as slice:
    res = await slice.eval_sandbox("await Promise.resolve(7)")
```

`AsyncSlice` takes the same arguments and has the same methods as coroutines. Each call runs the
sync client in a worker thread; coroutine functions in `host_calls` run on your event loop.

### Artifacts

Code can write files under `/artifacts` with plain `node:fs` (a chart, a CSV, a log), and they
come back with the result in both modes, with the same names, sizes, types and hashes:

```python
from slicevm import Slice, artifact_text, save_artifacts

with Slice() as slice:
    res = slice.eval_sandbox("""
      const fs = require("node:fs");
      fs.writeFileSync("/artifacts/report.csv", "region,total\\nus,42\\n");
      "done";
    """)
print(res.artifacts[0].name, res.artifacts[0].content_type)  # report.csv text/csv
print(artifact_text(res.artifacts[0]))
save_artifacts(res, "./out")  # writes ./out/report.csv
```

- `/artifacts` starts empty in every run and shows only what the run wrote there. Every other
  path stays refused.
- Files come back whatever the outcome, so a log written before a run ran out of fuel still
  comes back.
- A file that holds an `audit_egress` secret is dropped, listed in `skipped_artifacts` with
  reason `auditedSecret`, and named in `denied_capabilities` as `artifact:<name>`.
- Caps per run on Slice Cloud: Free 20 files, 2 MB each, 4 MB in total; Pro 50, 8 MB, 16 MB;
  Growth 100, 12 MB, 24 MB; Scale 200, 16 MB, 32 MB. Locally the runtime's caps apply (64 files,
  4 MB each, 16 MB). A write past a cap throws a catchable `ENOSPC` in the code.
- `artifacts=False` (or `"none"`) turns it off for a call.
- Helpers: `artifact_bytes(a)`, `artifact_text(a)` and `save_artifacts(result, dir)`, which
  refuses names that would escape `dir`.

#### Kept artifacts (Slice Cloud)

With a console key, files are also kept for a while (Free 1 day, Pro 7, Growth 14, Scale 30) and
carry `id`, `url` (a signed link valid 15 minutes), `url_expires_at` and `expires_at`.
`artifacts="inline"` returns them without keeping, `"store"` fails the call when they cannot be
kept, and `artifacts_not_kept` says why files came back inline only. Later:

```python
files = slice.artifacts.list_run(res.request_id)
png = slice.artifacts.download(files[0].id)  # bytes
page = slice.artifacts.list(limit=20)  # page.artifacts, page.next_before
slice.artifacts.delete_run(res.request_id)
```

Listing and downloading need `artifacts:read`, deleting `artifacts:delete`. `download` follows
the API's redirect to the signed link without sending your key there. None of these is charged.

### Secrets (Slice Cloud)

Account secrets are API keys and tokens that your functions use without the value being in their
code. Each secret has a name, the exact hosts its value may be sent to, and a mode. In `egress`
mode (the default) the code sees a stand-in and the value is sent only on requests to those
hosts. In `code` mode the code reads the value itself; it can still only be sent to those hosts.
A function binds secrets by name in its settings and reads them as `process.env.NAME`.

```python
slice.secrets.set("OPENAI_API_KEY", value=os.environ["OPENAI_API_KEY"], hosts=["api.openai.com"])
slice.secrets.set("OPENAI_API_KEY", hosts=["api.openai.com", "eu.api.openai.com"])  # keeps the value
page = slice.secrets.list()  # page.secrets (name, hosts, mode, used_by, last_used_at), page.limit
slice.secrets.delete("OPENAI_API_KEY")  # 409 in_use while a function uses it; force=True deletes anyway
```

`set` seals the value on your machine to Slice Cloud's key before it is sent, so only the
machines that run your functions can open it, and no call ever returns it. (Installed without
`cryptography`, for example with `--no-deps`, the value is sent over HTTPS and sealed by Slice
Cloud on receipt.) A new secret needs `value` and `hosts`; a change keeps whatever it leaves out.
Values are at most 4096 bytes. Listing needs `account:read`, `set` and `delete` need
`secrets:write`. None of these is charged.

Code you run with `eval_sandbox` can use secrets too (0.18.2 and later): name them in `secrets`,
and add their hosts to `allow_net`. The key needs `secrets:use`, or `secrets:use:<NAME>` for each
name (in the console: Sandbox eval only, then a choice under Secrets); full access has both.

```python
res = slice.eval_sandbox(
    'const r = await fetch("https://api.openai.com/v1/models", '
    '{ headers: { authorization: "Bearer " + process.env.OPENAI_API_KEY } }); r.status',
    allow_net=["api.openai.com"],
    secrets=["OPENAI_API_KEY"],
)
```

The code holds a stand-in, so an agent that wrote it never sees the key. A name the key may not
use is `forbidden`, and one the account lacks is `secret_missing`.

### Schedules (Slice Cloud)

A schedule runs a function on a cron, in UTC, with a fixed input (0.18.3 and later). Each run is
an ordinary run of the function's live version: it counts toward your monthly runs and shows in
the run log with `via` `schedule`.

```python
s = slice.schedules.create("report", cron="0 9 * * MON-FRI", input={"team": "sales"})
print(s.description, s.next)  # "every Monday to Friday at 09:00 UTC", the next three runs
page = slice.schedules.list("report")  # page.schedules and page.limits; list() for the whole account
slice.schedules.update(s.id, enabled=False)  # also cron, input, pause_after
slice.schedules.preview("*/15 * * * *")  # valid, description, next, allowed, ...; not stored
slice.schedules.delete(s.id)
runs = slice.functions.runs("report", via="schedule").runs
```

The cron has five fields (minute, hour, day of month, month, day of week) and takes `*`, ranges,
lists, steps, names (`MON`, `JAN`) and `@hourly`, `@daily`, `@weekly`, `@monthly`. A schedule turns
itself off after `pause_after` failed runs in a row (3 by default, 0 never) with `paused_reason`
`failures`; `update(id, enabled=True)` turns it back on and clears the count. `update` keeps what
it is not given, and `input=None` clears the input. `create` sends an `Idempotency-Key`, so a
retry cannot add the schedule twice. Plans: Free 1 schedule at most hourly, Pro 5 every 5 minutes,
Growth 20 and Scale 50 every minute; past a limit the call fails with `limit`. Listing and
`preview` need `account:read`, the rest `functions:write`. None of these calls is charged.

In the function (JavaScript or TypeScript), a scheduled run gets the fixed input and
`ctx.schedule` with the schedule's `id` and the slot's time `at`, a good idempotency key:

```ts
export default async function (input, ctx) {
  const day = ctx.schedule?.at.slice(0, 10); // undefined when called any other way
  return { team: input.team, day };
}
```

### Errors

Every failure is a `SliceApiError` with `code`, `message`, `status` and `request_id`. API codes:
`bad_request`, `unauthorized`, `forbidden`, `payload_too_large`, `rate_limited`, `quota_exceeded`,
`overloaded`, `not_found`, `internal`, and for secrets `conflict`, `in_use`, `limit`, `no_plan`,
`stale_key`, `unknown_secret`, `secret_missing` (a run that names a secret the account does not have),
`secrets_unavailable` and `secrets_unconfigured`. Schedules use `limit` and `no_plan` too. The
client adds `timeout`, `network_error`, `local_runtime_error` and `unsupported` (with `status` 0).

Slice Cloud calls retry `503 overloaded` up to 3 times and `429 rate_limited` (burst limit, or
the key's runs in flight are all taken) up to 8 times, with exponential backoff (200, 400, 800 ms
plus jitter, at most 5 s) or `Retry-After` when sent. Other errors are not retried.

## Inside the sandbox

- **Modules**: Node built-ins (`node:crypto`, `node:zlib`, `node:buffer`, `node:util`,
  `node:events`, `node:stream` and others) and Web APIs (`fetch`, `URL`, `TextEncoder`,
  `crypto.subtle`). No npm packages: importing one fails with a module-not-found error. Bundle
  dependencies into a `.cas` with `slice pack` and pass `cas_digest` (Slice Cloud, paid plans).
- **Result**: the value of a top-level `return` or of the last statement, with or without
  top-level `await`. JSON-able values come back as Python data.
- **Refusals**: a refused network, file, subprocess or environment call throws an error with
  `e.code` (`ERR_SLICE_NET_DENIED` and so on) that the code can catch.
- **State within a run**: `Slice.kv` stores strings; `Slice.checkpoint()` and `Slice.restore(id)`
  roll back `Slice.kv` and the virtual file system (allowed unless `checkpoints=False`).
- **Host calls**: `Slice.hostCall(name, payload)` reaches a function of your program in local mode
  only (see "Host calls" below). Slice Cloud refuses it.

## Local mode

One long-lived `slice mcp` process per client, the MCP handshake, then calls matched by JSON-RPC
id, so concurrent calls from several threads are fine (the process answers them in turn). The
binary is found in this order: `binary_path`, `SLICE_BINARY_PATH`, the `slicevm-cli` package
(`pip install "slicevm[local]"`). The process is killed when Python exits; a call that does not
answer within `timeout_ms` kills it, and the next call starts a new one.

Every call sends the hosted defaults (25,000,000 fuel, 8,192 KB) unless you pass your own, and the
process starts with a fuel ceiling of 200,000,000 so Scale-sized budgets work. Differences from
Slice Cloud:

| Field or option | Local behavior |
| :--- | :--- |
| `telemetry` | Measured by the runtime; `cas_mmap_us` is 0 and `mpk_domain` is `"none"` |
| `server_timing` | Always empty |
| `allow_net` | Honored per call, only for hosts the process also allows: `Slice(local_args=["--allow-net=<host>"])` |
| Private networks | A granted name that resolves to a loopback, private or link-local address is refused, as on Slice Cloud; `local_args=["--allow-private-networks"]` allows it |
| `artifacts` | `True` or `False`; `"store"` raises `unsupported` |
| `Slice.kv` | Shared by all calls of one client (Slice Cloud starts every run empty) |
| `cas_digest`, `upload_cas`, `functions`, `artifacts.*`, `secrets`, `schedules` | Raise `unsupported` (for secrets locally: `slice run --env-file=.env --secret=NAME@host`) |
| `host_calls` | Local only (runtime 0.18.2); Slice Cloud raises `unsupported` |

### Host calls (local mode)

With runtime 0.18.2 or newer, the code can call functions of your program by name, for example to
reach your tools while the sandbox has no network access at all:

```python
from slicevm import Slice


def search(payload):
    query = payload["q"]  # Untrusted: validate before use.
    return search_index(query)


with Slice(local=True) as slice:
    res = slice.eval_sandbox(
        'const hits = await Slice.hostCall("search", { q: "slice" }); return hits.length;',
        host_calls={"search": search},
    )
```

- The call travels over the `slice mcp` stdio pipe; no host or port is opened, so `allow_net` can
  stay empty.
- Only the names you pass are callable. Any other name, and every name in a call without
  `host_calls`, is refused inside the sandbox with `ERR_SLICE_EXT_DENIED` and listed in
  `denied_capabilities`.
- A handler gets one argument, the payload the code sent (`None` for none). It comes from the
  code you are sandboxing, so validate it like any other untrusted input.
- The return value goes back to the code as JSON (`None` becomes `null`). A handler may be a
  coroutine function: the sync client runs it with `asyncio.run`, `AsyncSlice` on your event
  loop. A value that is not JSON (a `set`, `nan`) and a raised exception reject the code's
  `Slice.hostCall` with an `Error` carrying the message, so keep secrets out of exception messages.
- Calls run one at a time (also under `Promise.all`), each on its own thread. The payload may be
  up to 1 MiB and the result up to 2 MiB.
- Time spent in a handler does not count against the run's own `timeout_ms` or fuel; the
  client's `timeout_ms` (default 30,000) bounds the whole run. A handler that never returns ends
  the call with a `timeout` error and the `slice mcp` process is restarted.
- Not with `deterministic_seed` (raises `unsupported`): the runtime refuses host calls in
  deterministic runs. Nested `Slice.evalSandbox` children cannot use them.

## Slice Cloud

`POST {base_url}/v1/sandbox/eval` and the other `/v1` routes with `Authorization: Bearer <key>`,
over the standard library's `urllib`. Make a key at [slicevm.com/console](https://slicevm.com/console/)
(Free plan, no card).

## Building a tool for another agent framework

`slicevm.tool` has the pieces the LangChain and OpenAI Agents integrations share: the input
schema, the description the model sees (`default_description`), and the run summary the model
gets back (`tool_run`, `summary`, `image_files`).

## License

MIT
