"""The seed knowledge base: its JSONL sources, its in-memory registry, its
pgvector table, and the matching over both.

Callers are the assistant's `memory_query` action, `agents/recall_filter.py`,
/memory/developer and the /config repopulate buttons.

Many names here keep a leading underscore for historical reasons and are
imported explicitly by those callers anyway — the underscore marks "internal
to the seed KB", not "do not import".
"""

import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import psycopg
import sqlalchemy as sa
from llama_index.core import Document, VectorStoreIndex
from llama_index.core.schema import BaseNode, QueryBundle, TextNode
from llama_index.core.storage.storage_context import StorageContext
from llama_index.core.vector_stores import (
    FilterCondition,
    FilterOperator,
    MetadataFilter,
    MetadataFilters,
)
from llama_index.embeddings.openai import OpenAIEmbedding
from llama_index.vector_stores.postgres import PGVectorStore
from psycopg import sql

import db
from agents.query_handlers import HANDLERS, QueryContext

logger = logging.getLogger(__name__)

QA_JSONL_PATH: Path = Path(__file__).resolve().parent.parent / "data" / "question_answer.jsonl"
QA_TABLE_NAME: str = "seed_memory"   # PGVectorStore creates table "data_seed_memory"
QA_FULL_TABLE: str = f"data_{QA_TABLE_NAME}"
# Embeddings run on Ollama (the same server already used for chat at :11434),
# so Q&A retrieval depends on one local server. `embeddinggemma:300m` is 768-dim,
# matching the pgvector column; changing the embedder requires rebuilding the
# stored vectors (QUERY_AGENT_REBUILD_KB=1, or the "Repopulate Q&A memory" button)
# because rows are keyed by model_name and won't match across embedders. Override
# the host with OLLAMA_BASE_URL (matching providers/ollama.py) if Ollama isn't on
# localhost.
EMBED_MODEL_NAME: str = "embeddinggemma:300m"
EMBED_DIM: int = 768
# Bump when the node-metadata shape written by _build_documents changes
# (new/renamed keys). Folded into KB_EPOCH, so every stored row goes stale and
# re-embeds on the next sync — no manual full rebuild after an upgrade.
KB_SCHEMA_VERSION: int = 1
# Stored verbatim in every node's metadata next to row_sha256. A mismatch
# (embed-model swap or schema bump) marks the row dirty for sync_kb().
KB_EPOCH: str = f"{EMBED_MODEL_NAME}|{KB_SCHEMA_VERSION}"
OLLAMA_BASE: str = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/") + "/v1"
OLLAMA_KEY: str = "ollama"  # Ollama ignores the key but the OpenAI client requires one

# Retrieval / acceptance thresholds. Picked from observed scores against this
# JSONL (genuine matches >= ~0.66, unrelated <= ~0.47); the
# margin is checked between distinct qa_ids, not raw nodes, because multiple
# question alternates share the same qa_id and would otherwise look ambiguous.
#
# TOP_K_NODES counts QUESTION nodes, not entries: entries carry many question
# alternates, so a small node budget collapses into very few unique entries
# after by-qa_id aggregation (one strong entry's alternates can eat most
# slots, crowding everything else out of the candidate list). Retrieve wide
# and let callers cap the aggregated per-entry ranking instead.
TOP_K_NODES: int = 50
MIN_SCORE: float = 0.60

REBUILD_ENV: str = "QUERY_AGENT_REBUILD_KB"

_lock = threading.Lock()
_vs: PGVectorStore | None = None
_embed: OpenAIEmbedding | None = None
_populated: bool = False
# (mtime_ns, size) per source file at the last successful sync — the cheap
# has-anything-moved guard in _ensure_populated.
_sync_snapshot: dict[str, tuple[int, int]] | None = None
# In-memory registry built from the JSONL: qa_id -> entry, and normalized
# question -> every qa_id claiming it (the exact-alias table).
_entries_by_id: dict[str, dict[str, Any]] = {}
_alias_table: dict[str, list[str]] = {}


@dataclass
class Match:
    qa_id: str
    method: str                       # "exact" or "semantic"
    score: float
    matched_question: str | None = None


# Similarity scores are 0.0–1.0 floats. For compact display and LLM prompts we
# rescale to an integer 0–1000 (a relevance "permille") so every value drops the
# wasteful leading "0." — e.g. 0.554 -> 554. Telemetry keeps the raw float.
SCORE_SCALE: int = 1000


def score_permille(score: float | None) -> int | None:
    """Rescale a 0.0–1.0 similarity score to an integer 0–1000 (None stays None)."""
    return None if score is None else round(score * SCORE_SCALE)


# --- Embedding / vector-store helpers ----------------------------------------


# Fail-fast tuning for the embedding client. The OpenAI client defaults
# (max_retries=10, timeout=60) mean a single query against a *down* Ollama
# hangs the agent for ~30s+ of exponential backoff before giving up, with no UI
# feedback. A short timeout + no retries surfaces the outage in ~1 connect
# attempt so handle() can post a graceful message. Embeddings here are a single
# short string, so a long timeout buys nothing even when the server is up.
EMBED_TIMEOUT: float = 10.0
EMBED_MAX_RETRIES: int = 0


def _embed_model() -> OpenAIEmbedding:
    global _embed
    if _embed is None:
        _embed = OpenAIEmbedding(
            model_name=EMBED_MODEL_NAME,
            api_base=OLLAMA_BASE,
            api_key=OLLAMA_KEY,
            timeout=EMBED_TIMEOUT,
            max_retries=EMBED_MAX_RETRIES,
        )
    return _embed


# One query, one embedding. A memory_query searches TWO vector stores — the
# memory claims (rainbox's own table, via `memory.retrieval`) and the seed KB
# (LlamaIndex's PGVectorStore) — and each used to embed the query itself, so
# every recall sent the same string to embeddinggemma twice, on the local
# runtime the assistant's own model is waiting for. Both paths come through
# here instead.
#
# Bounded and process-lifetime: an embedding is a pure function of (model,
# text) and the model is a process singleton (`_embed_model`), so a hit can
# never be stale — swapping the embedder already requires a restart. The
# repeat inside one action is what this exists for; the repeat across actions
# (the operator asking the same thing twice) is a bonus.
QUERY_EMBED_CACHE_SIZE: int = 64


@lru_cache(maxsize=QUERY_EMBED_CACHE_SIZE)
def _embed_query_cached(model_name: str, text: str) -> tuple[float, ...]:
    """The cache itself. `model_name` is part of the key, not the request: the
    embedder is resolved from the module singleton, and naming it here means a
    future embedder swap cannot serve vectors from the old one. Tuple so a
    caller cannot mutate what the next caller gets."""
    return tuple(_embed_model().get_query_embedding(text))


def embed_query(text: str) -> list[float]:
    """The query vector for `text` — the ONE place a search query is embedded.

    Embedded as a query, though the claim store's own vectors were written as
    text (`memory.embeddings._default_embed`): for this embedder the two are
    the same request — the OpenAI client's query and text engines are both
    `EMBED_MODEL_NAME` — so one vector is correct against both stores.

    Raises what the embedder raised; both callers already catch it and degrade
    to lexical-only retrieval."""
    return list(_embed_query_cached(EMBED_MODEL_NAME, text))


def _vector_store() -> PGVectorStore:
    global _vs
    if _vs is None:
        with _lock:
            if _vs is None:
                url = sa.engine.url.make_url(
                    os.environ.get("DATABASE_URL", db.DEFAULT_DATABASE_URL)
                )
                _vs = PGVectorStore.from_params(
                    database=url.database,
                    host=url.host or "127.0.0.1",
                    port=str(url.port or 5432),
                    user=url.username or "",
                    password=url.password or "",
                    table_name=QA_TABLE_NAME,
                    embed_dim=EMBED_DIM,
                )
    return _vs


# --- JSONL load + in-memory registry -----------------------------------------


def _normalize_query(s: str) -> str:
    """Lower-case, strip trailing ?!. and collapse whitespace. Used for exact
    alias matching so trivial variations don't need a separate embedding pass."""
    return " ".join(s.lower().strip().rstrip("?!.").split())


def _overlay_path() -> Path | None:
    """The operator overlay file, resolved from the customize.dir setting
    (DB → RAINBOX_CUSTOMIZE_DIR → unset): <dir>/question_answer.jsonl, or
    None when the setting is empty. PII and instance-specific persona
    entries live THERE, not in the base file — the base stays publishable.
    A nonexistent path degrades to 'no overlay' at load time (the caller
    checks existence), never a crash. Requires an app context.

    Raises RuntimeError if called outside an app context."""
    value = db.get_setting("customize.dir")
    if not value:
        return None
    return Path(str(value)) / "question_answer.jsonl"


# --- Derived rosters ---------------------------------------------------------

