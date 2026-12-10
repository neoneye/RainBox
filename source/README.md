# RainBox

`rainbox` is short to type constantly, but long enough to avoid the worst four-letter collision problem. It contains `ai`, hints at `brainbox` without saying “brain,” and still feels like a local machine: a box where experiments, agents, private chats, and background jobs can live.

Rainbox is my local LLM experiment box for running private models, agents, and automation workflows.

Each agent runs in its own child process, so they easily can be killed when they get stuck or timeouts.
Unlike other frameworks where the agents runs in the same process, being fragile and error prone.

At its base is an **OS-process supervisor for AI agents**, built from POSIX primitives without a workflow framework. On top of it sit the parts that get used daily: an assistant with its own ReAct loop and inspectable trace, a long-term memory store with hybrid retrieval, group chat over SSE, a kanban board, a cron scheduler, and local speech in and out.

## Running it

```
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
createdb rainbox_production
python3 main.py
```

Then open http://127.0.0.1:5000 . It also needs the pgvector extension and a local model provider (Ollama by default);
see [Setup and run](notes/setup.md).

## Documentation

The documentation is in [`notes/`](notes/README.md), one line per document.

- **Start here** — [Overview](notes/overview.md) · [Setup and run](notes/setup.md) ·
  [Operator guide](notes/operator-guide.md)
- **How it works** — [Supervisor design](notes/supervisor-design.md) ·
  [Supervisor walkthrough](notes/supervisor-walkthrough.md) · [Postgres layer](notes/postgres-layer.md) ·
  [Data model](notes/data-model.md) · [Memory overview](notes/memory-overview.md) ·
  [As a loop for running AI agents](notes/agent-loop-assessment.md)
- **Working on it** — [Code layout](notes/code-layout.md) · [Testing](notes/testing.md)

Each subsystem (assistant, chat, memory, cron, kanban, voice, bridges) has its own design document, listed in the
[notes index](notes/README.md).
