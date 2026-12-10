# Supervisor — walkthrough

What `core.py` and an agent process do, step by step, and what passes between them. The design and its reasons are in
[supervisor-design.md](supervisor-design.md).

## `core.py` (the core)

The process generates an ephemeral `root_uuid` and starts two pieces of work:

1. **Supervisor thread** — runs `supervisor_loop()`. Pushes a Flask app context for its lifetime so it can use `db.session`.
2. **Webserver** — `werkzeug.serving.make_server(...).serve_forever()` on the main thread.

A SIGINT/SIGTERM handler sets a `threading.Event` (`stop_event`) and calls `server.shutdown()` from a helper thread. When `serve_forever()` returns, the `finally` block joins the supervisor thread (which sees `stop_event` set, exits its loop, and SIGKILLs any remaining agents).

**Spawning an agent** (helper used when an agent's inbox becomes non-empty):

1. Create a `socket.socketpair()` — one end for the parent, one for the agent.
2. Mark the agent end inheritable (`os.set_inheritable(fd, True)`) so `posix_spawn` doesn't close it on exec.
3. `os.posix_spawn` runs `python -m agents` with `--socket-fd <agent_end_fd>`.
4. Close the agent end in the parent — only the agent should hold it now.
5. Send the config message `{"name": <role>, **params}\n` over the socket (UUIDs serialized as strings via `json.dumps(default=str)`). The agent reads it as the first JSONL line.

**Supervisor loop** (runs while `stop_event` is not set):

1. **Routing pass:** scan the journal for terminal rows not yet routed. For each, read the return address the dispatcher left in `result["_routing"]`; if there is one, enqueue a lineage payload into that agent's inbox. Mark the row routed regardless, so it isn't re-scanned.
2. **Wake-up pass:** call `db.agent_uuids_with_work()` (returns the set of agent UUIDs whose inbox is non-empty). For each role in `agents/config` whose UUID is in that set and whose agent is not currently running, `spawn()` it and register its socket on the `selectors`.
3. **Socket drain:** `sel.select(timeout=1.0)` blocks in the kernel for up to one tick. For each readable socket, `recv` once, append to its buffer, split on `\n`, log each JSON message, and update the agent's `last_heartbeat`. An empty `recv` (EOF) marks the agent as dead.
4. **Watchdog:** if `now - last_heartbeat > HEARTBEAT_TIMEOUT` (60 s) for any alive agent, log a warning, `SIGKILL` it, and mark it dead. A background heartbeat runs during `handle()`, including model calls; the timeout therefore catches a dead process or broken status channel rather than ordinary slow inference.
5. **Reap:** for each dead agent, `waitpid`, fail its active journal, and recover any interrupted assistant run before unregistering and closing its socket. Recovery persists the active model-call diagnostics and posts a terminal chat notice. Do **not** respawn — the next tick's wake-up pass will re-spawn if work appears.

**Startup / shutdown:** startup recovers assistant runs left `running`/`stopping` by a previous supervisor. On shutdown the loop `SIGKILL`s remaining agents, recovers their active work, reaps them, closes sockets, and returns.

## `agents/__main__.py`

`main()` bootstraps the process:

1. Parse `--socket-fd`, wrap it as a `socket.socket(fileno=...)`.
2. Read from the socket until the first `\n`, then parse that line as the config (uuid as string, name, role params).
3. Push a Flask app context for the lifetime of the process (gives `db.session` access to Postgres).
4. Pick the agent class for the role — `resolve_agent_class` looks the role up in `AGENT_CLASS_PATHS` and imports only that one module, so a spawned agent does not load every other agent's dependencies; a role absent from the table falls back to `ModelGroupAgent` — and call `agent_instance.run()`.
5. Close the socket and exit.

`Agent.run()` owns the lifecycle so subclasses don't have to:

- `setup()` once (e.g. `ModelGroupAgent` resolves the bound model group here).
- Loop: `db.take_item(agent_uuid)` atomically pops the oldest inbox row and inserts a journal row as `processing` (returns `(journal_id, payload)` or `None`). On `None`, send `{"status": "idle"}` and exit. Otherwise send `{"status": "processing", ...}`, call `handle(journal_id, payload)`, journal the returned dict as `completed` (or `failed` on exception), and send the matching status.

Subclasses only override `handle()` (and optionally `setup()`):

- `Agent.handle` / `ModelGroupAgent.handle` — placeholders (`time.sleep(1)`); `ModelGroupAgent` records which models it *would* try.
- `StructuredLLMAgent.handle` — builds two messages (a fixed system prompt + a per-item `user_prompt(payload)`), tries each model in the group in priority order via `as_structured_llm(...)`, and returns the parsed Pydantic model. `StructuredChatAgent` and the `edit_document*` agents build on this.

The agent never holds an item outside the database — `take_item` moves it from inbox to journal in a single transaction. If a worker exits mid-task, the supervisor marks the journal failed. Assistant runs additionally checkpoint an in-flight model request before dispatch, allowing recovery to retain its exact prompts, model, configured timeout, and failure reason.

## Heartbeat / kill / respawn behavior

- **Healthy agent**: emits state transitions plus a background heartbeat every 20 seconds during `handle()`. When the inbox is empty it sends `{"status": "idle"}` and exits; the parent sees EOF and reaps it. **No automatic respawn** — the supervisor's next wake-up pass spawns it again only if its inbox becomes non-empty.
- **Dead or disconnected agent** (no message for > 60 s): the watchdog sends `SIGKILL`, `waitpid` reaps it, and the supervisor fails its active journal. An interrupted assistant run becomes `killed`, gets a deterministic failure summary, turns its active model-call checkpoint into a failed timeline step, and posts an operational chat notice that clears its stale progress bubble. Startup performs the same recovery for runs abandoned by a previous supervisor process.
- **Shutdown** (Ctrl-C): the SIGINT/SIGTERM handler sets `stop_event` and shuts the webserver. The supervisor loop exits, `SIGKILL`s any remaining agents, and the main thread returns.

## Wire format

Each socket message is a single JSON object terminated by `\n` (JSONL). The parent buffers partial reads and splits on `\n` so multiple messages per `recv` work correctly.

The first message on every agent socket is the config, sent parent → agent (UUIDs serialized as strings):

```
{"uuid": "<uuid>", "name": "<role>", "description": "...", "next": "<next-uuid>" }
```

After that, the agent sends status messages parent ← agent at each transition:

```
{"status": "processing", "journal_id": 7, "payload": {"task": "..."}}
{"status": "completed",  "journal_id": 7}
{"status": "idle"}
```

## Journal routing

The supervisor's loop includes a routing pass that turns one agent's terminal journal row into another agent's inbox row. The successor is whatever **return address** the dispatcher wrote into the turn payload as `return_to_agent_uuid`; `Agent.run` copies it to `result["_routing"]`, and the supervisor enqueues to it.

It routes **failed** turns as well as completed ones, so a dispatcher that handed out the work can recover from a failure instead of waiting on a row that never comes back. Model output never chooses the target — only the payload the dispatcher wrote does.

Each enqueued payload carries lineage:

```json
{
  "from": "<the source role>",
  "from_journal_id": 42,
  "state": "completed",
  "input": <the source row's input payload>,
  "result": <the source row's result>
}
```

So a successor receives a nested payload holding both the source's input and its result — every hop's input/output is recoverable from the latest payload alone.

A `routed_at timestamptz` column on `journal` marks rows the supervisor has already processed; the routing query is `WHERE state='completed' AND routed_at IS NULL`. Each route step (`enqueue(next_uuid, ...)` + `mark_routed(...)`) is two commits, so on a crash between them a duplicate inbox item is possible — easy follow-up if needed.