# A relation declaration turns a path prefix into one entry answering "who are
# all my X". See notes/proposals/2026-08-21-set-valued-questions-and-derived-rosters.md.
RELATIONS_FILENAME: str = "relations.json"

# Pinned forever: rows outlive the code that wrote them, so changing either of
# these orphans every embedded roster instead of updating it. _ROSTER_NS is
# uuid5(NAMESPACE_URL, "https://rainbox.local/qa/roster"); the values are
# arbitrary, their permanence is not.
_ROSTER_NS: UUID = UUID("94cacd83-3427-5460-80c5-239a56244707")
ROSTER_ANSWER_MAX_CHARS: int = 1100   # below MEMORY_QUERY_PER_FACT_CHARS (1200)
ROSTER_RENDER_VERSION: int = 2

# What an incomplete roster says about its own limits. A one-word hedge
# ("recorded friends") relies on the model inferring the connotation, and a
# hedge is the first thing a model drops when it summarises — so this states
# the inference not to make, rather than implying it. Only a declaration that
# does NOT assert completeness carries it.
ROSTER_INCOMPLETE_NOTE: str = (
    "(Recorded entries only, not necessarily everyone — "
    "absence from this list is not evidence.)"
)

# Local alias so the renderer reads as line assembly rather than escape soup.
NL: str = chr(10)

# Keys the loader owns. An authored entry must not supply them: `_derived`
# drives the full-text answer exclusion, so an entry claiming it could suppress
# indexing of its own answer, and `_source`/`_row_sha256` decide provenance
# tiering and dirty detection.
_RESERVED_ENTRY_KEYS: tuple[str, ...] = ("_source", "_row_sha256", "_derived")


def _canonical(obj: Any) -> bytes:
    """The one serialization used for roster digests. `ensure_ascii=False` plus
    an explicit UTF-8 encode matters: titles and labels are operator prose in
    the operator's own language, and escaping them would make the digest depend
    on the escaping rule rather than on the text."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _roster_id(prefix: str) -> str:
    """Deterministic because its input is: the prefix is a string the operator
    wrote, with no model involved."""
    return str(uuid5(_ROSTER_NS, prefix))


def _blank(value: Any) -> bool:
    """True unless `value` is a string with non-whitespace content. Used for
    every field a roster prints, so `""`, `"   "` and non-strings are rejected
    rather than coerced."""
    return not isinstance(value, str) or not value.strip()


def _has_newline(value: str) -> bool:
    """Either newline forges a line boundary in a format whose whole safety
    argument is that it never slices a line."""
    return "\n" in value or "\r" in value


def _reject_reserved_keys(entry: dict[str, Any], path: Any, lineno: int) -> None:
    """Refuse an authored entry that claims a loader-owned key."""
    for key in _RESERVED_ENTRY_KEYS:
        if key in entry:
            raise ValueError(
                f"{path}:{lineno}: {key!r} is reserved for the loader and "
                f"must not appear in the source file"
            )


_UNRESOLVED: Any = object()


def _relations_path(overlay: Any = _UNRESOLVED) -> Path | None:
    """`<customize.dir>/relations.json`, or None when customize.dir is unset.

    Derived from the overlay path rather than re-reading the setting: both
    files live in the operator's customize dir, so there is one resolution to
    get right, and anything that stubs the overlay away (tests, an operator
    with no customize dir) gets no relations for free.

    Callers that have already resolved the overlay pass it in, so one load
    cannot mix an overlay from one `customize.dir` value with relations from
    another if the setting changes underneath. The sentinel default matters:
    a resolved `None` means "no customize dir", and re-resolving it would put
    the second read back."""
    if overlay is _UNRESOLVED:
        overlay = _overlay_path()
    if overlay is None:
        return None
    return overlay.parent / RELATIONS_FILENAME


def _decl_label(decl: Any, i: int) -> str:
    """How an error names one declaration.

    JSON has no line numbers, so the ordinal alone would make the operator
    count declarations by hand — worse than the `file:line` the JSONL loader
    gives. Naming the `prefix` (or the `title`, when the prefix is the broken
    field) gives them a string to search for, which is the same affordance."""
    if isinstance(decl, dict):
        for key in ("prefix", "title"):
            value = decl.get(key)
            if isinstance(value, str) and value.strip():
                return f"relation {i} ({key} {value!r})"
    return f"relation {i}"


def _parse_relations(doc: Any, source: Any = RELATIONS_FILENAME) -> list[dict[str, Any]]:
    """Validate a parsed relations.json into a list of declarations.

    Every failure raises: this is operator-authored input that drives
    persistent vector writes, and both write paths parse before they mutate
    anything, so a rejected file is a no-op rather than a half-applied one.
    `source` is what errors name — the resolved path when there is one, so the
    operator knows which file to open."""
    if not isinstance(doc, dict) or "relations" not in doc:
        raise ValueError(f"{source}: missing top-level 'relations'")
    relations = doc["relations"]
    if not isinstance(relations, list):
        raise ValueError(f"{source}: 'relations' must be a list")

    out: list[dict[str, Any]] = []
    seen_prefix: dict[str, int] = {}
    seen_id: dict[str, str] = {}
    for i, decl in enumerate(relations):
        where = f"{source}: {_decl_label(decl, i)}"
        if not isinstance(decl, dict):
            raise ValueError(f"{where}: must be an object")

        prefix = decl.get("prefix")
        if _blank(prefix):
            raise ValueError(f"{where}: 'prefix' must be a non-empty string")
        assert isinstance(prefix, str)
        if _has_newline(prefix):
            raise ValueError(f"{where}: 'prefix' must not contain a newline")
        if any(not seg.strip() for seg in prefix.split(".")):
            raise ValueError(f"{where}: 'prefix' has an empty segment")

        title = decl.get("title")
        if _blank(title):
            raise ValueError(f"{where}: 'title' must be a non-empty string")
        assert isinstance(title, str)
        if _has_newline(title):
            raise ValueError(f"{where}: 'title' must not contain a newline")

        questions = decl.get("questions")
        if not isinstance(questions, list) or not questions:
            raise ValueError(f"{where}: 'questions' must be a non-empty list")
        norms: dict[str, int] = {}
        for j, q in enumerate(questions):
            if _blank(q) or _normalize_query(q) == "":
                raise ValueError(
                    f"{where}: question {j} must be a non-empty string that "
                    f"normalizes to something searchable")
            norm = _normalize_query(q)
            if norm in norms:
                raise ValueError(
                    f"{where}: questions {norms[norm]} and {j} collapse to the "
                    f"same alias {norm!r}")
            norms[norm] = j

        complete = decl.get("complete", False)
        if not isinstance(complete, bool):
            raise ValueError(f"{where}: 'complete' must be a boolean")

        if "shield" not in decl:
            raise ValueError(
                f"{where}: 'shield' is required — null for unshielded, or a "
                f"shield name. A roster with no members has no member shield "
                f"to inherit, so it cannot be inferred")
        shield = decl["shield"]
        if shield is not None and _blank(shield):
            raise ValueError(f"{where}: 'shield' must be null or a non-empty string")

        first = seen_prefix.get(prefix)
        if first is not None:
            raise ValueError(
                f"{where}: duplicate prefix {prefix!r} (first seen at relation "
                f"{first}) — one declaration is one roster")
        seen_prefix[prefix] = i
        rid = _roster_id(prefix)
        clash = seen_id.get(rid)
        if clash is not None:
            raise ValueError(
                f"{where}: prefix {prefix!r} collides with {clash!r} under uuid5")
        seen_id[rid] = prefix

        out.append({"prefix": prefix, "title": title, "complete": complete,
                    "shield": shield, "questions": list(questions)})
    return out


def _load_relations(overlay: Any = _UNRESOLVED) -> list[dict[str, Any]]:
    """Declarations from the customize dir; an absent file means none."""
    path = _relations_path(overlay)
    if path is None or not path.exists():
        return []
    try:
        doc = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON — {exc.msg} (line {exc.lineno})") from exc
    return _parse_relations(doc, source=path)


def _roster_members(entries: list[dict[str, Any]], prefix: str) -> list[dict[str, Any]]:
    """Entries at exactly `prefix + "." + <one non-empty segment>`, in source
    order. A member's own subtree belongs to that member, not to the roster,
    and an empty final segment is not a member — validating the declaration's
    prefix says nothing about the entry paths that match it."""
    head = prefix + "."
    out = []
    for e in entries:
        path = e.get("path")
        if not isinstance(path, str) or not path.startswith(head):
            continue
        segment = path[len(head):]
        if segment and "." not in segment:
            out.append(e)
    return out


def _member_label(entry: dict[str, Any]) -> str:
    """The printed name: an authored `label`, else the final path segment.
    A slug is never prettified — casing and diacritics are unrecoverable from
    it, and guessing them prints people's names wrong."""
    if "label" in entry:
        label = entry["label"]
        if _blank(label):
            raise ValueError(
                f"entry {entry.get('id')!r}: 'label' must be a non-empty string")
        assert isinstance(label, str)
    else:
        label = str(entry.get("path", "")).rsplit(".", 1)[-1]
        if not label.strip():
            raise ValueError(f"entry {entry.get('id')!r}: empty final path segment")
    if _has_newline(label):
        raise ValueError(f"entry {entry.get('id')!r}: 'label' must not contain a newline")
    return label


