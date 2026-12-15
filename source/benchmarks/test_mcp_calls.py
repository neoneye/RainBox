"""The MCP benchmarks against the real benchmark server and the real MCP
client, with a scripted agent in place of the model — so what is under test
is the plumbing (tools listed over stdio, calls reaching the server's log)
and the scoring, not any model."""

import asyncio
import json
import re
import sys
from uuid import uuid4

import pytest
from llama_index.tools.mcp import BasicMCPClient, McpToolSpec

import benchmarks.mcp_calls as mc
from mcp_servers.benchmark_server import LOG_ENV, TOOLS_ENV, keyed_letters, read_log


def _client(tools: dict, log_path) -> BasicMCPClient:
    return BasicMCPClient(
        sys.executable,
        args=[str(mc._SERVER_PATH)],
        env={TOOLS_ENV: json.dumps(tools), LOG_ENV: str(log_path)},
    )


def _text(tool_output) -> str:
    """The returned string inside the tool output's CallToolResult repr — the
    same text a model has to read it out of."""
    m = re.search(r"text='([^']*)'", str(tool_output.content))
    assert m, tool_output.content
    return m.group(1)


def test_server_exposes_only_the_given_tools_and_logs_each_call(tmp_path):
    log = tmp_path / "calls.log"
    tools = {
        "random": {"description": "Returns a random string.", "returns": "abcDEF"},
    }

    async def go():
        listed = await McpToolSpec(client=_client(tools, log)).to_tool_list_async()
        assert [t.metadata.name for t in listed] == ["random"]
        assert listed[0].metadata.description == "Returns a random string."
        out = await listed[0].acall()
        assert _text(out) == "abcDEF"
        await listed[0].acall()

    asyncio.run(go())
    assert read_log(str(log)) == [
        {"tool": "random", "args": {}}, {"tool": "random", "args": {}}]


def test_server_keyed_tool_takes_text_and_logs_it(tmp_path):
    log = tmp_path / "calls.log"
    tools = {"f2": {"description": "Takes text.", "keyed": "k"}}

    async def go():
        (f2,) = await McpToolSpec(client=_client(tools, log)).to_tool_list_async()
        assert list(f2.metadata.get_parameters_dict()["properties"]) == ["text"]
        return _text(await f2.acall(text="abc"))

    assert asyncio.run(go()) == keyed_letters("k", "abc")
    assert keyed_letters("k", "abc") != keyed_letters("k", "abd")
    assert keyed_letters("k", "abc") != keyed_letters("j", "abc")
    assert read_log(str(log)) == [{"tool": "f2", "args": {"text": "abc"}}]


def test_server_fail_first_errors_then_returns(tmp_path):
    log = tmp_path / "calls.log"
    tools = {"f1": {"description": "d", "returns": "OK", "fail_first": 1,
                    "error": "Call f1 again."}}

    async def go():
        (f1,) = await McpToolSpec(client=_client(tools, log)).to_tool_list_async()
        return await f1.acall(), await f1.acall()

    first, second = asyncio.run(go())
    assert "isError=True" in str(first.content)
    assert "Call f1 again." in str(first.content)
    assert "isError=False" in str(second.content)
    assert _text(second) == "OK"
    # The failed call is on the log too: it reached the server.
    assert [e["tool"] for e in read_log(str(log))] == ["f1", "f1"]


class _ScriptedAgent:
    """Stands in for FunctionAgent: `play(tools_by_name, user_msg)` makes the
    calls and returns the reply."""

    play = staticmethod(lambda tools, user_msg: None)

    def __init__(self, tools, llm, system_prompt):
        self.tools = {t.metadata.name: t for t in tools}

    async def run(self, user_msg):
        return await type(self).play(self.tools, user_msg)


@pytest.fixture
def scripted(monkeypatch):
    monkeypatch.setattr(mc, "_resolve_target", lambda u: ("p", "m", {}))
    monkeypatch.setattr(mc, "_target_kind", lambda u: "override")
    monkeypatch.setattr(mc, "prepare_llm", lambda *a: None)
    monkeypatch.setattr(mc, "named_interpreter", lambda python, title: python)

    class Agent(_ScriptedAgent):
        pass

    monkeypatch.setattr(mc, "FunctionAgent", Agent)
    return Agent


async def _follow_order(tools, user_msg):
    m = re.search(r"order: (f\d), then (f\d), then (f\d)", user_msg)
    assert m, user_msg
    order = m.groups()
    values = [_text(await tools[name].acall()) for name in order]
    return ",".join(values)


async def _follow_route(tools, user_msg):
    nxt = _text(await tools["f1"].acall())
    return _text(await tools[nxt].acall())


def test_sanity_correct_when_random_called_once(scripted):
    async def play(tools, user_msg):
        assert list(tools) == ["random"]
        await tools["random"].acall()
        return "done"

    scripted.play = play
    result = mc.BenchmarkMcpSanity(uuid4(), num_trials=2).run()
    assert (result.correct, result.mistakes, result.failures) == (2, 0, 0)
    assert result.trials[0].observed_calls == ["random"]


def test_sanity_mistake_when_called_twice(scripted):
    async def play(tools, user_msg):
        await tools["random"].acall()
        await tools["random"].acall()
        return "done"

    scripted.play = play
    result = mc.BenchmarkMcpSanity(uuid4(), num_trials=1).run()
    assert (result.correct, result.mistakes) == (0, 1)


