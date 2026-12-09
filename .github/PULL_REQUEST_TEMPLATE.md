## Summary

<!-- What does this change and why? Link the issue it fixes, if any. -->

## Packages

- [ ] `slicevm`
- [ ] `slicevm-mcp`
- [ ] `slicevm-langchain`
- [ ] `slicevm-openai-agents`
- [ ] `slicevm-cli`
- [ ] Release scripts or workflows (`scripts/pypi`, `.github`)
- [ ] Documentation only

## Checklist

- [ ] `uv run pytest` passes (with `SLICE_TEST_BINARY` for the local-mode tests)
- [ ] `uv run ruff check`, `uv run ruff format --check` and `uv run mypy` pass
- [ ] `uv run python scripts/check_text.py` passes (plain ASCII)
- [ ] No package version changes (versions are set at release time)
- [ ] Tests added or updated for new behavior or bug fixes
- [ ] Package README updated for user-facing changes
- [ ] No new runtime dependencies in `slicevm`