def _render_roster(decl: dict[str, Any], members: list[dict[str, Any]]) -> str:
    """The roster's answer, bounded at ROSTER_ANSWER_MAX_CHARS and never
    sliced. Whole member lines are emitted while they fit alongside the
    omission marker; the header always reports TOTAL membership and the marker
    reports the omitted count, so the two sum."""
    qualifier = "" if decl["complete"] else "recorded "
    total = len(members)
    head = [f"{qualifier}{decl['title']} ({total}):"]
    if not decl["complete"]:
        head.append(ROSTER_INCOMPLETE_NOTE)
    header = NL.join(head)

    lines = []
    for m in members:
        qa_id = m.get("id")
        if _blank(qa_id):
            raise ValueError(f"roster member at {m.get('path')!r}: 'id' must be "
                             f"a non-empty string")
        assert isinstance(qa_id, str)
        if _has_newline(qa_id):
            raise ValueError(f"roster member {qa_id!r}: 'id' must not contain a newline")
        lines.append(f"- {_member_label(m)}  [{qa_id}]")

    whole = NL.join([header, *lines])
    if len(whole) <= ROSTER_ANSWER_MAX_CHARS:
        return whole

    # Largest prefix of member lines that fits alongside the marker. Zero shown
    # is legal; a header that cannot even carry the marker is a config error.
    def marker(omitted: int) -> str:
        return f"- … {omitted} additional recorded members omitted"

    if len("\n".join([header, marker(total)])) > ROSTER_ANSWER_MAX_CHARS:
        raise ValueError(
            f"relation {decl['prefix']!r}: 'title' is too long to render a "
            f"roster within {ROSTER_ANSWER_MAX_CHARS} characters")
    shown = 0
    for n in range(len(lines), -1, -1):
        candidate = "\n".join([header, *lines[:n], marker(total - n)])
        if len(candidate) <= ROSTER_ANSWER_MAX_CHARS:
            shown = n
            break
    return "\n".join([header, *lines[:shown], marker(total - shown)])


def _roster_digest(decl: dict[str, Any], members: list[dict[str, Any]]) -> str:
    """Dirty detector over the roster's COMPLETE synthesised representation.

    Hashing members alone is insufficient: an alias, title, shield or
    completeness edit, a reordering, or a render-format change would all leave
    stale vectors embedded and — because sync_kb only clears the registry when
    a row actually changed — stale aliases in memory too."""
    return hashlib.sha256(_canonical({
        "prefix": decl["prefix"],
        "title": decl["title"],
        "questions": decl["questions"],
        "complete": decl["complete"],
        "shield": decl["shield"],
        "render": [ROSTER_RENDER_VERSION, ROSTER_ANSWER_MAX_CHARS],
        "members": [[m.get("id"), m.get("_row_sha256")] for m in members],
    })).hexdigest()