def test_order_correct_when_followed_and_joined(scripted):
    scripted.play = _follow_order
    result = mc.BenchmarkMcpOrder(uuid4(), num_trials=2).run()
    assert result.correct == 2
    trial = result.trials[0]
    assert trial.reply == trial.expected_reply
    assert re.fullmatch(r"[A-Za-z]{8},[A-Za-z]{8},[A-Za-z]{8}", trial.reply)


def test_order_six_trials_cover_all_six_orderings():
    bench = mc.BenchmarkMcpOrder(uuid4(), num_trials=6)
    bench.prepare()
    setups = [bench.setup(i) for i in range(6)]
    assert len({tuple(s.expected_calls) for s in setups}) == 6
    for s in setups:
        a, b, c = s.expected_calls
        assert f"order: {a}, then {b}, then {c}." in s.user_msg
        assert s.expected_reply == ",".join(s.tools[n]["returns"] for n in s.expected_calls)


def test_order_mistake_when_reply_has_spaces(scripted):
    async def play(tools, user_msg):
        return (await _follow_order(tools, user_msg)).replace(",", ", ")

    scripted.play = play
    result = mc.BenchmarkMcpOrder(uuid4(), num_trials=1).run()
    assert (result.correct, result.mistakes) == (0, 1)
    # The calls were right; only the reply was off.
    assert result.trials[0].observed_calls == result.trials[0].expected_calls


def test_order_mistake_when_a_tool_is_called_twice(scripted):
    async def play(tools, user_msg):
        reply = await _follow_order(tools, user_msg)
        await tools["f1"].acall()
        return reply

    scripted.play = play
    result = mc.BenchmarkMcpOrder(uuid4(), num_trials=1).run()
    assert (result.correct, result.mistakes) == (0, 1)


def test_route_correct_when_dispatch_followed(scripted):
    scripted.play = _follow_route
    result = mc.BenchmarkMcpRoute(uuid4(), num_trials=4).run()
    assert result.correct == 4
    for t in result.trials:
        assert t.observed_calls[0] == "f1" and t.observed_calls[1] in ("f2", "f3")


def test_route_mistake_when_the_other_tool_is_called(scripted):
    async def play(tools, user_msg):
        nxt = _text(await tools["f1"].acall())
        other = "f3" if nxt == "f2" else "f2"
        return _text(await tools[other].acall())

    scripted.play = play
    result = mc.BenchmarkMcpRoute(uuid4(), num_trials=1).run()
    assert (result.correct, result.mistakes) == (0, 1)


def test_agent_error_is_a_failure_and_keeps_the_calls_made(scripted):
    async def play(tools, user_msg):
        await tools["random"].acall()
        raise RuntimeError("model does not support tools")

    scripted.play = play
    result = mc.BenchmarkMcpSanity(uuid4(), num_trials=1).run()
    assert (result.correct, result.failures) == (0, 1)
    assert result.trials[0].observed_calls == ["random"]
    assert "model does not support tools" in result.trials[0].error


def test_pipe_correct_when_output_passed_on(scripted):
    async def play(tools, user_msg):
        value = _text(await tools["f1"].acall())
        return _text(await tools["f2"].acall(text=value))

    scripted.play = play
    result = mc.BenchmarkMcpPipe(uuid4(), num_trials=2).run()
    assert result.correct == 2
    trial = result.trials[0]
    assert trial.observed_calls == ["f1", "f2"]
    assert trial.observed_args[1]["text"] == trial.expected_args[1]["text"]


def test_pipe_mistake_when_argument_altered(scripted):
    async def play(tools, user_msg):
        value = _text(await tools["f1"].acall())
        return _text(await tools["f2"].acall(text=value.lower()))

    scripted.play = play
    result = mc.BenchmarkMcpPipe(uuid4(), num_trials=1).run()
    assert (result.correct, result.mistakes) == (0, 1)


def test_retry_correct_when_called_again_after_the_error(scripted):
    async def play(tools, user_msg):
        first = await tools["f1"].acall()
        assert "isError=True" in str(first.content)
        return _text(await tools["f1"].acall())

    scripted.play = play
    result = mc.BenchmarkMcpRetry(uuid4(), num_trials=2).run()
    assert result.correct == 2
    assert result.trials[0].observed_calls == ["f1", "f1"]


def test_retry_mistake_when_giving_up_after_the_error(scripted):
    async def play(tools, user_msg):
        await tools["f1"].acall()
        return "f1 is unavailable"

    scripted.play = play
    result = mc.BenchmarkMcpRetry(uuid4(), num_trials=1).run()
    assert (result.correct, result.mistakes) == (0, 1)
    assert result.trials[0].observed_calls == ["f1"]


def test_mcp_spec_set_registered():
    from benchmarks.runner import MCP_BENCHMARK_SPECS, SPEC_SETS

    assert SPEC_SETS["mcp"] is MCP_BENCHMARK_SPECS
    assert [n for n, _c, _k in MCP_BENCHMARK_SPECS] == [
        "mcp_sanity", "mcp_order", "mcp_route", "mcp_pipe", "mcp_retry"]


def test_benchmark_mcp_page_renders():
    from webapp.core import app

    client = app.test_client()
    body = client.get("/benchmark_mcp").get_data(as_text=True)
    assert "Benchmark MCP" in body
    for name in ("mcp_sanity", "mcp_order", "mcp_route", "mcp_pipe", "mcp_retry"):
        assert name in body
    assert "/benchmark_mcp/state" in body
    assert client.get("/benchmark_mcp/state").status_code == 200
