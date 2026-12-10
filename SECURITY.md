# Security Policy

This repository publishes the Slice Python packages: `slicevm`, `slicevm-mcp`, `slicevm-langchain`,
`slicevm-openai-agents` and `slicevm-cli` (with the runtime binary inside its platform wheels).
People install them to run untrusted code, so we treat their integrity and their security
boundaries as critical.

## Supported versions

| Version | Supported |
| :--- | :--- |
| `0.17.x` (current) | Yes |
| `< 0.17.0` | No, upgrade to the latest `0.17.x` |

The packages form two version groups on one release line: `slicevm-cli` follows the runtime
version, and the libraries have their own patch version. A fix ships as a new patch release of
the group it affects (see [RELEASING.md](RELEASING.md)).

## What to report here

- **Package integrity**: a published file that does not match this repository, a missing or invalid
  PyPI attestation, or a way to make the release workflow publish something it should not.
- **Binary resolution**: a way to make `slicevm-cli`, `slicevm-mcp` or `slicevm` run a binary other
  than the intended one (other than the documented `SLICE_BINARY_PATH` and `binary_path` overrides).
- **MCP server**: a way for a client or for evaluated code to widen the capabilities the server was
  started with, or to read secrets registered with `--audit-egress`.
- **SDK**: an API key sent anywhere other than the configured `base_url`, or leaked into logs,
  errors or results.

A sandbox escape, a capability bypass, or a fuel, memory or time limit that does not hold is a
runtime issue. Report it to [slicevm/slice](https://github.com/slicevm/slice/security/advisories/new)
instead. If you are not sure which one it is, report it here and we will move it.

## Reporting a vulnerability

**Do not open a public issue.** Report privately through GitHub:
[Security, Advisories, Report a vulnerability](https://github.com/slicevm/sdk-python/security/advisories/new).

Please include the package, its version, your OS and Python version, the smallest reproduction you
can share, and what you expected and what happened.

We aim to acknowledge reports within 48 hours and to give a fix or a timeline within 7 days for
confirmed issues. We credit reporters in the advisory unless you ask us not to.

## How releases are protected

- Packages are published only from the `release` workflow in this repository, through PyPI trusted
  publishing (GitHub OIDC). No PyPI token is stored anywhere.
- Every file carries a PEP 740 attestation that links it to the workflow run and commit; PyPI shows
  it on each file's page.
- The runtime binary in each `slicevm-cli` wheel is built in that run from the runtime's release
  tag, with no build cache, and its version is checked before it is packed.
- Publishing requires a maintainer's approval of the `pypi` environment, and only from `main`.
- Changes reach `main` only through reviewed pull requests.
