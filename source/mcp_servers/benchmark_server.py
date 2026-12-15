"""MCP server for the /benchmark_mcp suite: no-argument tools whose names,
descriptions and return values the benchmark sets per trial.

The MCP client the benchmark uses (LlamaIndex `BasicMCPClient`) opens a new
stdio session — a new process of this server — for the tool listing and for
every tool call. So the server keeps no state in memory. Each process reads
the trial's tools from the environment and appends one line per call to a
log file, and that log is the benchmark's record of which calls reached the
server, in what order.

Environment:
    RAINBOX_MCP_BENCH_TOOLS  JSON object: tool name -> {"description": str,
                             "returns": str}. Only these tools are exposed.
    RAINBOX_MCP_BENCH_LOG    path of the call log; each call appends its
                             tool name and a newline.

Not listed in mcp.json: the chat agent has no use for it.
"""

import json
import os
from typing import Callable

from mcp.server.fastmcp import FastMCP

TOOLS_ENV = "RAINBOX_MCP_BENCH_TOOLS"
LOG_ENV = "RAINBOX_MCP_BENCH_LOG"


def _make_tool(name: str, returns: str, log_path: str) -> Callable[[], str]:
    def tool() -> str:
        # O_APPEND: calls are sequential processes, and each line lands whole.
        fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (name + "\n").encode())
        finally:
            os.close(fd)
        return returns

    tool.__name__ = name
    return tool


def build_server(tools: dict[str, dict[str, str]], log_path: str) -> FastMCP:
    server = FastMCP("benchmark")
    for name, spec in tools.items():
        server.add_tool(
            _make_tool(name, spec["returns"], log_path),
            name=name,
            description=spec["description"],
        )
    return server


if __name__ == "__main__":
    build_server(
        json.loads(os.environ[TOOLS_ENV]), os.environ[LOG_ENV]
    ).run()
