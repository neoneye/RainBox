# Setup and run

Installing rainbox and starting it for the first time. Day-to-day operation is in
[operator-guide.md](operator-guide.md). Commands are run from `source/`.

## Setup

The core talks to Postgres via Flask-SQLAlchemy, so you need the venv installed and a Postgres database created.

Install Python deps:

```
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Re-activate with `source venv/bin/activate` in any new shell. Deactivate with `deactivate`.

Create the Postgres databases (one-time):

```
createdb rainbox_production   # the app's real data
createdb rainbox_claude       # tests run here (never touches production)
```

By default the app connects to `postgresql+psycopg://localhost/rainbox_production`. To point elsewhere, set `DATABASE_URL`:

```
export DATABASE_URL=postgresql+psycopg://user:pass@host/dbname
```

Tests are pinned to `rainbox_claude` by `rainbox/conftest.py` (override with `RAINBOX_TEST_DATABASE_URL`), so running `pytest` can never read or mutate production data — even if `DATABASE_URL` points at production in your shell.

Install the **pgvector** Postgres extension (used for vector similarity over the seed Q&A knowledge base and the memory claims):

```
brew install pgvector
psql rainbox -c 'CREATE EXTENSION vector;'
```

The Homebrew bottle currently ships builds only for the two newest Postgres majors (17 and 18 at the time of writing). If your `pg_config --version` is older (e.g. PostgreSQL 16), build pgvector from source against the right `pg_config`:

```
git clone --branch v0.8.0 https://github.com/pgvector/pgvector.git
cd pgvector
make        # uses pg_config from PATH; set PG_CONFIG=/opt/homebrew/opt/postgresql@16/bin/pg_config to override
make install
psql rainbox -c 'CREATE EXTENSION vector;'
```

Verify with `psql rainbox -c "SELECT extname, extversion FROM pg_extension WHERE extname='vector';"` — you should see one row.

The schema is created automatically on first startup via `db.create_all()`.

**Local model providers.** Ollama is the preferred default. Run it on `127.0.0.1:11434`; Jan on `127.0.0.1:1337` and LM Studio on `127.0.0.1:1234` remain supported alternatives. Also run Ollama with the embedding model used by Q&A and memory embeddings:

- one or more chat-capable models in a provider that the bound agents' model groups will reference on `/agentmodel`, and
- the Ollama embeddings model **`embeddinggemma:300m`** (768-dim) — seed Q&A and memory embeddings use Ollama's OpenAI-compatible `/v1/embeddings` endpoint to embed Q&A, active memory claims, and incoming queries.

## Run

One command:

```
python3 main.py
```

That is the launcher: it starts the core (`core.py`) as a child, and any side service enabled on `/config`. The core runs the webserver on `http://127.0.0.1:5000` **and** the supervisor (in a background daemon thread). `python3 core.py` runs the core alone, unmanaged. The supervisor is idle until work shows up — no agent processes are spawned at startup.

Every RainBox process shows up in Activity Monitor, `ps` and `top` under its role — `RainBox Launcher`, `RainBox Core`, `RainBox Agent direct_chat`, `RainBox Discord Main Bot`, `RainBox TTS Kokoro` — instead of a column of "Python". Activity Monitor names a process after the file it executed, so each one is exec'd from a hard link to the interpreter created under its venv's `procnames/` directory (`services/procname.py`; the launcher and a hand-started `core.py` re-exec themselves the same way). It is best effort: anything that cannot be linked runs under the plain interpreter, and `RAINBOX_PROCNAME=0` switches it off.

Startup also reconciles the `model_config` table with every registered provider (availability, file sizes where available, and the `is_function_calling_model` capability flag for newly-discovered models). To also refresh **existing** rows' capability arguments from provider-reported capabilities, run a one-shot sync that exits without starting the server:

```
python3 core.py --force-model-sync
```

In a browser:

- `http://127.0.0.1:5000/` — index: the agent roster, each linking to a page that can enqueue an inbox item by hand. The supervisor's next tick (within ~5 s when idle — it backs off its poll when there's no work — then ~1 s while an agent is active) spawns whichever agent has work.
- `http://127.0.0.1:5000/agent/<role>` — per-agent page with a JSON form to enqueue a single message into that agent's inbox.
- `http://127.0.0.1:5000/model` — split-view tree of synced model configs and their overrides; create/test/delete overrides here. Each config/override has a **Test connection** section with three probes: **Test chat** (a plain completion — system "answer with 'pong'", user "ping" — that passes if the reply contains "pong", and shows the full reply); **Test structured output** (a JSON-schema ping via `as_structured_llm`); and **Test function calling** (enabled only when `is_function_calling_model` is true) which runs a `FunctionAgent` that must forward a random number to a `send_number` tool, verifying function calling actually works. The probes run in place via a JSON endpoint (`/model/api/test`). A base config's detail page also shows provider-specific **Model info** when the provider exposes native metadata, with distinct messages for a deleted-but-reachable model vs an unreachable server.
- `http://127.0.0.1:5000/modelgroups` — define named, priority-ordered groups of models/overrides (`Edit priority list` opens `/modelgrouppriorities`). A group can carry a **function-calling constraint** (a checkbox on the new-group form): then only models/overrides that resolve to `is_function_calling_model=true` may be members (the priority editor disables the rest, and the server rejects them).
- `http://127.0.0.1:5000/agentmodel` — bind each code-defined agent to a model group (the prioritized fallback list it should run); editable without code changes. Agents that need tool calls (those with `requires_function_calling` in `agents/config.py`, e.g. `tool_demo` and `mcp`) are only offered function-calling groups, so they can't be misconfigured onto a structured-output-only group.
- `http://127.0.0.1:5000/benchmark_basic` — run the benchmark suite per model/override with live progress and a score column.
- `http://127.0.0.1:5000/benchmark_kanban` — the kanban 2×2 decision matrix (markdown vs JSON context × structured output vs function calling). Verdict 2026-06-11: markdown + structured output won on both reliability and speed (see notes/kanban-design.md).
- `http://127.0.0.1:5000/benchmark_editdocument` — per-model scoreboard for `EditDocumentAgentV1` through `EditDocumentAgentV6`. Picker switches between the six agents. Columns are the seeded tests in `benchmarks/editdocument.py` (currently `append_task`, `remove_task`, `check_task`); rows are every available model in the `/model` tree. Each cell runs the agent end-to-end with the target model pinned (no fallback) and scores by byte-for-byte equality between the applied patches and a reference expected document. Cell details reveal expected / applied / patches plus any agent status/comment/thinking fields the selected version reports.
- `http://127.0.0.1:5000/chat` — group chat between the human operator and the agents. Split view: rooms on the left (create one and pick which agents join), messages on the right, live via SSE. The active room is remembered in a `?room=<uuid>` URL parameter. Agent messages have feedback buttons; feedback is persisted and can feed the eval loop.
- `http://127.0.0.1:5000/admin/` — Flask-Admin: browse the `inbox`, `journal`, model tables, chat tables, memory tables (`memory_claim`, `memory_evidence`), feedback/eval tables (`feedback_event`, `eval_case`, `eval_run`, `eval_result`), and retrieval telemetry (`retrieval_event`) directly.

To see the `chat_structured` agent reply, assign it a model group at `/agentmodel`, keep its provider running, and post a message in a room it's a member of (`main.py` must be running so the supervisor can spawn it).

Press **Ctrl-C** in the terminal to stop. The SIGINT handler asks the webserver to shut down, signals the supervisor to wind down, and SIGKILLs any in-flight agents.
