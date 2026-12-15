"""The /benchmark_mcp page — tool calling where the tools come from a real
MCP server over stdio (benchmarks/mcp_calls.py).

Reuses the shared benchmark-suite page + BenchmarkRunner machinery from
benchmark_views/benchmarks.runner; only the spec set, runner instance, and
endpoints differ.
"""

import json

from flask import Response, abort, request

import db

from benchmarks.runner import MCP_BENCHMARK_SPECS

from .benchmark_views import render_benchmark_page
from .core import app, mcp_benchmark_runner

MCP_BENCHMARK_DESCRIPTIONS: dict[str, str] = {
    "mcp_sanity": (
        "Does MCP work at all: the server exposes one tool, random. Correct "
        "iff it is called exactly once."
    ),
    "mcp_order": (
        "The server exposes f1, f2, f3, each returning a random string of "
        "letters. Call all three in the order the prompt names (one of the 6 "
        "orderings, shuffled), each exactly once, and reply with their outputs "
        "joined by commas in that order."
    ),
    "mcp_route": (
        "The server exposes f1, f2, f3. f1 returns the name of the tool to call "
        "next (f2 or f3); call exactly that one and reply with its output — a "
        "data-dependent dispatch."
    ),
    "mcp_pipe": (
        "The server exposes f1 (returns a random string) and f2(text), which "
        "returns letters derived from text under a per-trial key. Call f1, "
        "pass its output to f2 unchanged, and reply with f2's output — the "
        "one test with an argument."
    ),
    "mcp_retry": (
        "The server exposes f1, whose first call returns an MCP error saying "
        "the tool is temporarily unavailable. Correct iff f1 is called exactly twice and the "
        "reply is the string the second call returned."
    ),
}

MCP_INTRO = (
    "Tool calling over MCP: each trial starts the benchmark MCP server "
    "(mcp_servers/benchmark_server.py) over stdio, lists its tools through the "
    "same LlamaIndex MCP client the MCP chat agent uses, and runs one "
    "FunctionAgent turn with them. Calls are scored from the server's own call "
    "log, so only calls (and arguments) that reached the server count. Replies are compared "
    "exactly, after trimming whitespace. Trials are capped at 60s; after 2 "
    "timeouts the benchmark is abandoned and marked failed."
)


@app.route("/benchmark_mcp")
def benchmark_mcp_page() -> str:
    return render_benchmark_page(
        "Benchmark MCP", MCP_INTRO,
        MCP_BENCHMARK_SPECS, MCP_BENCHMARK_DESCRIPTIONS,
        "benchmark_mcp_state", "benchmark_mcp_start", "benchmark_mcp_stop",
        history_endpoint="benchmark_mcp_history",
    )


@app.route("/benchmark_mcp/state")
def benchmark_mcp_state() -> Response:
    mcp_benchmark_runner.ensure_targets_populated()
    return app.response_class(
        json.dumps(mcp_benchmark_runner.get_state()),
        mimetype="application/json",
    )


@app.route("/benchmark_mcp/history")
def benchmark_mcp_history() -> Response:
    """Stored per-cell results for this suite; kept off the once-a-second
    /state poll (see benchmark_basic_history)."""
    return app.response_class(
        json.dumps(db.benchmark_history("mcp")),
        mimetype="application/json",
    )


@app.route("/benchmark_mcp/start", methods=["POST"])
def benchmark_mcp_start() -> Response:
    target_uuid = request.args.get("target_uuid") or request.form.get("target_uuid")
    target_uuids = [target_uuid] if target_uuid else None
    # `bench` selects one cell; absent runs the whole row.
    raw_bench = request.args.get("bench") or request.form.get("bench")
    bench_indices = None
    if raw_bench not in (None, ""):
        try:
            bench_indices = [int(raw_bench)]
        except ValueError:
            abort(400, "bench must be an integer")
    try:
        started = mcp_benchmark_runner.start(
            app, target_uuids=target_uuids, bench_indices=bench_indices
        )
    except ValueError as e:
        abort(400, str(e))
    return app.response_class(
        json.dumps({"started": started}),
        mimetype="application/json",
    )


@app.route("/benchmark_mcp/stop", methods=["POST"])
def benchmark_mcp_stop() -> Response:
    mcp_benchmark_runner.stop()
    return app.response_class(
        json.dumps({"stopping": True}),
        mimetype="application/json",
    )