def _synthesize_rosters(entries: list[dict[str, Any]],
                        relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One `static` entry per declaration, computed over `entries` frozen.

    Every membership is read from the same authored list, and the rosters are
    appended only afterwards, so a roster can never become a member of another
    roster — a roster at `<p>.<q>` is otherwise a legal member of a declaration
    for `<p>`, and whether it was would depend on declaration order.

    A declaration whose members are not shield-uniform with it yields no
    roster: shielding a member is data evolution, not malformed config, and
    must not take the knowledge base down until a declaration is edited. Every
    other failure raises."""
    # Only genuine strings participate: coercing a missing path to "None" or an
    # integer id to its digits would invent collisions with legitimate values.
    by_path = {e["path"]: e.get("id") for e in entries
               if isinstance(e.get("path"), str)}
    by_id = {e["id"]: e.get("path") for e in entries
             if isinstance(e.get("id"), str)}
    out: list[dict[str, Any]] = []
    for decl in relations:
        prefix = decl["prefix"]
        occupant = by_path.get(prefix)
        if occupant is not None:
            raise ValueError(
                f"relation {prefix!r}: path already occupied by authored entry "
                f"{occupant!r} — remove the declaration or move the entry")
        roster_id = _roster_id(prefix)
        # The registry is keyed by id, so an authored entry holding the
        # generated id would be silently replaced by the roster — its answer
        # gone, with nothing reported.
        clash = by_id.get(roster_id)
        if clash is not None:
            raise ValueError(
                f"relation {prefix!r}: its generated id {roster_id} is already "
                f"used by the authored entry at {clash!r} — change that entry's "
                f"id or remove the declaration")
        members = _roster_members(entries, prefix)

        seen: dict[str, str] = {}
        for m in members:
            path = str(m.get("path"))
            first = seen.get(path)
            if first is not None:
                raise ValueError(
                    f"relation {prefix!r}: entries {first!r} and {m.get('id')!r} "
                    f"share the path {path!r} — under a declared prefix the path "
                    f"is the member's identity")
            seen[path] = str(m.get("id"))

        declared = decl["shield"]
        if any((m.get("shield") or None) != declared for m in members):
            # Silent by design: agents run in freshly spawned processes, so a
            # warning here would re-fire on every turn. A persistent
            # diagnostic is the right home and does not exist yet.
            continue

        roster = {
            "id": roster_id,
            "path": prefix,
            "kind": "static",
            "questions": list(decl["questions"]),
            "answer": _render_roster(decl, members),
            "_source": "user-overlay",
            "_derived": "roster",
            "_row_sha256": _roster_digest(decl, members),
        }
        if declared is not None:
            roster["shield"] = declared
        out.append(roster)
    return out


def _load_jsonl() -> list[dict[str, Any]]:
    """Base entries merged with the operator overlay (see _overlay_path),
    keyed by id — an overlay entry with the same id replaces the base entry
    wholesale (base order is kept; overlay-only entries append). Each entry is
    tagged with `_source` ("upstream" for the base data/ file, "user-overlay"
    for the customize overlay) so retrieval can tier by provenance. Id-less
    entries are dropped here."""
    overlay = _overlay_path()
    sources: list[tuple[Path, str]] = [(QA_JSONL_PATH, "upstream")]
    if overlay is not None and overlay.exists():
        sources.append((overlay, "user-overlay"))
    merged: dict[str, dict[str, Any]] = {}
    for path, source in sources:
        # Track ids and paths seen *within this file* (value → first 1-based
        # line). Duplicates within one file are an operator mistake: a repeated
        # id silently overwrites the earlier entry in `merged` (dropping its
        # answer), and a repeated path means two entries claim the same logical
        # slot. Refuse either. (Cross-file reuse is intentional: an overlay entry
        # with a base entry's id/path overrides it — see this function's
        # docstring — so the trackers reset per file, not across `sources`.)
        seen_ids: dict[str, int] = {}
        seen_paths: dict[str, int] = {}
        for lineno, raw in enumerate(path.read_text().splitlines(), 1):
            line = raw.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                # Name the file + 1-based line + column so the operator can fix
                # the offending entry. The /config repopulate result shows this
                # str(); the endpoint also logs it.
                raise ValueError(
                    f"{path}:{lineno}: invalid JSON — {exc.msg} "
                    f"(column {exc.colno})"
                ) from exc
            # A shield is a name matched against the qa.unlocked_shields string
            # list; a non-string value can never be unlocked and is a data error.
            # Reject it here so repopulate fails hard with a file:line, rather
            # than silently embedding an entry the operator can never reveal.
            shield = entry.get("shield")
            if shield is not None and not isinstance(shield, str):
                raise ValueError(
                    f"{path}:{lineno}: 'shield' must be a string "
                    f"(a name matched against qa.unlocked_shields), got "
                    f"{type(shield).__name__}"
                )
            _reject_reserved_keys(entry, path, lineno)
            entry_id = entry.get("id")
            if entry_id:
                first = seen_ids.get(entry_id)
                if first is not None:
                    raise ValueError(
                        f"{path}:{lineno}: duplicate id {entry_id!r} "
                        f"(first seen at line {first}) — ids must be unique "
                        f"within a file"
                    )
                seen_ids[entry_id] = lineno
                entry_path = entry.get("path")
                if entry_path:
                    first_path = seen_paths.get(entry_path)
                    if first_path is not None:
                        raise ValueError(
                            f"{path}:{lineno}: duplicate path {entry_path!r} "
                            f"(first seen at line {first_path}) — paths must be "
                            f"unique within a file"
                        )
                    seen_paths[entry_path] = lineno
                entry["_source"] = source
                # Dirty detector for sync_kb(): the whole raw line (stripped),
                # so ANY edit — answer, questions, shield, path, kind — changes
                # the hash, with zero schema knowledge here. Overlay overrides
                # replace the base entry wholesale, so the winning file's line
                # is the one hashed.
                entry["_row_sha256"] = hashlib.sha256(line.encode("utf-8")).hexdigest()
                merged[entry_id] = entry
    # Rosters are synthesised from the authored entries FROZEN here, and
    # appended afterwards, so no roster can become a member of another.
    authored = list(merged.values())
    return authored + _synthesize_rosters(authored, _load_relations(overlay))


def _build_alias_table(entries: list[dict[str, Any]]) -> dict[str, list[str]]:
    """normalized-question → the qa_ids claiming it, in first-seen order and
    distinct.

    A question text may legitimately appear on two entries; mapping the alias
    to a single id (the last one built) silently discarded every other
    claimant, and `_exact_match` then answered one of them at score 1.0 as
    though it were unambiguous. Keeping the list makes the ambiguity
    representable so `_exact_match` can decline instead.

    Deduplication is by qa_id and is load-bearing, not tidiness: one entry may
    carry several questions that collapse under `_normalize_query` (casing, a
    trailing "?"), and the shipped base registry does. Without it such an alias
    would map to [id, id], read as two claimants, and stop resolving."""
    table: dict[str, list[str]] = {}
    for e in entries:
        qa_id = e.get("id")
        if not qa_id:
            continue
        for q in e.get("questions") or []:
            ids = table.setdefault(_normalize_query(q), [])
            if qa_id not in ids:
                ids.append(qa_id)
    return table


def _load_kb() -> None:
    """Build the in-memory registry (qa_id → entry; normalized-question →
    qa_ids) from the JSONL. Cheap, runs once per process."""
    global _entries_by_id, _alias_table
    if _entries_by_id and _alias_table:
        return
    with _lock:
        if _entries_by_id and _alias_table:
            return
        entries = _load_jsonl()
        _entries_by_id = {e["id"]: e for e in entries if e.get("id")}
        _alias_table = _build_alias_table(entries)


def get_entry(qa_id: str) -> dict[str, Any] | None:
    """Look up a JSONL entry by qa_id from the in-memory registry. Callers must
    have triggered `_load_kb()` (or the agent's handle, which does)."""
    return _entries_by_id.get(qa_id)


# --- People ------------------------------------------------------------------

# A person is a subtree `<PERSON_ROOT>.<name>` that holds an identity card at
# `<PERSON_ROOT>.<name>.<IDENTITY_LEAF>`; the subtree's path is the person's
# id. The card is what makes the subtree one person's: a subtree without one
# (a household, a group, a person nobody has written a card for) belongs to
# nobody, so it is never scoped out and can't be chosen.
PERSON_ROOT: str = "human"
IDENTITY_LEAF: str = "identity"


def _identity_cards() -> dict[str, dict[str, Any]]:
    """person id → that person's identity card. Loads the registry first."""
    _load_kb()
    cards: dict[str, dict[str, Any]] = {}
    for e in _entries_by_id.values():
        parts = str(e.get("path", "")).split(".")
        if (len(parts) == 3 and parts[0] == PERSON_ROOT
                and parts[2] == IDENTITY_LEAF):
            cards.setdefault(".".join(parts[:2]), e)
    return cards


def people(unlocked_shields: set[str] | None = None) -> list[tuple[str, str]]:
    """The people a request can be about: each person's id and their identity
    card's answer on one line, in id order. A person whose card is behind a
    locked shield is left out."""
    unlocked = _unlocked_shields() if unlocked_shields is None else unlocked_shields
    return [(person, " ".join(str(card.get("answer", "")).split()))
            for person, card in sorted(_identity_cards().items())
            if not _entry_locked(card, unlocked)]


@dataclass(frozen=True)
class PersonScope:
    """Whose facts a search may return: the user's own, those of the people
    the request is about, and the facts that belong to nobody. Another
    person's facts are out. False when it names nobody, which scopes
    nothing."""
    user: str = ""
    about: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.user or self.about)

    def owner(self, path: str) -> str:
        """The person `path` belongs to, or empty when it is nobody's."""
        parts = path.split(".")
        person = ".".join(parts[:2])
        return person if (len(parts) >= 2 and parts[0] == PERSON_ROOT
                          and person in _identity_cards()) else ""

    def allows(self, path: str) -> bool:
        owner = self.owner(path)
        return not owner or owner == self.user or owner in self.about

    def leads(self, path: str) -> bool:
        """Whether `path` belongs to someone the request is about."""
        return self.owner(path) in self.about


def available_qa_shields() -> list[str]:
    """Sorted, distinct shield names present in the loaded registry (base +
    overlay). Drives the Settings checklist. Loads the KB first so it is
    correct before any retrieval has run."""
    _load_kb()
    shields = {
        s for e in _entries_by_id.values()
        if (s := e.get("shield")) and isinstance(s, str)
    }
    return sorted(shields)


def _build_documents(entries: list[dict[str, Any]]) -> list[Document]:
    docs: list[Document] = []
    for e in entries:
        kind = e.get("kind", "static")
        for q in e.get("questions") or []:
            md: dict[str, Any] = {"qa_id": e.get("id", ""), "kind": kind, "question": q}
            if kind == "static":
                md["answer"] = e.get("answer", "")
            elif kind == "dynamic":
                md["handler"] = e.get("handler", "")
            shield = e.get("shield")
            if shield:
                md["shield"] = shield
            # The sync stamp: a node whose (row_sha256, kb_epoch) doesn't match
            # the current source line + epoch is stale — see sync_kb().
            md["row_sha256"] = e.get("_row_sha256", "")
            md["kb_epoch"] = KB_EPOCH
            # Embed the QUESTION alone. LlamaIndex otherwise folds every metadata
            # value into the embedded text (MetadataMode.EMBED) and, before
            # embedding, guards the metadata length against the chunk size — a
            # long `answer` in metadata then both pollutes the question-only
            # vector and trips "Metadata length (N) is longer than chunk size".
            # Excluding all keys keeps them retrievable from node.metadata while
            # the vector stays derived from `q` only.
            keys = list(md.keys())
            docs.append(Document(
                text=q,
                metadata=md,
                excluded_embed_metadata_keys=keys,
                excluded_llm_metadata_keys=keys,
            ))
    return docs


def _table_row_count() -> int:
    """Row count of `data_seed_memory`, 0 if the table doesn't exist yet."""
    try:
        with psycopg.connect(db.psycopg_dsn(), autocommit=True) as c, c.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(QA_FULL_TABLE))
            )
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception:
        return 0


def _truncate_table() -> None:
    """Empty the pgvector table before a rebuild. No-op if it doesn't exist yet —
    PGVectorStore creates it on the first insert, so there's nothing to clear."""
    with psycopg.connect(db.psycopg_dsn(), autocommit=True) as c, c.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (QA_FULL_TABLE,))
        row = cur.fetchone()
        if row is None or row[0] is None:
            return
        cur.execute(sql.SQL("TRUNCATE {}").format(sql.Identifier(QA_FULL_TABLE)))


def _source_snapshot() -> dict[str, tuple[int, int]]:
    """(mtime_ns, size) per source file — the cheap has-anything-moved guard
    for _ensure_populated. A missing file maps to (0, 0), so the overlay
    appearing or disappearing changes the snapshot too."""
    paths = [QA_JSONL_PATH]
    overlay = _overlay_path()
    if overlay is not None:
        paths.append(overlay)
    relations = _relations_path(overlay)
    if relations is not None:
        paths.append(relations)
    snap: dict[str, tuple[int, int]] = {}
    for p in paths:
        try:
            st = p.stat()
            snap[str(p)] = (st.st_mtime_ns, st.st_size)
        except OSError:
            snap[str(p)] = (0, 0)
    return snap


