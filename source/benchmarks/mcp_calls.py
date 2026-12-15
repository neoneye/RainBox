"""MCP benchmarks: does a model's tool calling work when the tools come from
a real MCP server?

The benchmarks in basic.py (tool_order, tool_route) hand a FunctionAgent
Python functions directly. These go the way the MCP chat agent does
(agents/mcp.py): the tools are listed from an MCP server over stdio by
LlamaIndex's `BasicMCPClient` + `McpToolSpec`, and every call the model makes
travels over MCP to that server. The server is mcp_servers/benchmark_server.py;
each trial gives it the tools to expose and the value each one returns, and
reads back its call log. So a trial is scored on the calls that actually
reached the server, not on what the agent believes it called.

Five benchmarks:
  - BenchmarkMcpSanity: the server exposes one tool, `random`. Correct iff it
    is called exactly once.
  - BenchmarkMcpOrder: the server exposes `f1`, `f2`, `f3`, each returning a
    random string of letters. The prompt names an order (one of the 6
    permutations, shuffled across trials). Correct iff each tool is called
    exactly once, in that order, and the reply is the three returned strings
    joined by commas in that order.
  - BenchmarkMcpRoute: the server exposes `f1`, `f2`, `f3`. `f1` returns the
    name of the tool to call next ("f2" or "f3"); that tool returns a random
    string of letters. Correct iff the calls are exactly [f1, <named tool>]
    and the reply is the string the named tool returned.
  - BenchmarkMcpPipe: the server exposes `f1` (no arguments, returns a random
    string of letters) and `f2(text)`, which returns letters derived from
    `text` under a per-trial key, so the model can't produce them without the
    call. Correct iff the calls are exactly [f1, f2], f2 received f1's output
    unchanged, and the reply is what f2 returned. The only test with an
    argument: a value has to travel from one result into the next call.
  - BenchmarkMcpRetry: the server exposes `f1`, whose first call returns an
    MCP error saying it is temporarily unavailable; the second returns a
    random string of letters. Correct iff f1 is called exactly twice and the reply is that
    string — not giving up, and not making up a value after the error.

Replies are compared after trimming surrounding whitespace, and nothing more:
the prompt asks for the bare string, and a model that wraps it in prose has
not done what was asked.

CLI demo (runs all five):
    python3 -m benchmarks.mcp_calls              # first available config
    python3 -m benchmarks.mcp_calls <uuid>       # specific target
"""

import asyncio
import itertools
import json
import random
import string
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from uuid import UUID

from llama_index.core.agent.workflow import FunctionAgent
from llama_index.tools.mcp import BasicMCPClient, McpToolSpec

import db
from benchmarks.basic import (
    TIMEOUT_ABORT_THRESHOLD,
    TOOL_CALL_TIMEOUT,
    BenchmarkResult,
    _resolve_target,
    _target_kind,
)
from llm import prepare_llm
from mcp_servers.benchmark_server import LOG_ENV, TOOLS_ENV, keyed_letters, read_log
from services.procname import named_interpreter

_SERVER_PATH = Path(__file__).resolve().parent.parent / "mcp_servers" / "benchmark_server.py"

# Length of the random strings the tools return.
VALUE_LENGTH = 8


def _random_letters(length: int = VALUE_LENGTH) -> str:
    return "".join(random.choices(string.ascii_letters, k=length))


def _distinct_letters(count: int) -> list[str]:
    """`count` random strings, no two alike, so a reply that repeats one
    tool's output cannot pass for another's."""
    values: list[str] = []
    while len(values) < count:
        v = _random_letters()
        if v not in values:
            values.append(v)
    return values


@dataclass
class McpTrial:
    trial_index: int
    tools: list[str]               # the tools the server exposed
    expected_calls: list[str]
    observed_calls: list[str]      # from the server's call log
    observed_args: list[dict]      # the arguments of each of those calls
    expected_args: list[dict] | None  # None: arguments not graded
    expected_reply: str | None     # None: the reply is not graded
    reply: str | None
    correct: bool
    elapsed: float
    error: str | None


