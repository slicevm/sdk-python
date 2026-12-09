"""Slice MCP server for Python: `slicevm-mcp`, the same as `npx @slicevm/mcp`."""

from .cli import main, parse_args, parse_sse

__all__ = ["main", "parse_args", "parse_sse"]