def _ensure_populated(vs: PGVectorStore) -> None:
    """Reconcile the pgvector table with the JSONL (sync_kb semantics) on the
    first call of the process, and again whenever a source file's mtime/size
    changes — every agent runs in a freshly spawned process, so JSONL edits
    become visible on the next message with no button press. When nothing
    moved, a call costs one stat() per source file. QUERY_AGENT_REBUILD_KB=1
    still forces a TRUNCATE + full re-embed on the first call. A sync failure
    (e.g. Ollama down) is fatal only when it leaves the table empty; with
    existing rows it is logged and retried on the next call, and retrieval
    keeps serving the intact rows.

    Called by the chat-route agents and by /memory/developer. The assistant's
    ReAct loop is NOT among them: an inline reconcile costs one embed call per
    changed row, so it would make a turn's latency a function of how much the
    operator last edited. That surface syncs only from /config."""
    global _populated, _sync_snapshot
    with _lock:
        if not _populated and os.environ.get(REBUILD_ENV) == "1":
            logger.info("%s=1 set; truncating %s and repopulating", REBUILD_ENV, QA_FULL_TABLE)
            try:
                _truncate_table()
            except Exception as e:
                logger.warning("truncate %s failed (%s); falling through to sync", QA_FULL_TABLE, e)
        snapshot = _source_snapshot()
        if _populated and snapshot == _sync_snapshot:
            return
        try:
            counts, had_rows = _sync_locked(vs)
        except Exception:
            if _table_row_count() > 0:
                logger.warning(
                    "_ensure_populated: sync failed; serving existing rows "
                    "and retrying on the next call", exc_info=True,
                )
                return
            raise
        _sync_snapshot = snapshot
    _load_kb()
    if had_rows:
        # The initial populate of an empty table has no prior facts to re-check.
        _stamp_facts_if_changed(counts)


def rebuild_kb() -> dict[str, int]:
    """Reset the in-process registry caches, TRUNCATE data_seed_memory,
    and eagerly re-embed the merged JSONL (the /config 'Repopulate Q&A
    memory' button; same semantics as QUERY_AGENT_REBUILD_KB=1 but without
    a restart). Returns {"entries": N, "documents": M} (M = embedded
    question variants). Raises on embedding failure (e.g. Ollama down) —
    the table may then be empty or partially populated (PGVectorStore inserts
    row-by-row, no wrapping transaction), but _populated stays False, so the
    next successful call truncates and repopulates from scratch.

    Lock order matters: _vector_store() and _load_kb() both take _lock,
    which is non-reentrant — so the store is resolved BEFORE the locked
    section and the registry is rebuilt AFTER it.

    Order inside the lock matters too: the sources are parsed and the documents
    built BEFORE the TRUNCATE. _load_jsonl() raises on malformed config (bad
    JSON, duplicate id/path, a non-string shield), and truncating first would
    empty the operator's table and only then report the typo — with nothing
    left to serve and no rollback, since the TRUNCATE is its own transaction.
    Parsing first makes a validation failure a no-op, matching what the
    incremental path already guarantees."""
    global _populated, _entries_by_id, _alias_table
    vs = _vector_store()
    with _lock:
        # Pure and side-effect free; safe to run before anything is destroyed.
        entries = _load_jsonl()
        docs = _build_documents(entries)
        _populated = False
        _entries_by_id = {}
        _alias_table = {}
        _truncate_table()
        storage = StorageContext.from_defaults(vector_store=vs)
        VectorStoreIndex.from_documents(
            docs, storage_context=storage, embed_model=_embed_model()
        )
        _populated = True
        logger.info("rebuild_kb: re-embedded %d entries (%d question variants)",
                    len(entries), len(docs))
    # While the lock was held, _alias_table/_entries_by_id were empty: concurrent
    # readers see a cache miss (semantic fallback), not corruption — do NOT "fix"
    # this with a lock here (deadlock; _load_kb takes _lock).
    _load_kb()
    return {"entries": len(entries), "documents": len(docs)}


# --- Incremental sync ----------------------------------------------------------

# Metadata keys PGVectorStore's node serialization owns; the metadata-only
# update preserves them verbatim and replaces every other key with the row's
# fresh metadata.
_NODE_BOOKKEEPING_KEYS: tuple[str, ...] = (
    "_node_content", "_node_type", "document_id", "doc_id", "ref_doc_id",
)


def _embed_texts(texts: list[str]) -> list[list[float]]:
    """Batch-embed question strings. Module-level so tests can monkeypatch a
    fake embedder under both sync_kb() and _ensure_populated()."""
    return _embed_model().get_text_embedding_batch(texts)


def _table_exists(cur: Any) -> bool:
    cur.execute("SELECT to_regclass(%s)", (QA_FULL_TABLE,))
    row = cur.fetchone()
    return row is not None and row[0] is not None


def _table_stamps() -> dict[str, str | None]:
    """qa_id -> "row_sha256|kb_epoch" for every row in the vector table. A
    qa_id whose nodes disagree (a past partial write) maps to None so the
    differ treats it as dirty. {} when the table doesn't exist yet."""
    out: dict[str, str | None] = {}
    with psycopg.connect(db.psycopg_dsn(), autocommit=True) as c, c.cursor() as cur:
        if not _table_exists(cur):
            return out
        cur.execute(sql.SQL(
            "SELECT DISTINCT metadata_->>'qa_id', metadata_->>'row_sha256', "
            "metadata_->>'kb_epoch' FROM {}"
        ).format(sql.Identifier(QA_FULL_TABLE)))
        for qa_id, row_sha, epoch in cur.fetchall():
            if not qa_id:
                continue
            stamp = f"{row_sha}|{epoch}"
            out[qa_id] = None if (qa_id in out and out[qa_id] != stamp) else stamp
    return out


def _row_nodes(qa_id: str) -> list[tuple[str, str, dict[str, Any], list[float] | None]]:
    """(node_id, question text, metadata dict, embedding vector) for every node
    of one row. The vector comes back in pgvector's text form ('[0.1,...]'),
    which is valid JSON."""
    with psycopg.connect(db.psycopg_dsn(), autocommit=True) as c, c.cursor() as cur:
        if not _table_exists(cur):
            return []
        cur.execute(sql.SQL(
            "SELECT node_id, text, metadata_, embedding::text FROM {} "
            "WHERE metadata_->>'qa_id' = %s"
        ).format(sql.Identifier(QA_FULL_TABLE)), (qa_id,))
        return [
            (node_id, text, meta if isinstance(meta, dict) else json.loads(meta),
             json.loads(emb) if emb else None)
            for node_id, text, meta, emb in cur.fetchall()
        ]


def _delete_nodes(node_ids: list[str]) -> None:
    if not node_ids:
        return
    with psycopg.connect(db.psycopg_dsn(), autocommit=True) as c, c.cursor() as cur:
        cur.execute(sql.SQL("DELETE FROM {} WHERE node_id = ANY(%s)")
                    .format(sql.Identifier(QA_FULL_TABLE)), (node_ids,))


def _delete_qa_rows(qa_ids: list[str]) -> None:
    if not qa_ids:
        return
    with psycopg.connect(db.psycopg_dsn(), autocommit=True) as c, c.cursor() as cur:
        if not _table_exists(cur):
            return
        cur.execute(sql.SQL("DELETE FROM {} WHERE metadata_->>'qa_id' = ANY(%s)")
                    .format(sql.Identifier(QA_FULL_TABLE)), (qa_ids,))


def _update_node_metadata(node_id: str, old_meta: dict[str, Any], md: dict[str, Any]) -> None:
    """Rewrite one node's stored metadata in place, keeping its vector: the
    top-level keys (what the shield SQL filter reads) and the copies nested in
    _node_content (what retrieval deserializes into the returned node)."""
    new_meta: dict[str, Any] = {
        k: old_meta[k] for k in _NODE_BOOKKEEPING_KEYS if k in old_meta
    }
    new_meta.update(md)
    content = json.loads(old_meta["_node_content"])
    keys = list(md.keys())
    content["metadata"] = md
    content["excluded_embed_metadata_keys"] = keys
    content["excluded_llm_metadata_keys"] = keys
    for rel in content.get("relationships", {}).values():
        if isinstance(rel, dict) and "metadata" in rel:
            rel["metadata"] = md
    new_meta["_node_content"] = json.dumps(content)
    with psycopg.connect(db.psycopg_dsn(), autocommit=True) as c, c.cursor() as cur:
        cur.execute(sql.SQL("UPDATE {} SET metadata_ = %s WHERE node_id = %s")
                    .format(sql.Identifier(QA_FULL_TABLE)),
                    (json.dumps(new_meta), node_id))


def _entry_stamp(e: dict[str, Any]) -> str:
    """The stamp an entry's nodes must carry to count as up to date."""
    return f"{e.get('_row_sha256', '')}|{KB_EPOCH}"


def _diff_rows(
    entries: list[dict[str, Any]], stamps: dict[str, str | None],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], int]:
    """Classify merged JSONL entries against the table's stamps: (new entries,
    dirty entries, deleted qa_ids, unchanged count). A `None` stamp means the
    row's nodes disagree (partial write) — always dirty."""
    new: list[dict[str, Any]] = []
    dirty: list[dict[str, Any]] = []
    unchanged = 0
    ids: set[str] = set()
    for e in entries:
        qa_id = e.get("id")
        if not qa_id:
            continue
        ids.add(qa_id)
        if qa_id not in stamps:
            # A question-less entry (e.g. a _meta marker) yields no embeddable
            # documents, so it can never place a stamp in the table: with no
            # nodes present it is vacuously in sync, NOT perpetually new —
            # otherwise every sync would count it as a change and re-stamp
            # qa.facts_invalidated_at on every message. It still lives in the
            # in-memory registry (uuid lookups work without embeddings).
            if e.get("questions"):
                new.append(e)
            else:
                unchanged += 1
        elif stamps[qa_id] != _entry_stamp(e):
            dirty.append(e)
        else:
            unchanged += 1
    deleted = [qa_id for qa_id in stamps if qa_id not in ids]
    return new, dirty, deleted, unchanged


