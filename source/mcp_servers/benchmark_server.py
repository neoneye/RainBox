"""MCP server for the /benchmark_mcp suite: tools whose names, descriptions
and behaviour the benchmark sets per trial.

The MCP client the benchmark uses (LlamaIndex `BasicMCPClient`) opens a new
stdio session — a new process of this server — for the tool listing and for
every tool call. So the server keeps no state in memory. Each process reads
the trial's tools from the environment and appends one line per call to a
log file, and that log is the benchmark's record of which calls reached the
server, with what arguments, in what order. It is also the server's only
memory between calls: a tool that fails its first calls counts its earlier
calls there.

Environment:
    RAINBOX_MCP_BENCH_TOOLS  JSON object: tool name -> spec. Only these
                             tools are exposed. A spec has:
        description  str, required.
        returns      str: the tool takes no arguments and returns this.
        keyed        str: the tool takes one argument, `text`, and returns
                     keyed_letters(<this key>, text) — a string the model
                     cannot produce without calling the tool on that text.
        fail_first   int, optional: the first this-many calls of the tool
                     return an MCP error carrying `error` instead.
        error        str: the error message for those calls.
    RAINBOX_MCP_BENCH_LOG    path of the call log; each call appends one JSON
                             object, {"tool": name, "args": {...}}, and a
                             newline.

Not listed in mcp.json: the chat agent has no use for it.
"""

import hashlib
import json
import os
import string
from typing import Any, Callable

from mcp.server.fastmcp import FastMCP

TOOLS_ENV = "RAINBOX_MCP_BENCH_TOOLS"
LOG_ENV = "RAINBOX_MCP_BENCH_LOG"

KEYED_LENGTH = 8


def keyed_letters(key: str, text: str) -> str:
    """KEYED_LENGTH letters derived from `text` under `key`. Deterministic,
    so the benchmark computes the expected reply; keyed, so the model can't."""
    digest = hashlib.sha256(f"{key}\0{text}".encode()).digest()
    return "".join(
        string.ascii_letters[b % len(string.ascii_letters)]
        for b in digest[:KEYED_LENGTH]
    )


def read_log(log_path: str) -> list[dict[str, Any]]:
    try:
        with open(log_path) as f:
            return [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []


def _log_call(log_path: str, name: str, args: dict[str, Any]) -> int:
    """Append this call; return how many calls of `name` came before it."""
    earlier = sum(1 for e in read_log(log_path) if e["tool"] == name)
    line = json.dumps({"tool": name, "args": args}) + "\n"
    # O_APPEND: calls are sequential processes, and each line lands whole.
    fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode())
    finally:
        os.close(fd)
    return earlier


def _make_tool(name: str, spec: dict[str, Any], log_path: str) -> Callable[..., str]:
    fail_first = int(spec.get("fail_first", 0))

    def respond(args: dict[str, Any], value: Callable[[], str]) -> str:
        if _log_call(log_path, name, args) < fail_first:
            # FastMCP turns the exception into an MCP error result.
            raise RuntimeError(spec["error"])
        return value()

    if "keyed" in spec:
        def keyed_tool(text: str) -> str:
            return respond({"text": text}, lambda: keyed_letters(spec["keyed"], text))
        return keyed_tool

    def plain_tool() -> str:
        return respond({}, lambda: spec["returns"])
    return plain_tool


def build_server(tools: dict[str, dict[str, Any]], log_path: str) -> FastMCP:
    server = FastMCP("benchmark")
    for name, spec in tools.items():
        server.add_tool(
            _make_tool(name, spec, log_path),
            name=name,
            description=spec["description"],
        )
    return server


if __name__ == "__main__":
    build_server(
        json.loads(os.environ[TOOLS_ENV]), os.environ[LOG_ENV]
    ).run()
