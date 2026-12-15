"""MCP tools as LlamaIndex FunctionTools whose output is plain text.

LlamaIndex's `McpToolSpec` returns the MCP client's `CallToolResult` object
from every tool call, and the agent stringifies it for the model, so the model
reads the pydantic repr — `meta=None content=[TextContent(type='text',
text='...', annotations=None, meta=None)] structuredContent={...}
isError=False` — and has to dig the value out of it. A small model passes that
whole repr on as the next tool's argument (measured on /benchmark_mcp's
mcp_pipe). `PlainTextMcpToolSpec` returns `result_text(result)` instead: what
the server said, as text.
"""

import json
from typing import Callable

from llama_index.tools.mcp import McpToolSpec
from mcp import types


def _block_text(block: object) -> str:
    """One content block as text. Text is itself; anything else becomes a
    short bracketed note, so the model knows something was there without
    getting bytes it can't read."""
    if isinstance(block, types.TextContent):
        return block.text
    if isinstance(block, types.ImageContent):
        return f"[image {block.mimeType}]"
    if isinstance(block, types.AudioContent):
        return f"[audio {block.mimeType}]"
    if isinstance(block, types.EmbeddedResource):
        resource = block.resource
        if isinstance(resource, types.TextResourceContents):
            return resource.text
        return f"[resource {resource.uri}]"
    if isinstance(block, types.ResourceLink):
        return f"[resource link {block.uri}]"
    return f"[{getattr(block, 'type', type(block).__name__)}]"


def result_text(result: types.CallToolResult) -> str:
    """The text a model should see for one tool call.

    Content blocks are joined by newlines. `structuredContent` is used only
    when there is no content: a server that sends both (FastMCP does) sends
    the same value twice. An error result is marked as one, since the server's
    message alone need not say so."""
    text = "\n".join(_block_text(b) for b in result.content)
    if not text and result.structuredContent is not None:
        text = json.dumps(result.structuredContent)
    if result.isError and not text.lower().startswith("error"):
        return f"Error: {text}" if text else "Error"
    return text


class PlainTextMcpToolSpec(McpToolSpec):
    """`McpToolSpec` whose tools return `result_text(...)` of each call."""

    def _create_tool_fn(self, tool_name: str) -> Callable:
        async def async_tool_fn(**kwargs) -> str:
            return result_text(await self.client.call_tool(tool_name, kwargs))

        return async_tool_fn