def _sync_row(vs: PGVectorStore, entry: dict[str, Any]) -> tuple[int, bool]:
    """Reconcile one new/dirty row. Returns (embedded question count,
    metadata_only). The vector derives from the question text alone, so when
    the question multiset is unchanged the nodes' metadata is rewritten in
    place — zero embed calls. Otherwise new nodes are inserted BEFORE the old
    ones are deleted, so retrieval sees old-or-new, never an absent row;
    unchanged question strings keep their stored vectors."""
    docs = _build_documents([entry])
    old = _row_nodes(entry["id"])
    old_questions = sorted(q for _, q, _, _ in old)
    new_questions = sorted(d.text for d in docs)
    # Stored vectors are only reusable when they were produced under the
    # current epoch — an embed-model swap or schema bump invalidates them even
    # though the question text is identical.
    epoch_ok = all(meta.get("kb_epoch") == KB_EPOCH for _, _, meta, _ in old)
    if (old and epoch_ok and old_questions == new_questions
            and all(e is not None for *_, e in old)):
        by_q: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for node_id, q, meta, _ in old:
            by_q.setdefault(q, []).append((node_id, meta))
        for d in docs:
            node_id, meta = by_q[d.text].pop()
            _update_node_metadata(node_id, meta, dict(d.metadata))
        return 0, True
    vectors = {
        q: emb for _, q, meta, emb in old
        if emb is not None and meta.get("kb_epoch") == KB_EPOCH
    }
    need = sorted({d.text for d in docs} - set(vectors))
    if need:
        for q, vec in zip(need, _embed_texts(need), strict=True):
            vectors[q] = vec
    nodes: list[BaseNode] = [
        TextNode(
            text=d.text,
            metadata=dict(d.metadata),
            excluded_embed_metadata_keys=list(d.metadata.keys()),
            excluded_llm_metadata_keys=list(d.metadata.keys()),
            embedding=vectors[d.text],
        )
        for d in docs
    ]
    if nodes:
        vs.add(nodes)
    _delete_nodes([node_id for node_id, *_ in old])
    return len(need), False


def _sync_locked(vs: PGVectorStore) -> tuple[dict[str, int], bool]:
    """The reconcile body; assumes _lock is held. Returns (counts, whether the
    table already had stamped rows). Loader validation errors raise before any
    write — the table is left untouched, not emptied. A row that fails to
    embed is skipped (its old nodes stay; it remains dirty and retries next
    sync); after all rows are attempted, any failures raise one RuntimeError."""
    global _populated, _entries_by_id, _alias_table
    entries = _load_jsonl()
    stamps = _table_stamps()
    new, dirty, deleted, unchanged = _diff_rows(entries, stamps)
    counts = {"unchanged": unchanged, "updated": 0, "embedded": 0,
              "deleted": len(deleted)}
    _delete_qa_rows(deleted)
    errors: list[str] = []
    embedded_questions = 0
    for e in new + dirty:
        try:
            n_embedded, metadata_only = _sync_row(vs, e)
        except Exception as exc:  # noqa: BLE001 — isolate per row; report below
            errors.append(f"{e['id']}: {exc}")
            continue
        embedded_questions += n_embedded
        counts["updated" if metadata_only else "embedded"] += 1
    if counts["updated"] or counts["embedded"] or counts["deleted"]:
        # Invalidate the registry caches even on partial failure — whatever
        # succeeded is live and _load_kb() rebuilds from the same file.
        _entries_by_id = {}
        _alias_table = {}
        logger.info("sync_kb: %s (%d question embeds)", counts, embedded_questions)
    if errors:
        raise RuntimeError(
            f"sync_kb: {len(errors)} row(s) failed to embed "
            f"(they stay stale and retry next sync) — first: {errors[0]}"
        )
    _populated = True
    return counts, bool(stamps)


def _stamp_facts_if_changed(counts: dict[str, int]) -> None:
    """Post the one-time re-check-facts signal, but only when the sync actually
    changed something — a clean reconcile stays silent.

    The cause recorded is "qa_sync" for both callers of this function:
    `sync_kb` (the Settings 'Repopulate' button) and `_ensure_populated` do the
    same thing for the same reason — a source file on disk no longer matches
    the table — and the notice reads the same either way.

    The stamp is global; acknowledging it is per room (see the assistant's
    `_maybe_post_context_marker`). A room that has not run since the sync is
    told the next time it does, however long that is — which is the point: the
    room whose transcript holds the stale answer is the room that has to hear
    about it."""
    if not (counts["updated"] or counts["embedded"] or counts["deleted"]):
        return
    try:
        db.mark_facts_invalidated("qa_sync")
    except Exception:  # pragma: no cover — no app context; the sync succeeded
        logger.warning("sync_kb: could not stamp qa.facts_invalidated_at", exc_info=True)


def sync_kb() -> dict[str, int]:
    """Reconcile data_seed_memory with the merged JSONL instead of wiping it:
    unchanged rows are skipped, metadata-only edits (answer/shield/path/handler)
    update nodes in place with zero embed calls, question edits embed only the
    changed strings, and vanished ids are deleted. Returns row counts
    {"unchanged", "updated", "embedded", "deleted"}. Stamps
    qa.facts_invalidated_at only when something changed. Raises on loader
    validation errors (table untouched) and on embed failures (other rows
    intact; failed rows stay stale and retry on the next sync).

    Lock order matters: _vector_store() and _load_kb() both take _lock, which
    is non-reentrant — the store is resolved BEFORE the locked section and the
    registry is rebuilt AFTER it (same pattern as rebuild_kb)."""
    vs = _vector_store()
    with _lock:
        counts, _ = _sync_locked(vs)
    _load_kb()
    _stamp_facts_if_changed(counts)
    return counts


# --- Matching -----------------------------------------------------------------


def _unlocked_shields() -> set[str]:
    """Shields the operator has unlocked (the qa.unlocked_shields setting).
    Empty when unset or when called outside a Flask app context — the safe
    default, which keeps every shielded entry hidden."""
    try:
        val = db.get_setting("qa.unlocked_shields")
    except Exception:
        return set()
    return set(val) if isinstance(val, list) else set()


def _entry_locked(entry: dict[str, Any], unlocked: set[str]) -> bool:
    """True if `entry` is hidden from the LLM: it carries a shield that is not
    in `unlocked`. An entry with no shield is always visible. A malformed
    (non-string) shield is treated as locked — fail closed, never revealed."""
    shield = entry.get("shield")
    if not shield:
        return False
    if not isinstance(shield, str):
        return True
    return shield not in unlocked


def _drop_locked(matches: list[Match], unlocked: set[str]) -> list[Match]:
    """Layer-2 backstop: drop matches whose current in-memory entry is locked,
    order preserved. Pure over `_entries_by_id`, so unit-testable with no DB.
    Its real value is cross-process staleness (another process's `_entries_by_id`
    still carries an old shield after this process's pgvector table has been
    repopulated, or vice versa) and that a lock toggle in Settings takes effect
    on the next query with no repopulate needed."""
    return [
        m for m in matches
        if not _entry_locked(_entries_by_id.get(m.qa_id) or {}, unlocked)
    ]


def _shield_filters(unlocked: set[str]) -> MetadataFilters:
    """pgvector metadata filter that keeps only retrievable nodes: unshielded
    ones (no `shield` metadata key -> IS_EMPTY) plus any whose shield is
    unlocked. Locked shields are excluded in SQL, so they never occupy a top-K
    slot."""
    keep: list[MetadataFilter | MetadataFilters] = [
        MetadataFilter(key="shield", value=None, operator=FilterOperator.IS_EMPTY),
    ]
    if unlocked:
        keep.append(MetadataFilter(
            key="shield", value=sorted(unlocked), operator=FilterOperator.IN))
    return MetadataFilters(filters=keep, condition=FilterCondition.OR)