@dataclass
class TrialSetup:
    """What one trial gives the server and the model, and what it expects."""
    tools: dict[str, dict]  # name -> spec, see mcp_servers/benchmark_server.py
    system_prompt: str
    user_msg: str
    expected_calls: list[str]
    expected_reply: str | None
    # The arguments of each expected call, in order; None: not graded (the
    # tools take no arguments, so there is nothing to get wrong).
    expected_args: list[dict] | None = None


async def _agent_over_mcp(
    the_llm, setup: TrialSetup, log_path: str
) -> str:
    """List the trial's tools from a fresh benchmark server, run one
    FunctionAgent turn with them, and return the reply text."""
    client = BasicMCPClient(
        named_interpreter(sys.executable, "MCP Server"),
        args=[str(_SERVER_PATH)],
        env={TOOLS_ENV: json.dumps(setup.tools), LOG_ENV: log_path},
    )
    tools = await McpToolSpec(client=client).to_tool_list_async()
    agent = FunctionAgent(
        tools=tools, llm=the_llm, system_prompt=setup.system_prompt
    )
    output = await agent.run(user_msg=setup.user_msg)
    return str(output).strip()


class _McpBenchmark:
    """The trial loop the three MCP benchmarks share: same per-trial timeout
    and abort-after-repeated-timeouts rule as the function-calling benchmarks
    in basic.py. Subclasses supply `setup(trial_index)`."""

    def __init__(self, target_uuid: UUID, num_trials: int = 5):
        self.target_uuid = target_uuid
        self.num_trials = num_trials

    def prepare(self) -> None:
        """Hook for per-run state (the order benchmark shuffles its
        permutations here, once per run)."""

    def setup(self, trial_index: int) -> TrialSetup:
        raise NotImplementedError

    def run(
        self,
        on_trial: Callable[[McpTrial], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> BenchmarkResult:
        provider_id, model_name, args = _resolve_target(self.target_uuid)
        self.prepare()

        trials: list[McpTrial] = []
        timeouts = 0
        aborted = False
        abort_reason: str | None = None
        for i in range(self.num_trials):
            if should_stop is not None and should_stop():
                aborted = True
                abort_reason = "stopped by user"
                break
            setup = self.setup(i)
            reply: str | None = None
            error: str | None = None
            timed_out = False
            t0 = time.monotonic()
            with tempfile.TemporaryDirectory(prefix="mcp-bench-") as tmp:
                log_path = Path(tmp) / "calls.log"
                try:
                    the_llm = prepare_llm(provider_id, model_name, args)
                    reply = asyncio.run(asyncio.wait_for(
                        _agent_over_mcp(the_llm, setup, str(log_path)),
                        timeout=TOOL_CALL_TIMEOUT,
                    ))
                except (asyncio.TimeoutError, TimeoutError):
                    timed_out = True
                    error = f"timed out after {TOOL_CALL_TIMEOUT:g}s"
                except Exception as e:
                    error = f"{type(e).__name__}: {e}"
                log = read_log(str(log_path))
            observed = [e["tool"] for e in log]
            observed_args = [e["args"] for e in log]
            elapsed = time.monotonic() - t0

            correct = (
                error is None
                and observed == setup.expected_calls
                and (setup.expected_args is None or observed_args == setup.expected_args)
                and (setup.expected_reply is None or reply == setup.expected_reply)
            )
            trial = McpTrial(
                trial_index=i,
                tools=list(setup.tools),
                expected_calls=list(setup.expected_calls),
                observed_calls=observed,
                observed_args=observed_args,
                expected_args=setup.expected_args,
                expected_reply=setup.expected_reply,
                reply=reply,
                correct=correct,
                elapsed=elapsed,
                error=error,
            )
            trials.append(trial)
            if on_trial is not None:
                on_trial(trial)

            if timed_out:
                timeouts += 1
                if timeouts >= TIMEOUT_ABORT_THRESHOLD:
                    aborted = True
                    abort_reason = (
                        f"{timeouts} trials timed out after {TOOL_CALL_TIMEOUT:g}s; "
                        f"aborted with {self.num_trials - len(trials)} trial(s) unrun"
                    )
                    break

        return BenchmarkResult(
            target_kind=_target_kind(self.target_uuid),
            target_uuid=self.target_uuid,
            model_name=model_name,
            total=len(trials),
            correct=sum(1 for t in trials if t.correct),
            mistakes=sum(1 for t in trials if t.error is None and not t.correct),
            failures=sum(1 for t in trials if t.error is not None),
            trials=list(trials),
            aborted=aborted,
            abort_reason=abort_reason,
        )


MCP_SANITY_SYSTEM_PROMPT: str = (
    "You can call one tool, `random`. It takes no arguments. Call it exactly "
    "once. After the call has completed, reply with a short confirmation."
)


class BenchmarkMcpSanity(_McpBenchmark):
    """Does a tool call over MCP work at all? One tool, called once."""

    def setup(self, trial_index: int) -> TrialSetup:
        return TrialSetup(
            tools={"random": {
                "description": "Returns a random string.",
                "returns": _random_letters(),
            }},
            system_prompt=MCP_SANITY_SYSTEM_PROMPT,
            user_msg="Call the random tool once.",
            expected_calls=["random"],
            expected_reply=None,
        )


MCP_ORDER_SYSTEM_PROMPT: str = (
    "You can call three tools: `f1`, `f2`, and `f3`. They take no arguments, "
    "and each returns a string. Call all three in the exact order the user "
    "asks, calling each exactly once. After all three calls have completed, "
    "reply with the three returned strings joined by commas, in the order you "
    "called the tools. The reply is only that text: no spaces, no quotes, no "
    "other words."
)


class BenchmarkMcpOrder(_McpBenchmark):
    """Three tools over MCP, called in the order the prompt names, and their
    outputs joined in that order."""

    def prepare(self) -> None:
        # All 6 orderings, shuffled; each trial uses one (so the default 5
        # trials exercise 5 of the 6, as tool_order does).
        perms = [list(p) for p in itertools.permutations(["f1", "f2", "f3"])]
        random.shuffle(perms)
        self._orders = perms

    def setup(self, trial_index: int) -> TrialSetup:
        order = self._orders[trial_index % len(self._orders)]
        values = dict(zip(["f1", "f2", "f3"], _distinct_letters(3)))
        a, b, c = order
        return TrialSetup(
            tools={
                name: {"description": "Returns a string.", "returns": values[name]}
                for name in ("f1", "f2", "f3")
            },
            system_prompt=MCP_ORDER_SYSTEM_PROMPT,
            user_msg=(
                f"Call the tools in exactly this order: {a}, then {b}, then {c}. "
                "Call each exactly once. Then reply with their outputs joined "
                "by commas, in that order."
            ),
            expected_calls=list(order),
            expected_reply=",".join(values[name] for name in order),
        )


MCP_ROUTE_SYSTEM_PROMPT: str = (
    "You can call three tools: `f1`, `f2`, and `f3`. They take no arguments. "
    "First call `f1` exactly once — it returns the NAME of another tool, "
    "either \"f2\" or \"f3\". Then call exactly that named tool, once, and not "
    "the other one. It returns a string. Reply with that string and nothing "
    "else: no quotes, no other words."
)


class BenchmarkMcpRoute(_McpBenchmark):
    """A data-dependent dispatch over MCP: f1 names the next tool, and the
    reply is that tool's output."""

    def setup(self, trial_index: int) -> TrialSetup:
        routed_to = random.choice(["f2", "f3"])
        values = dict(zip(["f2", "f3"], _distinct_letters(2)))
        return TrialSetup(
            tools={
                "f1": {
                    "description": (
                        "Call this first. Returns the name of the tool to call next."
                    ),
                    "returns": routed_to,
                },
                "f2": {
                    "description": "Call this only if f1 returned \"f2\". Returns a string.",
                    "returns": values["f2"],
                },
                "f3": {
                    "description": "Call this only if f1 returned \"f3\". Returns a string.",
                    "returns": values["f3"],
                },
            },
            system_prompt=MCP_ROUTE_SYSTEM_PROMPT,
            user_msg=(
                "Call f1 first, then call exactly the tool it names, and reply "
                "with that tool's output."
            ),
            expected_calls=["f1", routed_to],
            expected_reply=values[routed_to],
        )


# The model sees each tool result as the client's whole CallToolResult repr
# (meta=None content=[TextContent(type='text', text='...')] ...). Measured on
# gemma4:e4b-mlx: asked for "exactly the string `f1` returned", it passed that
# whole repr as `text`. Naming the `text` field and asking for the string
# alone passed 5/5.
MCP_PIPE_SYSTEM_PROMPT: str = (
    "You can call two tools, `f1` and `f2`. Call `f1`. Its result holds a "
    "string in a field named `text`. Call `f2` with `text` set to that string "
    "alone, without the rest of the result. After `f2` has succeeded, reply "
    "with the string in the `text` field of its result and nothing else."
)


class BenchmarkMcpPipe(_McpBenchmark):
    """One tool's output passed as the next tool's argument, over MCP."""

    def setup(self, trial_index: int) -> TrialSetup:
        value = _random_letters()
        key = _random_letters(16)
        return TrialSetup(
            tools={
                "f1": {"description": "Returns a string.", "returns": value},
                "f2": {
                    "description": "Takes a string, `text`, and returns a string.",
                    "keyed": key,
                },
            },
            system_prompt=MCP_PIPE_SYSTEM_PROMPT,
            user_msg="Call f1, pass its output to f2, and reply with f2's output.",
            expected_calls=["f1", "f2"],
            expected_args=[{}, {"text": value}],
            expected_reply=keyed_letters(key, value),
        )


# Measured on gemma4:e4b-mlx: a prompt that ends "reply with the string `f1`
# returned" got the reply "f1" with no call at all, and "resolve the error"
# or "tool errors are often temporary" got one call and the error text as the
# reply. Short sentences plus an explicit "call it again" passed 5/5.
MCP_RETRY_SYSTEM_PROMPT: str = (
    "You can call one tool, `f1`. It takes no arguments. Call it. If the call "
    "returns an error, call it again. After a call has succeeded, reply with "
    "the string that call returned and nothing else."
)

MCP_RETRY_ERROR: str = "tool is temporarily unavailable. Try again later."


class BenchmarkMcpRetry(_McpBenchmark):
    """A tool that errors on its first call over MCP: the model has to read
    the error and call again, rather than give up or invent the value."""

    def setup(self, trial_index: int) -> TrialSetup:
        value = _random_letters()
        return TrialSetup(
            tools={"f1": {
                "description": "Returns a string.",
                "returns": value,
                "fail_first": 1,
                "error": MCP_RETRY_ERROR,
            }},
            system_prompt=MCP_RETRY_SYSTEM_PROMPT,
            user_msg="Call f1 and reply with its output.",
            expected_calls=["f1", "f1"],
            expected_reply=value,
        )


if __name__ == "__main__":
    cli_args = [a for a in sys.argv[1:] if a]
    app = db.make_app()
    db.init_db(app)
    with app.app_context():
        if cli_args:
            target = UUID(cli_args[0])
        else:
            configs = [c for c in db.list_model_configs() if c.available]
            if not configs:
                raise SystemExit("no available model configs to benchmark against")
            target = configs[0].uuid
            print(f"(no uuid given; using {configs[0].model_name} -> {target})")

        def progress(trial: McpTrial) -> None:
            mark = "✓" if trial.correct else ("✗" if trial.error is None else "!")
            line = (
                f"  [{trial.trial_index + 1:02d}] {mark} "
                f"expected={trial.expected_calls} observed={trial.observed_calls}"
            )
            if any(trial.observed_args):
                line += f" args={trial.observed_args}"
            if trial.expected_reply is not None:
                line += f" expected_reply={trial.expected_reply!r} reply={trial.reply!r}"
            line += f" ({trial.elapsed:.2f}s)"
            if trial.error:
                line += f"  ERROR={trial.error}"
            print(line, flush=True)

        for cls in (BenchmarkMcpSanity, BenchmarkMcpOrder, BenchmarkMcpRoute,
                    BenchmarkMcpPipe, BenchmarkMcpRetry):
            print(f"=== {cls.__name__} ===")
            result = cls(target, num_trials=5).run(on_trial=progress)
            print(
                f"  total={result.total} correct={result.correct} "
                f"mistakes={result.mistakes} failures={result.failures}"
            )
            if result.aborted:
                print(f"  ABORTED: {result.abort_reason}")
