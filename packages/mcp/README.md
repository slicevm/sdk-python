# slicevm-mcp

<!-- MCP Registry ownership check (registry.modelcontextprotocol.io); keep this line. mcp-name: io.github.slicevm/mcp -->

Slice AI Code Mode as a [Model Context Protocol](https://modelcontextprotocol.io) server for
Python environments: the same as `npx @slicevm/mcp`. Your agent gets a sandbox that runs untrusted
TypeScript and JavaScript with deterministic fuel limits, a memory cage, deny-all networking and
egress DLP.

```sh
claude mcp add slice -- uvx slicevm-mcp        # Claude Code, one line
uvx slicevm-mcp                                # local mode: runs on your machine, no account
SLICE_API_KEY=<key> uvx slicevm-mcp            # cloud mode: runs on Slice Cloud
```

Two modes:

- **Local mode** (default) runs `slice mcp` (JSON-RPC 2.0 over stdio) with the binary from
  [`slicevm-cli`](https://pypi.org/project/slicevm-cli/). Free, offline, no account.
- **Cloud mode** (when `SLICE_API_KEY` or `--api-key` is set) bridges stdio to the hosted MCP
  endpoint `https://api.slicevm.com/mcp`. Code runs in a fresh isolate on Slice servers, and your
  deployed functions appear as tools. `--local` forces local mode even with a key.

## Local mode

Tools: `slice_eval_ts` (run TS/JS in a fresh sandbox; files written under `/artifacts` come back as
images or text), `slice_kv_set`, `slice_kv_get` and `slice_checkpoint`. The server describes the
sandbox to the agent itself: instructions at `initialize`, and the `slice://types/slice.d.ts` and
`slice://docs/sandbox` resources.

Flags pass through to `slice mcp` unchanged:

| Flag | Meaning |
| :--- | :--- |
| `--allow-read=<prefix>`, `--allow-write=<prefix>` | Virtual file system access under a prefix (repeatable) |
| `--allow-net=<host>` | Allow egress to a host (repeatable); the default is deny all |
| `--allow-env=<key>` | Let code read this environment variable (repeatable) |
| `--fuel=<n>`, `--memory=<bytes>` | Session ceilings; per-call values are capped by them |
| `--audit-egress=<secret>` | Trap any egress containing this secret, raw or Base64 (repeatable) |
| `--audit-egress=auto` | Guard every `.env` value whose name looks sensitive (`SECRET`, `TOKEN`, `KEY`, `PASSWORD`, `PRIVATE`) |
| `--smoke-test` | Run a short self-test and exit |

Per-call arguments can narrow what the server grants, never widen it. Every flag:
[MCP for AI agents][slicevm-docs-cloud-mcp-local-mode].

### Claude Desktop, Cursor, Windsurf

```json
{
  "mcpServers": {
    "slice": { "command": "uvx", "args": ["slicevm-mcp"] }
  }
}
```

## Cloud mode

```json
{
  "mcpServers": {
    "slice": { "command": "uvx", "args": ["slicevm-mcp"], "env": { "SLICE_API_KEY": "<key>" } }
  }
}
```

Make a key at [slicevm.com/console](https://slicevm.com/console/) (Free plan, no card). Local-only
flags are ignored in cloud mode with one warning on stderr; sandbox policy is set by Slice Cloud.
`SLICE_API_URL` overrides the endpoint's origin. `--smoke-test` checks `initialize`, `tools/list`
and `slice_eval_ts(1 + 1)` against the endpoint.

Clients that support remote MCP servers can connect to `https://api.slicevm.com/mcp` directly.

## License

MIT

[slicevm-docs-cloud-mcp-local-mode]: https://slicevm.com/docs/cloud/mcp/#local-mode