def _exact_match(query: str, *, unlocked_shields: set[str] | None = None) -> Match | None:
    """The alias lookup: an answer only when exactly one *visible* entry claims
    the normalized query.

    Shield filtering happens before the count, so a locked claimant never makes
    an otherwise-unambiguous alias ambiguous. Two surviving claimants are not
    an answer — returning either at score 1.0 would be an arbitrary pick
    dressed as certainty — so this declines and the caller falls through to its
    own retrieval path."""
    norm = _normalize_query(query)
    qa_ids = _alias_table.get(norm)
    if not qa_ids:
        return None
    unlocked = _unlocked_shields() if unlocked_shields is None else unlocked_shields
    visible = [
        qa_id for qa_id in qa_ids
        if not _entry_locked(_entries_by_id.get(qa_id) or {}, unlocked)
    ]
    if len(visible) != 1:
        return None
    return Match(qa_id=visible[0], method="exact", score=1.0, matched_question=norm)


def _semantic_ranked(query: str, vs: PGVectorStore, *,
                     unlocked_shields: set[str] | None = None) -> list[Match]:
    """Retrieve TOP_K_NODES question nodes, aggregate by qa_id (max score per
    qa_id), return the entries ranked descending by score — callers cap how
    many entries they want (e.g. `[:TOP_K_FILTER]`). Locked shields are
    excluded at the vector query (so they never occupy a node slot) and again
    as an in-memory backstop. **No** MIN_SCORE gating — for the caller to
    apply."""
    unlocked = _unlocked_shields() if unlocked_shields is None else unlocked_shields
    index = VectorStoreIndex.from_vector_store(vs, embed_model=_embed_model())
    # The query vector is supplied rather than left to the retriever, which
    # would embed the string a second time — `embed_query` has it already (the
    # claim search asked for the same one). A QueryBundle carrying an
    # `embedding` skips the retriever's own embed entirely.
    nodes = index.as_retriever(
        similarity_top_k=TOP_K_NODES, filters=_shield_filters(unlocked),
    ).retrieve(QueryBundle(query_str=query, embedding=embed_query(query)))
    if not nodes:
        return []
    by_qa: dict[str, tuple[float, str]] = {}   # qa_id -> (best_score, matched_question)
    for n in nodes:
        md = n.metadata or {}
        qa_id = md.get("qa_id") or ""
        if not qa_id:
            continue
        score = float(n.score) if n.score is not None else 0.0
        cur = by_qa.get(qa_id)
        if cur is None or score > cur[0]:
            by_qa[qa_id] = (score, md.get("question") or "")
    ranked = sorted(by_qa.items(), key=lambda kv: kv[1][0], reverse=True)
    matches = [
        Match(qa_id=qa, method="semantic", score=s, matched_question=q)
        for qa, (s, q) in ranked
    ]
    return _drop_locked(matches, unlocked)


# Per-signal candidate budgets for the filter-pipeline ranking: the top
# TOP_K_VECTOR entries by embedding similarity plus the top TOP_K_FULLTEXT by
# lexical full-text, deduplicated. The signals are NOT weighted against each
# other — their score scales aren't commensurable, and relevance judgment
# belongs to the filter LLM downstream.
TOP_K_VECTOR: int = 5
TOP_K_FULLTEXT: int = 5
# A query token matching a QUESTION says more than one matching somewhere in a
# long answer.
_FULLTEXT_QUESTION_BOOST: float = 2.0


# (qa_id, [(question, its tokens)...], union of question tokens, answer tokens)
_FulltextDoc = tuple[str, list[tuple[str, set[str]]], set[str], set[str]]
# (the registry it was built from, its unlocked shields, docs, idf) — see
# _fulltext_index for why the registry object itself is the cache key.
_fulltext_index_cache: tuple[
    dict[str, dict[str, Any]], frozenset[str], list[_FulltextDoc], dict[str, float]
] | None = None


def _fulltext_index(
    unlocked: set[str],
) -> tuple[list[_FulltextDoc], dict[str, float]]:
    """The query-independent half of `_fulltext_ranked`: every visible entry
    tokenized, plus the IDF table over that document set. Cached, because
    nothing here varies with the query — only the query's own tokenization does.

    The cache key is the *identity* of the `_entries_by_id` dict plus the
    unlocked-shield set, which needs no invalidation hooks at the write sites:
    the registry is only ever replaced wholesale (`_load_kb`, `rebuild_kb`,
    `_sync_locked` all rebind it, never mutate in place), so a new registry is
    a new object and misses. Holding the reference is what makes `is` sound —
    the old dict cannot be freed and have its id recycled under us. Shields are
    part of the key because locked entries are excluded from the document set,
    so document frequencies differ per unlocked set (and hidden entries must
    not leak into visible scores); a Settings toggle therefore takes effect on
    the next query."""
    global _fulltext_index_cache
    key = frozenset(unlocked)
    cached = _fulltext_index_cache
    if cached is not None and cached[0] is _entries_by_id and cached[1] == key:
        return cached[2], cached[3]

    from math import log

    from memory.retrieval import _tokenize

    docs: list[_FulltextDoc] = []
    df: dict[str, int] = {}
    for qa_id, entry in _entries_by_id.items():
        if _entry_locked(entry, unlocked):
            continue
        per_question = [(q, _tokenize(q)) for q in (entry.get("questions") or [])]
        q_tokens: set[str] = set().union(*(t for _, t in per_question), set())
        # A roster's answer is every member's label. Indexing it would surface
        # the roster on single-person queries and hand the document frequency
        # of exactly the rarest name tokens an extra document.
        a_tokens = (set() if entry.get("_derived") == "roster"
                    else _tokenize(str(entry.get("answer") or "")))
        docs.append((qa_id, per_question, q_tokens, a_tokens))
        for tok in q_tokens | a_tokens:
            df[tok] = df.get(tok, 0) + 1
    n_docs = len(docs)
    idf = {tok: log(1.0 + n_docs / count) for tok, count in df.items()}
    _fulltext_index_cache = (_entries_by_id, key, docs, idf)
    return docs, idf


def _fulltext_ranked(query: str, *,
                     unlocked_shields: set[str] | None = None) -> list[Match]:
    """Lexical ranking over the in-memory registry: IDF-weighted token overlap
    against every entry's questions AND answer text (answers live only in the
    registry — the vector store indexes questions). Works with the embedding
    server down. The tokenized corpus and its IDF table come from
    `_fulltext_index` (built once per registry); a query costs only its own
    tokenization plus a scan of the entries.

    `Match.score` is IDF-weighted QUERY COVERAGE in 0..1 — an absolute
    measure, not max-normalized (max-normalizing handed the best hit a
    misleading 1.0 on every query, however weak): 1.0 means every query token
    was matched in the entry's questions; answer-only matches count at
    1/_FULLTEXT_QUESTION_BOOST; query tokens the whole KB lacks count against
    coverage at the rarest-token weight. Ranking order is unaffected (the
    denominator is per-query constant). matched_question is the entry's
    best-overlapping question. Locked-shield entries are excluded. No
    stemming: 'rivers' does not match 'river'."""
    from math import log

    from memory.retrieval import _tokenize

    query_tokens = _tokenize(query)
    if not query_tokens or not _entries_by_id:
        return []
    unlocked = _unlocked_shields() if unlocked_shields is None else unlocked_shields
    docs, idf = _fulltext_index(unlocked)

    n_docs = len(docs)
    # A query token absent from the whole KB is "rarest possible" (df would be
    # 1 on first appearance) — it weighs into the coverage denominator so an
    # entry can't score 1.0 on a query the KB only half-covers.
    unknown_idf = log(1.0 + n_docs)
    denom = sum(idf.get(tok, unknown_idf) * _FULLTEXT_QUESTION_BOOST
                for tok in query_tokens)
    if denom <= 0.0:
        return []
    scored: list[tuple[float, str, str]] = []   # (coverage, qa_id, matched_question)
    for qa_id, per_question, q_tokens, a_tokens in docs:
        score = 0.0
        for tok in query_tokens:
            if tok in q_tokens:
                score += idf.get(tok, 0.0) * _FULLTEXT_QUESTION_BOOST
            elif tok in a_tokens:
                score += idf.get(tok, 0.0)
        if score <= 0.0:
            continue
        matched = max(
            per_question, key=lambda qt: len(query_tokens & qt[1]), default=("", set()),
        )[0]
        scored.append((score / denom, qa_id, matched))
    scored.sort(key=lambda x: -x[0])
    return [
        Match(qa_id=qa_id, method="fulltext", score=coverage,
              matched_question=matched)
        for coverage, qa_id, matched in scored
    ]


