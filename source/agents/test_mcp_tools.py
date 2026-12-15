"""result_text: what a model sees for one MCP tool call."""

from mcp import types

from agents.mcp_tools import result_text


def _result(*content, structured=None, is_error=False) -> types.CallToolResult:
    return types.CallToolResult(
        content=list(content), structuredContent=structured, isError=is_error
    )


def _text(s: str) -> types.TextContent:
    return types.TextContent(type="text", text=s)


def test_text_content_is_the_text_alone():
    assert result_text(_result(_text("olleh"), structured={"result": "olleh"})) == "olleh"


def test_text_blocks_join_by_newline():
    assert result_text(_result(_text("a"), _text("b"))) == "a\nb"


def test_structured_content_used_when_there_is_no_content():
    assert result_text(_result(structured={"n": 3})) == '{"n": 3}'


def test_non_text_blocks_become_notes():
    image = types.ImageContent(type="image", data="AAAA", mimeType="image/png")
    assert result_text(_result(_text("see"), image)) == "see\n[image image/png]"


def test_embedded_text_resource_is_its_text():
    res = types.EmbeddedResource(type="resource", resource=types.TextResourceContents(
        uri="file:///notes.txt", text="hi", mimeType="text/plain"))
    assert result_text(_result(res)) == "hi"


def test_error_is_marked_unless_it_says_so_itself():
    assert result_text(_result(_text("busy"), is_error=True)) == "Error: busy"
    said = "Error executing tool f1: busy"
    assert result_text(_result(_text(said), is_error=True)) == said
    assert result_text(_result(is_error=True)) == "Error"
