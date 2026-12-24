# slicevm-cli

The [Slice](https://slicevm.com) JS/TS microVM runtime as a Python package: the `slice` command
and its binary, with no Rust toolchain. Each wheel carries the prebuilt binary for one platform.

```sh
pip install slicevm-cli          # or: uv tool install slicevm-cli
uvx --from slicevm-cli slice --version
```

## Publish a tool for your AI in four commands

```sh
slice init my-tools --template=cloud && cd my-tools
slice cloud signup               # free account, no card
slice cloud deploy               # bundles, checks and publishes the function and its MCP server
slice cloud keys create my-agent --mcp reports
```

Then add the server to your agent: [Get started][slicevm-docs-get-started].

## Run TypeScript locally

```ts
// app.ts
const xs: number[] = [1, 2, 3];
console.log("sum", xs.reduce((a, b) => a + b, 0));
```

```sh
slice run app.ts                 # sum 6
```

Every command: [Slice CLI reference](https://slicevm.com/docs/general/getting-started-and-cli/)
and [Slice Cloud from the CLI][slicevm-docs-cloud-cli].

## Update

```sh
slice upgrade
```

`slice upgrade` checks PyPI for a newer `slicevm-cli` and updates it the way you installed it:
`uv tool upgrade slicevm-cli` for `uv tool install`, `pipx upgrade slicevm-cli` for pipx. With
pip it prints `pip install -U slicevm-cli` for you to run in the right environment, and `uvx`
fetches the newest version on its next run. Before 0.17.2, update with those commands yourself.

## Supported platforms

| Platform | Wheel tag |
| :--- | :--- |
| Linux x86_64 (glibc) | `manylinux_2_<glibc>_x86_64`, the newest glibc the binary needs (2.35) |
| Linux arm64 (glibc) | `manylinux_2_<glibc>_aarch64`, the newest glibc the binary needs (2.35) |
| macOS Apple Silicon | `macosx_11_0_arm64` |
| macOS Intel | `macosx_10_12_x86_64` |
| Windows x64 | `win_amd64` |
| Windows arm64 | `win_arm64` |

Each binary is the runtime's own release binary, checked against its build attestation before it
is packed. Elsewhere (Alpine and other musl Linux) pip installs a fallback wheel without a
binary, and `slice` prints the supported platforms and how to use your own build.

## Using your own binary

Set `SLICE_BINARY_PATH` to a `slice` you built (`cargo build --release` in
[slicevm/slice](https://github.com/slicevm/slice)); `slice`, `slicevm` and `slicevm-mcp` use it.

## Programmatic API

```python
from slicevm_cli import binary_path, current_target, supported_targets

print(binary_path())  # absolute Path of the binary; SliceBinaryNotFoundError when there is none
```

## Versions

`slicevm-cli` always has the runtime's version (`slice --version`). The libraries (`slicevm`,
`slicevm-mcp` and the integrations) have their own patch version on the same `major.minor` line.

## License

MIT

[slicevm-docs-cloud-cli]: https://slicevm.com/docs/cloud/cli/
[slicevm-docs-get-started]: https://slicevm.com/docs/get-started/