def _hybrid_seed_ranked(query: str, vs: PGVectorStore, *,
                        top_k_vector: int | None = None,
                        top_k_fulltext: int | None = None,
                        unlocked_shields: set[str] | None = None) -> list[Match]:
    """The filter pipelines' candidate set: the top `top_k_vector` entries by
    question-embedding similarity (`_semantic_ranked`) plus the top
    `top_k_fulltext` by lexical full-text (`_fulltext_ranked`), deduplicated.

    The signals are deliberately NOT weighted against each other — a weighted
    score blend was tried and buried perfect rare-token matches under
    mediocre embedding scores (the scales aren't commensurable). Each signal
    fills its own quota; deciding which candidates are actually relevant is
    the filter LLM's job. The returned order interleaves the two quotas
    (best vector, best full-text, second vector, ...), which is
    presentation-neutral: no signal outranks the other.

    `Match.score` is the surfacing signal's own normalized score (the max of
    the two when both surfaced the entry) — display/telemetry only, never
    compared across entries. `method` records the surfacing signals
    ("semantic", "fulltext", or "semantic+fulltext"); `matched_question`
    comes from the signal that won the entry its slot. Degrades to
    full-text-only when the embedding server is unreachable — lexical
    retrieval needs no model at all. A budget of 0 disables that signal."""
    n_vec = TOP_K_VECTOR if top_k_vector is None else top_k_vector
    n_lex = TOP_K_FULLTEXT if top_k_fulltext is None else top_k_fulltext
    unlocked = _unlocked_shields() if unlocked_shields is None else unlocked_shields
    vec_ranked: list[Match] = []
    if n_vec > 0:
        try:
            vec_ranked = _semantic_ranked(query, vs,
                                          unlocked_shields=unlocked)[:n_vec]
        except Exception:
            logger.warning(
                "seed retrieval: vector ranking failed; full-text only",
                exc_info=True)
    lex_ranked = (_fulltext_ranked(query, unlocked_shields=unlocked)[:n_lex]
                  if n_lex > 0 else [])
    vec = {m.qa_id: m for m in vec_ranked}
    lex = {m.qa_id: m for m in lex_ranked}

    def _fused(qa_id: str, primary: Match) -> Match:
        v, f = vec.get(qa_id), lex.get(qa_id)
        score = max(v.score if v else 0.0, f.score if f else 0.0)
        method = "+".join(name for name, m in (("semantic", v), ("fulltext", f))
                          if m is not None)
        return Match(qa_id=qa_id, method=method, score=score,
                     matched_question=primary.matched_question)

    fused: list[Match] = []
    seen: set[str] = set()
    vec_iter, lex_iter = iter(vec_ranked), iter(lex_ranked)
    take_vec = True
    while True:
        it = vec_iter if take_vec else lex_iter
        other = lex_iter if take_vec else vec_iter
        m = next((x for x in it if x.qa_id not in seen), None)
        if m is None:
            rest = [x for x in other if x.qa_id not in seen]
            fused.extend(_fused(x.qa_id, x) for x in rest)
            seen.update(x.qa_id for x in rest)
            break
        seen.add(m.qa_id)
        fused.append(_fused(m.qa_id, m))
        take_vec = not take_vec
    return fused


def _resolve_match(match: Match, ctx: QueryContext) -> str:
    entry = _entries_by_id.get(match.qa_id)
    if entry is None:
        return f"(unknown qa_id: {match.qa_id})"
    kind = entry.get("kind")
    if kind == "static":
        return entry.get("answer") or "(no answer)"
    if kind == "dynamic":
        handler_name = entry.get("handler") or ""
        fn = HANDLERS.get(handler_name)
        if fn is None:
            return f"(no handler implementation: {handler_name!r})"
        try:
            return fn(ctx)
        except Exception as e:
            return f"(handler {handler_name!r} raised {type(e).__name__}: {e})"
    return "(unknown kind in match)"


# --- Payload helpers (lifted from agent classes) ------------------------------


@dataclass
class SeedMemory:
    """A curated Q&A entry surfaced as a memory. `uuid` is the jsonl `id`.
    `answer` holds the static answer text, or a dynamic handler's resolved
    output. `kind` is "static" or "dynamic"."""
    uuid: str
    path: str
    source: str   # "user-overlay" | "upstream"
    answer: str
    score: float
    kind: str = "static"


def retrieve_seed_memories(
    query: str, *, limit: int = 5,
    _ranker: Callable[[str], list[Match]] | None = None,
    unlocked_shields: set[str] | None = None,
) -> list[SeedMemory]:
    """Curated static Q&A entries relevant to `query`, as memories. Ranked by the
    seed store's question-embedding similarity (>= MIN_SCORE), deduped by uuid,
    capped at `limit`. Dynamic/handler entries and locked-shield entries are
    excluded. `_ranker` is injected by tests; in production it runs the
    semantic ranker (which itself applies the shield filter)."""
    unlocked = _unlocked_shields() if unlocked_shields is None else unlocked_shields
    rank = _ranker or (lambda q: _semantic_ranked(q, _vector_store(),
                                                   unlocked_shields=unlocked))
    out: list[SeedMemory] = []
    for m in rank(query):
        if m.score < MIN_SCORE:
            continue
        entry = _entries_by_id.get(m.qa_id)
        if entry is None or entry.get("kind") != "static":
            continue
        if _entry_locked(entry, unlocked):
            continue
        out.append(SeedMemory(
            uuid=m.qa_id,
            path=str(entry.get("path", "")),
            source=str(entry.get("_source", "upstream")),
            answer=str(entry.get("answer", "")),
            score=m.score,
        ))
        if len(out) >= limit:
            break
    return out


def answers_by_path(
    query: str, *, qctx: QueryContext,
    unlocked_shields: set[str] | None = None,
) -> list[SeedMemory]:
    """The entries a path names, when `query` is one: the entry whose `path`
    equals it, then — when the query is dotted — every entry under it
    (`path` starting with the query plus "."), in path order. Empty when the
    query names no path, so the caller falls back to search.

    A lookup, not a ranking: a fact's path is shown beside it in every recalled
    line, and a model that wants that fact again — or the facts filed under
    it — names the path. Search only found them when the embedding happened to
    favour them. Prefixes are matched only for a dotted query, so a plain word
    that happens to be a top-level path segment is still searched. Locked-shield
    entries are excluded and dynamic entries resolved, as in
    `retrieve_seed_answers`. Callers load the registry first (`_load_kb`)."""
    path = query.strip()
    if not path or any(c.isspace() for c in path):
        return []
    unlocked = _unlocked_shields() if unlocked_shields is None else unlocked_shields
    under = path + "."
    named = sorted(
        ((str(e.get("path", "")), qa_id) for qa_id, e in _entries_by_id.items()
         if str(e.get("path", "")) == path
         or ("." in path and str(e.get("path", "")).startswith(under))),
        key=lambda pair: (pair[0] != path, pair[0]))
    out: list[SeedMemory] = []
    for entry_path, qa_id in named:
        entry = _entries_by_id[qa_id]
        if _entry_locked(entry, unlocked):
            continue
        kind = str(entry.get("kind", "static"))
        answer = (str(entry.get("answer", "")) if kind == "static"
                  else _resolve_match(Match(qa_id=qa_id, method="exact",
                                            score=1.0), qctx))
        out.append(SeedMemory(
            uuid=qa_id, path=entry_path,
            source=str(entry.get("_source", "upstream")),
            answer=answer, score=1.0, kind=kind))
    return out


def retrieve_seed_answers(
    query: str, *, qctx: QueryContext, limit: int = 5,
    _ranker: Callable[[str], list[Match]] | None = None,
    unlocked_shields: set[str] | None = None,
) -> list[SeedMemory]:
    """Top-N curated Q&A entries (static AND dynamic) relevant to `query`, as
    SeedMemory. Static entries carry their answer text; dynamic entries carry
    their handler's resolved output (handlers are read-only, resolved via
    `_resolve_match`). Ranked by question-embedding similarity (>= MIN_SCORE, no
    margin gate), capped at `limit`; the ranker aggregates by qa_id, so entries
    are unique per qa_id. Locked-shield entries are excluded. `_ranker` is
    injected by tests; in production it runs the semantic ranker (which itself
    applies the shield filter).

    Unlike `retrieve_seed_memories` (static-only, for the always-on chat block),
    this resolves dynamic handlers on demand for the assistant's `memory_query`
    action."""
    unlocked = _unlocked_shields() if unlocked_shields is None else unlocked_shields
    rank = _ranker or (lambda q: _semantic_ranked(q, _vector_store(),
                                                   unlocked_shields=unlocked))
    out: list[SeedMemory] = []
    for m in rank(query):
        if m.score < MIN_SCORE:
            continue
        entry = _entries_by_id.get(m.qa_id)
        if entry is None or _entry_locked(entry, unlocked):
            continue
        kind = str(entry.get("kind", "static"))
        answer = (str(entry.get("answer", "")) if kind == "static"
                  else _resolve_match(m, qctx))
        out.append(SeedMemory(
            uuid=m.qa_id,
            path=str(entry.get("path", "")),
            source=str(entry.get("_source", "upstream")),
            answer=answer,
            score=m.score,
            kind=kind,
        ))
        if len(out) >= limit:
            break
    return out
