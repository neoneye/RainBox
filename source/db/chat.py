"""Chat persistence.

Split out of db.py. Holds chatrooms, chat users, memberships, messages, the
LISTEN/NOTIFY helpers, per-room workspace-shell state, default seeding
(seed_chat_defaults), and the cron-events helper (post_cron_event). Re-exported
from db for import compatibility.
"""
import hashlib
import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa

from db.models import (
    CHAT_NOTIFY_CHANNEL,
    CHAT_NOTIFY_MAX_TEXT,
    CRON_ROOM_UUID,
    CRON_SYSTEM_NAME,
    CRON_SYSTEM_UUID,
    AssistantWriteIntent,
    ChatMessage,
    ChatUser,
    Chatroom,
    ChatroomFolder,
    ChatroomMember,
    FeedbackEvent,
    Persona,
    PersonaRevision,
    Prompt,
    WorkspaceShellState,
    db,
)

logger = logging.getLogger(__name__)

# Message kinds that represent an agent's *final* output for a turn. Posting any
# of these clears the sender's lingering kind="progress" bubbles. "message" is a
# real conversational reply (fed back to LLMs as transcript context); "notice"
# is an operational message (e.g. "the model server is down") — visible in the
# UI but deliberately NOT a conversation turn, so transcript builders that filter
# to kind=="message" exclude it and models can't parrot it back.
_TERMINAL_KINDS: frozenset[str] = frozenset({"message", "notice", "alternative"})


def get_human_user() -> ChatUser | None:
    """The single human operator (this demo always seeds exactly one)."""
    return (
        db.session.query(ChatUser)
        .filter(ChatUser.user_type == "human")
        .order_by(ChatUser.id.asc())
        .first()
    )


def get_chat_user(user_uuid: UUID) -> ChatUser | None:
    return (
        db.session.query(ChatUser).filter(ChatUser.uuid == user_uuid).one_or_none()
    )


def list_agent_chat_users() -> list[ChatUser]:
    return (
        db.session.query(ChatUser)
        .filter(ChatUser.user_type == "agent")
        .order_by(ChatUser.name.asc())
        .all()
    )


def get_chatroom(room_uuid: UUID) -> Chatroom | None:
    return (
        db.session.query(Chatroom).filter(Chatroom.uuid == room_uuid).one_or_none()
    )


def rename_chatroom(room_uuid: UUID, name: str) -> None:
    room = get_chatroom(room_uuid)
    if room is None:
        raise LookupError(f"chatroom {room_uuid} not found")
    room.name = name
    db.session.commit()


def delete_chatroom(room_uuid: UUID) -> None:
    """Delete a room and everything that hangs off it. chat_message,
    chatroom_member and workspace_shell_state all declare ON DELETE CASCADE, so
    deleting the chatroom row removes its messages and members along with it."""
    room = get_chatroom(room_uuid)
    if room is None:
        raise LookupError(f"chatroom {room_uuid} not found")
    db.session.delete(room)
    db.session.commit()


def list_room_members(room_uuid: UUID) -> list[dict[str, Any]]:
    """Members of a room as display dicts {uuid, name, user_type}, humans first
    then agents, each group by name."""
    rows = (
        db.session.query(ChatUser)
        .join(ChatroomMember, ChatroomMember.user_uuid == ChatUser.uuid)
        .filter(ChatroomMember.room_uuid == room_uuid)
        .order_by(ChatUser.user_type.desc(), ChatUser.name.asc())
        .all()
    )
    return [
        {"uuid": str(u.uuid), "name": u.name, "user_type": u.user_type} for u in rows
    ]


def get_room_member_uuids(room_uuid: UUID) -> list[UUID]:
    rows = (
        db.session.query(ChatroomMember)
        .filter(ChatroomMember.room_uuid == room_uuid)
        .all()
    )
    return [r.user_uuid for r in rows]


def add_room_member(room_uuid: UUID, user_uuid: UUID) -> bool:
    """Add a user to a room. Idempotent: returns True if a new membership row
    was created, False if the user was already a member (no duplicate inserted).
    The (room_uuid, user_uuid) unique index also guards against duplicates."""
    existing = (
        db.session.query(ChatroomMember)
        .filter(
            ChatroomMember.room_uuid == room_uuid,
            ChatroomMember.user_uuid == user_uuid,
        )
        .first()
    )
    if existing is not None:
        return False
    db.session.add(ChatroomMember(room_uuid=room_uuid, user_uuid=user_uuid))
    db.session.commit()
    return True


def remove_room_member(room_uuid: UUID, user_uuid: UUID) -> bool:
    """Remove a user from a room. Returns True if a membership row was deleted,
    False if the user wasn't a member. Messages are untouched (chat_message has
    no FK on sender_uuid), so a removed agent's history stays in the room."""
    deleted = (
        db.session.query(ChatroomMember)
        .filter(
            ChatroomMember.room_uuid == room_uuid,
            ChatroomMember.user_uuid == user_uuid,
        )
        .delete()
    )
    db.session.commit()
    return deleted > 0


ROOM_TYPES = ("assistant", "agents", "direct")


def create_chatroom(
    name: str, created_by: UUID, member_uuids: list[UUID],
    room_type: str = "agents", folder_uuid: UUID | None = None,
) -> Chatroom:
    """Create a room. The creator (the human) is always a member; `member_uuids`
    are the additional participants (agents). Duplicates are ignored.
    `room_type` is "assistant" (operator + the assistant), "agents" (group
    chat with responder agents) or "direct" (one-to-one operator<->model chat;
    see DirectChatAgent). The caller picks the members each type needs. With
    `folder_uuid` the room is created inside that folder, after the rooms
    already there; the folder must exist."""
    if room_type not in ROOM_TYPES:
        raise ValueError(f"invalid room_type: {room_type!r}")
    position = 0
    if folder_uuid is not None:
        if db.session.execute(sa.select(ChatroomFolder.id).where(
                ChatroomFolder.uuid == folder_uuid)).first() is None:
            raise ValueError(f"no such folder: {folder_uuid}")
        position = db.session.execute(
            sa.select(sa.func.count()).select_from(Chatroom)
            .where(Chatroom.folder_uuid == folder_uuid)).scalar() or 0
    room = Chatroom(name=name, created_by=created_by, room_type=room_type,
                    folder_uuid=folder_uuid, position=int(position))
    db.session.add(room)
    db.session.flush()  # assign room.uuid before inserting members
    seen: set[UUID] = set()
    for member in [created_by, *member_uuids]:
        if member in seen:
            continue
        seen.add(member)
        db.session.add(ChatroomMember(room_uuid=room.uuid, user_uuid=member))
    db.session.commit()
    return room


# Sentinel for set_chatroom_settings: distinguishes "leave this field alone"
# from "set it to None" (clearing the model).
_UNSET: Any = object()


def set_chatroom_settings(
    room_uuid: UUID,
    *,
    system_prompt: str = _UNSET,
    model_uuid: UUID | None = _UNSET,
    prompt_uuid: UUID | None = _UNSET,
    request_timeout: int | None = _UNSET,
    history_window: int | None = _UNSET,
) -> Chatroom:
    """Update a direct room's settings; only the fields passed are changed
    (model_uuid=None clears the model; prompt_uuid=None unlinks the stored
    prompt so the free-text system_prompt applies again; request_timeout=None
    falls back to the model config's timeout; history_window=None means the
    model sees the whole room again). Applied mid-conversation: the
    next direct-chat turn reads the room row fresh. Raises LookupError if the
    room is gone, ValueError if it isn't a direct room."""
    room = get_chatroom(room_uuid)
    if room is None:
        raise LookupError(f"chatroom {room_uuid} not found")
    if room.room_type != "direct":
        raise ValueError("settings apply to direct rooms only")
    if system_prompt is not _UNSET:
        room.system_prompt = system_prompt
    if model_uuid is not _UNSET:
        room.model_uuid = model_uuid
    if prompt_uuid is not _UNSET:
        room.prompt_uuid = prompt_uuid
    if request_timeout is not _UNSET:
        room.request_timeout = request_timeout
    if history_window is not _UNSET:
        room.history_window = history_window
    db.session.commit()
    return room


def resolve_room_system_prompt(room: Chatroom) -> str:
    """The system prompt a direct-room turn actually sends. A linked stored
    prompt (room.prompt_uuid → prompt.uuid, the /prompt page) wins and is read
    fresh each turn, so editing that version applies from the next reply. If
    the linked version was deleted the room sends no system message (empty)
    rather than silently reviving stale free text. Unlinked rooms use their
    own free-text system_prompt."""
    if room.prompt_uuid is not None:
        prompt = db.session.execute(
            sa.select(Prompt).where(Prompt.uuid == room.prompt_uuid)
        ).scalar_one_or_none()
        return prompt.content if prompt is not None else ""
    return room.system_prompt or ""


@dataclass(frozen=True)
class PersonaResolution:
    """What a member's persona resolves to for one turn: the text to inject and
    the revision that produced it. `text` empty means the turn carries no
    persona block at all — no persona linked, the persona was deleted, or it
    has never been saved."""

    text: str
    revision_uuid: UUID | None
    persona_uuid: UUID | None
    name: str


_NO_PERSONA = PersonaResolution(text="", revision_uuid=None,
                                persona_uuid=None, name="")


def get_member_persona_row(room_uuid: UUID, user_uuid: UUID) -> ChatroomMember | None:
    """The membership row carrying a participant's persona binding, or None
    when that user is not in the room."""
    return db.session.execute(
        sa.select(ChatroomMember).where(
            ChatroomMember.room_uuid == room_uuid,
            ChatroomMember.user_uuid == user_uuid)
    ).scalar_one_or_none()


def resolve_member_persona(room_uuid: UUID, user_uuid: UUID) -> PersonaResolution:
    """The persona text this participant's turn actually sends, read fresh so
    an edit on /persona reaches its next reply with no re-linking.

    Pinned members (persona_revision_uuid set) get that exact revision and stop
    following edits. Following members get the persona's current content, which
    is the newest revision by the table's invariant; the newest revision's uuid
    is stamped so the turn records what it used either way.

    A non-member, a deleted persona, a pin whose revision is gone, and a
    persona that was never saved all resolve to no block — fail-obvious,
    matching resolve_room_system_prompt: the member visibly has no voice rather
    than quietly using text the operator thought they had replaced."""
    member = get_member_persona_row(room_uuid, user_uuid)
    if member is None or member.persona_uuid is None:
        return _NO_PERSONA
    persona = db.session.execute(
        sa.select(Persona).where(Persona.uuid == member.persona_uuid)
    ).scalar_one_or_none()
    if persona is None:
        return _NO_PERSONA
    if member.persona_revision_uuid is not None:
        pinned = db.session.execute(
            sa.select(PersonaRevision).where(
                PersonaRevision.uuid == member.persona_revision_uuid,
                PersonaRevision.persona_uuid == persona.uuid)
        ).scalar_one_or_none()
        if pinned is None:
            return _NO_PERSONA
        return PersonaResolution(text=pinned.content, revision_uuid=pinned.uuid,
                                 persona_uuid=persona.uuid, name=persona.name)
    newest = db.session.execute(
        sa.select(PersonaRevision)
        .where(PersonaRevision.persona_uuid == persona.uuid)
        .order_by(PersonaRevision.id.desc()).limit(1)
    ).scalar_one_or_none()
    if newest is None or not persona.content:
        return _NO_PERSONA
    return PersonaResolution(text=persona.content, revision_uuid=newest.uuid,
                             persona_uuid=persona.uuid, name=persona.name)


def set_member_persona(
    room_uuid: UUID,
    user_uuid: UUID,
    *,
    persona_uuid: UUID | None = _UNSET,
    persona_revision_uuid: UUID | None = _UNSET,
) -> ChatroomMember:
    """Link or unlink a participant's persona; only the fields passed change.
    persona_uuid=None unlinks and releases any pin; persona_revision_uuid=None
    releases the pin so the member follows the newest revision again.

    Setting persona_uuid clears persona_revision_uuid unless a pin is passed in
    the same call: picking a persona starts in follow-newest, including when it
    replaces a persona that was pinned.

    Applied mid-conversation — the next turn resolves fresh. Raises LookupError
    when that user is not a member of that room."""
    member = get_member_persona_row(room_uuid, user_uuid)
    if member is None:
        raise LookupError(f"user {user_uuid} is not a member of room {room_uuid}")
    if persona_uuid is not _UNSET:
        member.persona_uuid = persona_uuid
        if persona_revision_uuid is _UNSET:
            member.persona_revision_uuid = None
    if persona_revision_uuid is not _UNSET:
        member.persona_revision_uuid = persona_revision_uuid
    db.session.commit()
    return member


# Tool families that are off in a room until switched on there. The diary is
# the operator's private writing, and a room may have other people in it (a
# bridged Telegram or Discord chat), so it is readable only in the rooms where
# its switch was turned on — the room Settings switch is the whole grant.
OPT_IN_TOOL_FAMILIES: frozenset[str] = frozenset({"diary"})


def member_disabled_tool_families(room_uuid: UUID, user_uuid: UUID) -> set[str]:
    """The tool families that are off for this participant in this room: the
    ones switched off, plus every opt-in family not switched on. When the
    user is not a member, only the opt-in families."""
    member = get_member_persona_row(room_uuid, user_uuid)
    if member is None:
        return set(OPT_IN_TOOL_FAMILIES)
    switched_on = set(member.enabled_tool_families or [])
    return (set(member.disabled_tool_families or [])
            | (OPT_IN_TOOL_FAMILIES - switched_on))


def set_member_tool_family(
    room_uuid: UUID, user_uuid: UUID, family: str, on: bool
) -> ChatroomMember:
    """Switch one tool family on or off for this participant in this room.
    Applies from its next turn. Raises LookupError when that user is not a
    member of that room. The caller checks that `family` is one the panel
    offers; this stores whatever it is given. An opt-in family is recorded
    in `enabled_tool_families` (on is the exception), any other family in
    `disabled_tool_families` (off is the exception)."""
    member = get_member_persona_row(room_uuid, user_uuid)
    if member is None:
        raise LookupError(f"user {user_uuid} is not a member of room {room_uuid}")
    if family in OPT_IN_TOOL_FAMILIES:
        families = set(member.enabled_tool_families or [])
        (families.add if on else families.discard)(family)
        # A new list, so SQLAlchemy sees the change to an ARRAY column.
        member.enabled_tool_families = sorted(families)
    else:
        families = set(member.disabled_tool_families or [])
        (families.discard if on else families.add)(family)
        member.disabled_tool_families = sorted(families)
    db.session.commit()
    return member


def get_chat_message_by_uuid(message_uuid: UUID) -> dict[str, Any] | None:
    """One message as {id, uuid, room_uuid, sender_uuid, kind, text, meta},
    or None."""
    m = db.session.query(ChatMessage).filter_by(uuid=message_uuid).first()
    if m is None:
        return None
    return {"id": m.id, "uuid": str(m.uuid), "room_uuid": str(m.room_uuid),
            "sender_uuid": str(m.sender_uuid), "kind": m.kind, "text": m.text,
            "meta": m.meta or {}}


# The answer modes a room's assistant can run (ChatroomMember.answer_mode).
ANSWER_MODES: tuple[str, ...] = ("loop", "plan", "both")
# The kind of the plan mode's answer in a Both turn: shown beside the loop's
# reply it names in meta["alternative_of"], never part of the conversation.
ALTERNATIVE_KIND = "alternative"
ANSWER_PREFERENCE_CHOICES: tuple[str, ...] = ("loop", "plan", "tie", "both_bad")


def member_answer_mode(room_uuid: UUID, user_uuid: UUID) -> str:
    """How this participant answers in this room; "loop" when it is not a
    member or the stored value is not a known mode."""
    member = get_member_persona_row(room_uuid, user_uuid)
    mode = getattr(member, "answer_mode", None) if member is not None else None
    return mode if mode in ANSWER_MODES else "loop"


def set_member_answer_mode(room_uuid: UUID, user_uuid: UUID, mode: str) -> ChatroomMember:
    """Store this participant's answer mode in this room, from its next turn.
    Raises LookupError when that user is not a member of that room, and
    ValueError for a mode not in ANSWER_MODES."""
    if mode not in ANSWER_MODES:
        raise ValueError(f"unknown answer mode {mode!r}")
    member = get_member_persona_row(room_uuid, user_uuid)
    if member is None:
        raise LookupError(f"user {user_uuid} is not a member of room {room_uuid}")
    member.answer_mode = mode
    db.session.commit()
    return member


def record_answer_preference(
    *, room_uuid: UUID, loop_message_uuid: UUID, plan_message_uuid: UUID,
    loop_run_uuid: UUID | None, plan_run_uuid: UUID | None,
    shown_first: str, choice: str,
) -> "AnswerPreference":
    """Append the operator's choice for one A/B pair. Raises ValueError for a
    choice or shown_first outside the allowed values."""
    from db.models import AnswerPreference

    if choice not in ANSWER_PREFERENCE_CHOICES:
        raise ValueError(f"unknown choice {choice!r}")
    if shown_first not in ("loop", "plan"):
        raise ValueError(f"unknown shown_first {shown_first!r}")
    row = AnswerPreference(
        room_uuid=room_uuid, loop_message_uuid=loop_message_uuid,
        plan_message_uuid=plan_message_uuid, loop_run_uuid=loop_run_uuid,
        plan_run_uuid=plan_run_uuid, shown_first=shown_first, choice=choice)
    db.session.add(row)
    db.session.commit()
    return row


def latest_answer_preferences(loop_message_uuids: list[UUID]) -> dict[str, str]:
    """{loop message uuid: its newest choice} for the pairs that have one."""
    from db.models import AnswerPreference

    if not loop_message_uuids:
        return {}
    rows = (db.session.query(AnswerPreference)
            .filter(AnswerPreference.loop_message_uuid.in_(loop_message_uuids))
            .order_by(AnswerPreference.id.asc()).all())
    return {str(r.loop_message_uuid): r.choice for r in rows}


def answer_preference_tally(room_uuid: UUID) -> dict[str, int]:
    """How the room's pairs were judged: each pair counted once, by its
    newest choice."""
    from db.models import AnswerPreference

    rows = (db.session.query(AnswerPreference)
            .filter(AnswerPreference.room_uuid == room_uuid)
            .order_by(AnswerPreference.id.asc()).all())
    newest = {r.loop_message_uuid: r.choice for r in rows}
    tally = {c: 0 for c in ANSWER_PREFERENCE_CHOICES}
    for choice in newest.values():
        tally[choice] += 1
    return tally


def edit_chat_message(message_id: int, text: str) -> ChatMessage:
    """Replace a message's text (direct-room message editing). Re-detects
    content_type and NOTIFYs with the row's kind + streaming:false + the new
    text, so open tabs update the bubble in place via the existing streaming
    upsert path — no new SSE machinery. Raises LookupError if the row is gone,
    ValueError on a non-"message" kind or a row still streaming."""
    msg = db.session.get(ChatMessage, message_id)
    if msg is None:
        raise LookupError(f"chat message {message_id} not found")
    if msg.kind != "message":
        raise ValueError("only kind='message' rows are editable")
    if msg.streaming:
        raise ValueError("cannot edit a message that is still streaming")
    msg.text = text
    msg.content_type = detect_content_type(text)
    db.session.flush()
    _chat_notify(
        room_uuid=msg.room_uuid,
        message_id=msg.id,
        event="edit",
        kind=msg.kind,
        streaming=False,
        text=text,
    )
    db.session.commit()
    return msg


def delete_chat_message(message_id: int) -> list[int]:
    """Delete a message row (direct-room message deletion) and NOTIFY so open
    tabs drop the bubble live. Reuses the deleted_progress_ids mechanism — the
    client removes DOM nodes by id regardless of kind — with message_id=0
    marking a pure deletion (no new message), so background rooms don't count
    it as unread. Every kind is deletable (the operator owns a direct room's
    whole transcript — notices and thinking rows included); only a row still
    streaming is refused (its writer is still updating it by id).

    A reply goes together with its reasoning: deleting a kind="message" row
    also deletes the thinking row directly before it from the same sender —
    the reasoning that turn streamed before answering (chat/streaming.py
    writes the two back to back). Deleting the thinking row alone leaves the
    reply. Returns the deleted ids, oldest first. Raises LookupError if the
    row is gone, ValueError while streaming."""
    msg = db.session.get(ChatMessage, message_id)
    if msg is None:
        raise LookupError(f"chat message {message_id} not found")
    if msg.streaming:
        raise ValueError("cannot delete a message that is still streaming")
    rows = [msg]
    if msg.kind == "message":
        prev = (
            db.session.query(ChatMessage)
            .filter(ChatMessage.room_uuid == msg.room_uuid,
                    ChatMessage.id < msg.id)
            .order_by(ChatMessage.id.desc())
            .first()
        )
        if (prev is not None and prev.kind == "thinking"
                and prev.sender_uuid == msg.sender_uuid and not prev.streaming):
            rows.insert(0, prev)
    room_uuid = msg.room_uuid
    ids = [r.id for r in rows]
    for r in rows:
        db.session.delete(r)
    db.session.flush()
    _chat_notify(
        room_uuid=room_uuid,
        message_id=0,
        event="delete",
        deleted_progress_ids=ids,
    )
    db.session.commit()
    return ids


def delete_room_messages_from(room_uuid: UUID, from_id: int) -> list[int]:
    """Delete every message in the room with id >= from_id (the retry rewind:
    the retried turn replaces everything the conversation produced after its
    anchor) and NOTIFY once with all deleted ids so open tabs drop the bubbles
    live. Returns the deleted ids (possibly empty). Raises ValueError if any
    row in range is still streaming — its writer is still updating it by id,
    so a rewind must wait for the reply to settle or be stopped."""
    rows = (
        db.session.query(ChatMessage)
        .filter(ChatMessage.room_uuid == room_uuid, ChatMessage.id >= from_id)
        .order_by(ChatMessage.id.asc())
        .all()
    )
    if not rows:
        return []
    if any(r.streaming for r in rows):
        raise ValueError("cannot rewind while a reply is still streaming")
    ids = [r.id for r in rows]
    for r in rows:
        db.session.delete(r)
    db.session.flush()
    _chat_notify(
        room_uuid=room_uuid, message_id=0, event="delete", deleted_progress_ids=ids
    )
    db.session.commit()
    return ids


class ChatTreeError(ValueError):
    """A chat folder/room tree payload failed structural validation (bad uuid,
    dangling/cyclic folder ref, unknown room folderId, missing/unknown room).
    Callers turn this into a 4xx rather than a 500."""


class ChatTreeConflict(Exception):
    """The chat tree changed since the caller hydrated (stale base_version on
    save). Callers map this to HTTP 409 so the client re-hydrates instead of
    clobbering another writer's changes."""


def _to_uuid(value: Any) -> UUID | None:
    """Parse to a UUID (normalizing case/format) or None. Lets callers key
    dedup/reference checks on the normalized value (mirrors db.cron._to_uuid;
    duplicated here to avoid a db.chat <-> db.cron import cycle)."""
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def create_chatroom_folder(name: str, parent_uuid: UUID | None = None) -> ChatroomFolder:
    """Create a left-panel folder. New folders are appended after existing
    siblings under the same parent (position = current sibling count)."""
    sibling_count = db.session.execute(
        sa.select(sa.func.count()).select_from(ChatroomFolder)
        .where(ChatroomFolder.parent_uuid.is_(parent_uuid) if parent_uuid is None
               else ChatroomFolder.parent_uuid == parent_uuid)
    ).scalar() or 0
    folder = ChatroomFolder(name=name, parent_uuid=parent_uuid, position=int(sibling_count))
    db.session.add(folder)
    db.session.commit()
    return folder


def list_chatroom_folders() -> list[dict[str, Any]]:
    """All folders as {id, name, parentId}, ordered by (position, id)."""
    folders = db.session.execute(
        sa.select(ChatroomFolder).order_by(ChatroomFolder.position, ChatroomFolder.id)
    ).scalars().all()
    return [
        {
            "id": str(f.uuid),
            "name": f.name,
            "parentId": str(f.parent_uuid) if f.parent_uuid else None,
        }
        for f in folders
    ]


def chat_tree_version() -> str:
    """Opaque version token over the user-managed tree fields only (folder:
    uuid/name/parentId/position; room: uuid/folderId/position). Volatile fields
    (a room's message count / last id) are excluded, so a new message never
    invalidates an open page — only a structural edit by another writer does.
    The page hydrates with this token and echoes it on PUT (409 if stale)."""
    folders = db.session.execute(
        sa.select(ChatroomFolder).order_by(ChatroomFolder.uuid)
    ).scalars().all()
    rooms = db.session.execute(
        sa.select(Chatroom).order_by(Chatroom.uuid)
    ).scalars().all()
    payload = [
        [[str(f.uuid), f.name,
          str(f.parent_uuid) if f.parent_uuid else None, f.position]
         for f in folders],
        [[str(r.uuid),
          str(r.folder_uuid) if r.folder_uuid else None, r.position]
         for r in rooms],
    ]
    blob = json.dumps(payload, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def chat_load_tree() -> dict[str, Any]:
    """The whole left-panel tree: folders, rooms (with member_count/last id +
    folderId, reusing list_chatrooms), and the version token."""
    return {
        "folders": list_chatroom_folders(),
        "rooms": list_chatrooms(),
        "version": chat_tree_version(),
    }


def validate_chat_tree(
    folders: list[dict[str, Any]], rooms: list[dict[str, Any]]
) -> None:
    """Structural integrity check for an incoming chat tree, run before any DB
    write (mirrors validate_cron_tree). Rejects bad uuids, duplicate/dangling/
    cyclic folder refs, a room folderId that names no folder in the payload, and
    a room uuid that collides with a folder id (a node is identified globally by
    uuid). Does NOT touch the DB; raises ChatTreeError on the first problem."""
    if not isinstance(folders, list):
        raise ChatTreeError(f"'folders' must be a list, got {type(folders).__name__}")
    if not isinstance(rooms, list):
        raise ChatTreeError(f"'rooms' must be a list, got {type(rooms).__name__}")
    parent_of: dict[UUID, UUID | None] = {}
    for f in folders:
        if not isinstance(f, dict):
            raise ChatTreeError(f"folder entry must be an object, got {type(f).__name__}")
        fid = _to_uuid(f.get("id"))
        if fid is None:
            raise ChatTreeError(f"folder id is not a uuid: {f.get('id')!r}")
        if fid in parent_of:
            raise ChatTreeError(f"duplicate folder id: {fid}")
        if not isinstance(f.get("name", ""), str):
            raise ChatTreeError(f"folder {fid} name must be a string")
        pid_raw = f.get("parentId")
        if pid_raw is None:
            pid: UUID | None = None
        else:
            pid = _to_uuid(pid_raw)
            if pid is None:
                raise ChatTreeError(f"folder {fid} parentId is not a uuid: {pid_raw!r}")
        parent_of[fid] = pid
    for fid, pid in parent_of.items():
        if pid is not None and pid not in parent_of:
            raise ChatTreeError(f"folder {fid} references missing parent {pid}")
    # Acyclic: walking parents from any folder must terminate at a root.
    for start in parent_of:
        seen: set[UUID] = set()
        cur = parent_of[start]
        while cur is not None:
            if cur == start or cur in seen:
                raise ChatTreeError(f"folder cycle detected involving {start}")
            seen.add(cur)
            cur = parent_of.get(cur)
    room_uuids: set[UUID] = set()
    for r in rooms:
        if not isinstance(r, dict):
            raise ChatTreeError(f"room entry must be an object, got {type(r).__name__}")
        ru = _to_uuid(r.get("uuid"))
        if ru is None:
            raise ChatTreeError(f"room uuid is not a uuid: {r.get('uuid')!r}")
        if ru in room_uuids:
            raise ChatTreeError(f"duplicate room uuid: {ru}")
        if ru in parent_of:
            raise ChatTreeError(f"room uuid {ru} collides with a folder id")
        room_uuids.add(ru)
        fld_raw = r.get("folderId")
        if fld_raw is not None:
            fld = _to_uuid(fld_raw)
            if fld is None:
                raise ChatTreeError(f"room {ru} folderId is not a uuid: {fld_raw!r}")
            if fld not in parent_of:
                raise ChatTreeError(f"room {ru} references missing folder {fld}")


def chat_save_tree(
    folders: list[dict[str, Any]], rooms: list[dict[str, Any]],
    *, base_version: str | None = None,
) -> None:
    """Update the left-panel tree's existing rows: folder names, and folder +
    room placement and order (list order becomes `position`). A room's name,
    membership and messages are never touched here.

    Per notes/ui-tree-persistence.md this save NEVER creates and NEVER deletes:
    a payload that omits an existing folder or room, or names one the DB
    doesn't have, is a ChatTreeError — absence means a bug, not an
    instruction. That matters most for rooms, whose messages cascade with
    them. Creation is create_chatroom_folder / create_chatroom; deletion is
    delete_chatroom_folder / delete_chatroom.

    base_version, when given, is the chat_tree_version() the caller hydrated
    with: a stale token raises ChatTreeConflict (HTTP 409 upstream) — checked
    before structural validation so a concurrent edit surfaces as 409, not 400.
    Validates structure next (raises ChatTreeError before any mutation)."""
    if base_version is not None and base_version != chat_tree_version():
        raise ChatTreeConflict("chat tree changed since it was loaded")
    validate_chat_tree(folders, rooms)
    existing_f = {
        f.uuid: f for f in db.session.execute(sa.select(ChatroomFolder)).scalars().all()
    }
    existing_r = {
        r.uuid: r for r in db.session.execute(sa.select(Chatroom)).scalars().all()
    }
    incoming_f = {UUID(f["id"]) for f in folders}
    incoming_r = {UUID(r["uuid"]) for r in rooms}
    for label, incoming, existing in (("folder", incoming_f, existing_f),
                                      ("room", incoming_r, existing_r)):
        missing = set(existing) - incoming
        if missing:
            raise ChatTreeError(
                f"chat tree save omitted {len(missing)} existing {label}(s) — "
                f"refusing (the tree save never deletes)"
            )
        unknown = incoming - set(existing)
        if unknown:
            raise ChatTreeError(
                f"chat tree save references {len(unknown)} unknown {label}(s) — "
                f"refusing (the tree save never creates)"
            )
    for i, f in enumerate(folders):
        row = existing_f[UUID(f["id"])]
        row.name = f.get("name", "")
        row.parent_uuid = UUID(f["parentId"]) if f.get("parentId") else None
        row.position = i
    # Rooms: only placement + order (never name/membership/messages).
    for i, r in enumerate(rooms):
        row = existing_r[UUID(r["uuid"])]
        row.folder_uuid = UUID(r["folderId"]) if r.get("folderId") else None
        row.position = i
    db.session.commit()


def _descendant_chatroom_folder_uuids(folder_uuid: UUID) -> list[UUID]:
    """`folder_uuid` plus every folder nested under it (any depth). Cycle-guarded
    via a visited set so a malformed parent loop can't spin forever."""
    children: dict[UUID | None, list[UUID]] = defaultdict(list)
    for f in db.session.execute(sa.select(ChatroomFolder)).scalars().all():
        children[f.parent_uuid].append(f.uuid)
    result: list[UUID] = []
    seen: set[UUID] = set()
    stack = [folder_uuid]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        result.append(cur)
        stack.extend(children.get(cur, []))
    return result


def chatroom_folder_delete_preview(folder_uuid: UUID) -> dict[str, Any]:
    """Authoritative rollup for the delete-confirm dialog: the folder's name and
    the total chatrooms + messages that a recursive delete would remove (across
    all nested subfolders). Raises LookupError if the folder is gone."""
    folder = db.session.execute(
        sa.select(ChatroomFolder).where(ChatroomFolder.uuid == folder_uuid)
    ).scalar_one_or_none()
    if folder is None:
        raise LookupError(f"chatroom folder {folder_uuid} not found")
    folder_uuids = _descendant_chatroom_folder_uuids(folder_uuid)
    room_uuids = db.session.execute(
        sa.select(Chatroom.uuid).where(Chatroom.folder_uuid.in_(folder_uuids))
    ).scalars().all()
    message_count = 0
    if room_uuids:
        message_count = int(db.session.execute(
            sa.select(sa.func.count()).select_from(ChatMessage)
            .where(ChatMessage.room_uuid.in_(room_uuids))
        ).scalar() or 0)
    from db.bridges import bridge_room_blockers
    blockers = bridge_room_blockers(list(room_uuids))
    return {
        "folder_name": folder.name,
        "room_count": len(room_uuids),
        "message_count": message_count,
        # Chat bridges bound to rooms in this subtree block the delete: the
        # RESTRICT key refuses it, this makes the refusal visible first.
        "bindings": blockers,
        "binding_count": len(blockers),
        "can_delete": not blockers,
    }


def delete_chatroom_folder(folder_uuid: UUID) -> None:
    """Recursively delete a folder: every nested subfolder, every chatroom in
    that subtree, and (via the chatroom row's ON DELETE CASCADE) those rooms'
    messages, members, and workspace-shell state. Raises LookupError if the
    folder is gone. This is the destructive op the type-to-confirm dialog
    guards — chat_save_tree never deletes rooms."""
    folder = db.session.execute(
        sa.select(ChatroomFolder).where(ChatroomFolder.uuid == folder_uuid)
    ).scalar_one_or_none()
    if folder is None:
        raise LookupError(f"chatroom folder {folder_uuid} not found")
    folder_uuids = _descendant_chatroom_folder_uuids(folder_uuid)
    rooms = db.session.execute(
        sa.select(Chatroom).where(Chatroom.folder_uuid.in_(folder_uuids))
    ).scalars().all()
    for room in rooms:
        db.session.delete(room)  # cascades messages + members + workspace_shell_state
    db.session.execute(
        sa.delete(ChatroomFolder).where(ChatroomFolder.uuid.in_(folder_uuids))
    )
    db.session.commit()


def chatroom_delete_preview(room_uuid: UUID) -> dict[str, Any]:
    """Rollup for a single-room delete-confirm dialog: the room's name and how
    many messages it holds. Raises LookupError if the room is gone."""
    room = get_chatroom(room_uuid)
    if room is None:
        raise LookupError(f"chatroom {room_uuid} not found")
    message_count = int(db.session.execute(
        sa.select(sa.func.count()).select_from(ChatMessage)
        .where(ChatMessage.room_uuid == room_uuid)
    ).scalar() or 0)
    from db.bridges import bridge_room_blockers
    blockers = bridge_room_blockers([room_uuid])
    return {"room_name": room.name, "message_count": message_count,
            "bindings": blockers, "binding_count": len(blockers), "can_delete": not blockers}


def list_chatrooms() -> list[dict[str, Any]]:
    """Rooms for the left panel, ordered by saved position (then id), each with
    member count, last-message id, and its folder placement (folderId, null =
    top level)."""
    rooms = (
        db.session.query(Chatroom)
        .order_by(Chatroom.position.asc(), Chatroom.id.asc())
        .all()
    )
    member_counts = dict(
        db.session.query(ChatroomMember.room_uuid, sa.func.count())
        .group_by(ChatroomMember.room_uuid)
        .all()
    )
    last_ids = dict(
        db.session.query(ChatMessage.room_uuid, sa.func.max(ChatMessage.id))
        .group_by(ChatMessage.room_uuid)
        .all()
    )
    return [
        {
            "uuid": str(r.uuid),
            "name": r.name,
            "member_count": int(member_counts.get(r.uuid, 0)),
            "last_message_id": int(last_ids.get(r.uuid) or 0),
            "folderId": str(r.folder_uuid) if r.folder_uuid else None,
            "room_type": r.room_type,
            # Direct rooms only: lets the client know whether the room has a
            # model without an extra fetch (drives the auto-open of Settings).
            "model_uuid": str(r.model_uuid) if r.model_uuid else None,
        }
        for r in rooms
    ]


def list_chatroom_details() -> list[dict[str, Any]]:
    """Per-room stats for the folder-contents table: the room's agent member
    names (non-human members), its message count, and its last-message time.
    Fetched lazily on folder selection (kept out of list_chatrooms so the
    frequently re-fetched tree load stays light). One query per aggregate."""
    agents_by_room: dict[UUID, list[str]] = defaultdict(list)
    for room_uuid, name in (
        db.session.query(ChatroomMember.room_uuid, ChatUser.name)
        .join(ChatUser, ChatUser.uuid == ChatroomMember.user_uuid)
        .filter(ChatUser.user_type != "human")
        .order_by(ChatroomMember.room_uuid, ChatUser.name.asc(), ChatUser.id.asc())
        .all()
    ):
        agents_by_room[room_uuid].append(name)
    message_counts = dict(
        db.session.query(ChatMessage.room_uuid, sa.func.count(ChatMessage.id))
        .group_by(ChatMessage.room_uuid)
        .all()
    )
    last_at = dict(
        db.session.query(ChatMessage.room_uuid, sa.func.max(ChatMessage.created_at))
        .group_by(ChatMessage.room_uuid)
        .all()
    )
    rooms = db.session.query(Chatroom).all()
    return [
        {
            "uuid": str(r.uuid),
            "agents": agents_by_room.get(r.uuid, []),
            "message_count": int(message_counts.get(r.uuid, 0)),
            "last_message_at": (
                last_at[r.uuid].strftime("%Y-%m-%d %H:%M")
                if last_at.get(r.uuid) is not None
                else None
            ),
        }
        for r in rooms
    ]


def list_room_messages(
    room_uuid: UUID, after_id: int = 0, through_id: int | None = None,
) -> list[dict[str, Any]]:
    """Messages in a room with id > after_id (and id <= through_id, when
    given — one page of room_message_pages), oldest first, sender resolved.
    Each row also carries the latest user feedback rating ("upvote" /
    "downvote" / None) so a reload restores the button state in the UI."""
    query = db.session.query(ChatMessage).filter(
        ChatMessage.room_uuid == room_uuid, ChatMessage.id > after_id)
    if through_id is not None:
        query = query.filter(ChatMessage.id <= through_id)
    rows = query.order_by(ChatMessage.id.asc()).all()
    sender_uuids = {r.sender_uuid for r in rows}
    users: dict[UUID, ChatUser] = {}
    if sender_uuids:
        users = {
            u.uuid: u
            for u in db.session.query(ChatUser)
            .filter(ChatUser.uuid.in_(sender_uuids))
            .all()
        }
    # Latest rating per message uuid. Iterate oldest→newest so dict assignment
    # leaves the most recent rating per message at the end.
    latest_feedback: dict[UUID, str] = {}
    msg_uuids = [r.uuid for r in rows]
    if msg_uuids:
        for muuid, rating in (
            db.session.query(FeedbackEvent.message_uuid, FeedbackEvent.rating)
            .filter(FeedbackEvent.message_uuid.in_(msg_uuids))
            .order_by(FeedbackEvent.id.asc())
            .all()
        ):
            latest_feedback[muuid] = rating
    # The current A/B choice of each Both-mode pair, on its alternative row,
    # so a reload shows the pair as judged.
    pair_of: list[UUID] = []
    for r in rows:
        if r.kind == ALTERNATIVE_KIND and (r.meta or {}).get("alternative_of"):
            try:
                pair_of.append(UUID(str(r.meta["alternative_of"])))
            except ValueError:
                pass
    preferences = latest_answer_preferences(pair_of)
    # Live write-intent state for proposal messages (meta.write_intent set), so a
    # card reflects a confirm/reject performed on /assistant. One batched lookup.
    intent_state: dict[str, str] = {}
    # A completed write's result may carry a `link` to what it created (e.g. a
    # reminder's /cron?id=... job); surfaced as meta.result_link so the card can
    # link to it on reload, not just right after the click.
    intent_result_link: dict[str, str] = {}
    wanted: list[UUID] = []
    for r in rows:
        wid = (r.meta or {}).get("write_intent")
        if wid:
            try:
                wanted.append(UUID(str(wid)))
            except ValueError:
                pass
    if wanted:
        for iu, st, res in (
            db.session.query(AssistantWriteIntent.uuid, AssistantWriteIntent.state,
                             AssistantWriteIntent.result)
            .filter(AssistantWriteIntent.uuid.in_(wanted))
            .all()
        ):
            intent_state[str(iu)] = st
            link = res.get("link") if isinstance(res, dict) else None
            if link:
                intent_result_link[str(iu)] = link
    out: list[dict[str, Any]] = []
    for r in rows:
        sender = users.get(r.sender_uuid)
        meta = dict(r.meta or {})
        wid = meta.get("write_intent")
        if wid and str(wid) in intent_state:
            meta["intent_state"] = intent_state[str(wid)]
        if wid and str(wid) in intent_result_link:
            meta["result_link"] = intent_result_link[str(wid)]
        if r.kind == ALTERNATIVE_KIND:
            meta["preference"] = preferences.get(str(meta.get("alternative_of")))
        out.append(
            {
                "id": r.id,
                "uuid": str(r.uuid),
                "sender_uuid": str(r.sender_uuid),
                "sender_name": sender.name if sender else "(unknown)",
                "sender_type": sender.user_type if sender else "agent",
                "text": r.text,
                "content_type": r.content_type,
                "kind": r.kind,
                "streaming": r.streaming,
                "timestamp": r.created_at.strftime("%Y-%m-%d %H:%M"),
                # The same instant, unrounded and with its timezone: `timestamp`
                # is display text, while a client counting a working bubble's
                # elapsed time needs to subtract this from its own clock.
                "created_at": r.created_at.isoformat(),
                "feedback": latest_feedback.get(r.uuid),
                "meta": meta,
            }
        )
    return out


def detect_content_type(text: str) -> str:
    """Classify a message body: "json" if it parses as JSON, else "markdown".
    Used for human-posted messages; the chat agent declares its own type."""
    try:
        json.loads(text)
    except (ValueError, TypeError):
        return "markdown"
    return "json"


def _chat_event_payload(
    *,
    room_uuid: UUID,
    message_id: int,
    event: str,
    deleted_progress_ids: list[int] | None = None,
    kind: str | None = None,
    streaming: bool | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    """Build the chat_events NOTIFY payload dict.

    `event` classifies what happened: 'insert' (a NEW row), 'update' (a
    streaming row's text grew in place), 'edit' (an operator rewrote a settled
    row), or 'delete' (rows removed, message_id=0). `kind` is the row's kind
    ('message', 'thinking', 'debug-*', …) whenever a row is involved. Together
    they let the browser count unread rooms precisely: only an 'insert' of
    kind 'message' is a new real message — token-batch updates reuse one
    message_id and diagnostic rows aren't messages.

    A plain insert carries no streaming keys — the browser fetches rows after
    its cursor (unchanged legacy path). A streaming insert/update additionally
    carries {streaming, text?} so the browser can upsert that one bubble in
    place. `text` is inlined only when it fits under CHAT_NOTIFY_MAX_TEXT
    (Postgres caps NOTIFY at ~8000 bytes); past that it is omitted and the
    browser refetches the row by id (signalled by `text` absent while
    `streaming` is present).

    The size check measures the JSON-ENCODED form, not the raw string:
    json.dumps escapes each non-ASCII char to a 6-byte \\uXXXX sequence, so
    unicode-heavy text (box-drawing art) can be 2x its UTF-8 size on the wire.
    Checking raw bytes here once crashed the agent supervisor mid-stream with
    'payload string too long'."""
    payload: dict[str, Any] = {
        "room_uuid": str(room_uuid),
        "message_id": message_id,
        "event": event,
        "deleted_progress_ids": deleted_progress_ids or [],
    }
    if kind is not None:
        payload["kind"] = kind
    if streaming is not None:
        payload["streaming"] = streaming
        if text is not None and len(json.dumps(text)) <= CHAT_NOTIFY_MAX_TEXT:
            payload["text"] = text
    return payload


def set_message_request_summary(message_uuid: UUID, summary_markdown: str) -> bool:
    """Attach the description of an over-long message to the message itself.

    The assistant shortens a huge paste before it reaches any prompt and pays
    for one model call to describe what it dropped. That description has to
    outlive the turn: three long pastes followed by "retry" leaves the model
    reading three shortened messages in `conversation_history_xml` and nothing
    at all about what was cut from them. Storing it on the message means every
    later turn gets it back from the history read it already does, with no
    extra query and no dependence on the run that produced it.

    Additive: `meta` is reassigned rather than mutated in place so SQLAlchemy
    sees the change, and no other key is touched. No NOTIFY — this changes
    nothing a chat client renders. Returns False when the message is gone.
    """
    row = (
        db.session.query(ChatMessage)
        .filter(ChatMessage.uuid == message_uuid)
        .one_or_none()
    )
    if row is None:
        return False
    row.meta = {**(row.meta or {}),
                "request_summary_markdown": summary_markdown}
    db.session.add(row)
    db.session.commit()
    return True


def _chat_notify(**kwargs: Any) -> None:
    """Emit one chat_events NOTIFY (must run inside the writing transaction)."""
    db.session.execute(
        sa.text("SELECT pg_notify(:channel, :payload)"),
        {
            "channel": CHAT_NOTIFY_CHANNEL,
            "payload": json.dumps(_chat_event_payload(**kwargs)),
        },
    )


def post_chat_message(
    room_uuid: UUID,
    sender_uuid: UUID,
    text: str,
    content_type: str = "markdown",
    kind: str = "message",
    streaming: bool = False,
    meta: dict | None = None,
) -> ChatMessage:
    """Insert a message and NOTIFY the chat channel in the same transaction, so
    every connected SSE stream is pushed the new message id on commit.

    `kind` tags the message's role ("message" by default; e.g. "thinking",
    "debug-router", or "progress" for diagnostic / in-flight-status output).

    `streaming=True` marks a row whose `text` will grow in place via
    update_chat_message (token-by-token); the NOTIFY then carries the streaming
    flag + kind so browsers create the bubble in upsert mode.

    `meta` carries an optional structured attachment (e.g. write-proposal card
    data with write_intent, capability, step_link); defaults to {}.

    When `kind` is a *terminal* agent output (`"message"` or `"notice"` — a
    real reply or an operational notice such as "the model server is down"),
    the same transaction also deletes the sender's own `kind="progress"` rows
    in this room — so progress bubbles vanish the moment the agent actually
    replies or gives up. The deleted ids are carried in the NOTIFY payload
    (`deleted_progress_ids`) so open browsers can drop the corresponding DOM
    nodes live."""
    msg = ChatMessage(
        room_uuid=room_uuid,
        sender_uuid=sender_uuid,
        text=text,
        content_type=content_type,
        kind=kind,
        streaming=streaming,
        meta=meta or {},
    )
    db.session.add(msg)
    db.session.flush()  # assign msg.id for the notify payload

    deleted_progress_ids: list[int] = []
    if kind in _TERMINAL_KINDS:
        result = db.session.execute(
            sa.text(
                "DELETE FROM chat_message "
                "WHERE room_uuid = :r AND sender_uuid = :s AND kind = 'progress' "
                "RETURNING id"
            ),
            {"r": room_uuid, "s": sender_uuid},
        )
        deleted_progress_ids = [row[0] for row in result]

    _chat_notify(
        room_uuid=room_uuid,
        message_id=msg.id,
        event="insert",
        deleted_progress_ids=deleted_progress_ids,
        kind=kind,
        streaming=streaming if streaming else None,
        text=text if streaming else None,
    )
    db.session.commit()
    return msg


def update_chat_message(
    message_id: int, text: str, *, streaming: bool
) -> None:
    """Replace a row's `text` (and `streaming` flag) and NOTIFY in one
    transaction — the in-place update used while streaming a reply. The NOTIFY
    carries the row's kind + the new text (or a refetch signal when too long)
    so browsers update that bubble live. No-op if the row is gone."""
    msg = db.session.get(ChatMessage, message_id)
    if msg is None:
        return
    msg.text = text
    msg.streaming = streaming
    db.session.flush()
    _chat_notify(
        room_uuid=msg.room_uuid,
        message_id=msg.id,
        event="update",
        kind=msg.kind,
        streaming=streaming,
        text=text,
    )
    db.session.commit()


def set_chat_message_generation(message_id: int, stats: dict[str, Any]) -> None:
    """Attach a settled reply's generation stats (chat/generation_stats.py)
    as meta["generation"], leaving other meta keys alone, and NOTIFY so open
    tabs refetch the row and show its tok/s badge. The NOTIFY is a streaming
    'update' with no text — the browser's signal to fetch the row by id. No-op
    if the row is gone."""
    msg = db.session.get(ChatMessage, message_id)
    if msg is None:
        return
    msg.meta = {**(msg.meta or {}), "generation": stats}
    db.session.flush()
    _chat_notify(
        room_uuid=msg.room_uuid,
        message_id=msg.id,
        event="update",
        kind=msg.kind,
        streaming=msg.streaming,
    )
    db.session.commit()


def settle_streaming_rows(room_uuid: UUID, sender_uuid: UUID) -> list[int]:
    """Flip every row `sender_uuid` still has streaming in the room to
    settled, NOTIFYing each so open tabs drop the cursor. The Stop button's
    recovery path: when no worker is going to close a turn (it died, or the
    item was still queued), the API settles the room itself. Returns the
    ids touched, oldest first."""
    rows = (
        db.session.query(ChatMessage)
        .filter(ChatMessage.room_uuid == room_uuid,
                ChatMessage.sender_uuid == sender_uuid,
                ChatMessage.streaming.is_(True))
        .order_by(ChatMessage.id.asc())
        .all()
    )
    ids: list[int] = []
    for msg in rows:
        msg.streaming = False
        db.session.flush()
        _chat_notify(
            room_uuid=msg.room_uuid, message_id=msg.id, event="update",
            kind=msg.kind, streaming=False, text=msg.text,
        )
        ids.append(msg.id)
    db.session.commit()
    return ids


#: Rows per page of a room's history. The chat opens a room on its newest page
#: alone: rendering a long room whole (thousands of rows of markdown) is what
#: made opening it slow, not fetching it.
CHAT_PAGE_SIZE: int = 50


def room_message_pages(
    room_uuid: UUID, page_size: int = CHAT_PAGE_SIZE,
) -> list[dict[str, Any]]:
    """A room's rows split into pages, oldest page first, numbered from 1.

    Pages are cut back from the newest row, so the newest page is always full
    and the oldest holds the remainder — a room opens on a full page of recent
    conversation, never on a stub of three rows. Each page is {page,
    first_id, last_id, first_at, last_at, count}; a page's rows are
    list_room_messages(after_id=first_id - 1, through_id=last_id). Every kind
    counts (the log renders every kind). Reads ids and times only, never
    text."""
    rows = (
        db.session.query(ChatMessage.id, ChatMessage.created_at)
        .filter(ChatMessage.room_uuid == room_uuid)
        .order_by(ChatMessage.id.asc())
        .all()
    )
    pages: list[dict[str, Any]] = []
    end = len(rows)
    while end > 0:
        start = max(0, end - page_size)
        chunk = rows[start:end]
        pages.append({
            "first_id": chunk[0][0],
            "last_id": chunk[-1][0],
            "first_at": chunk[0][1].isoformat(),
            "last_at": chunk[-1][1].isoformat(),
            "count": len(chunk),
        })
        end = start
    pages.reverse()
    for number, page in enumerate(pages, start=1):
        page["page"] = number
    return pages


def get_room_message(room_uuid: UUID, message_id: int) -> dict[str, Any] | None:
    """One message row (same dict shape as list_room_messages), or None if it
    isn't in this room. Used by the browser to refetch a streamed row whose
    text was too large to inline in the NOTIFY payload."""
    rows = list_room_messages(room_uuid, after_id=message_id - 1)
    for r in rows:
        if r["id"] == message_id:
            return r
    return None


def human_wrote_after(room_uuid: UUID, message_id: int) -> bool:
    """Whether a human posted a `message` in the room after row `message_id`."""
    return db.session.query(
        db.session.query(ChatMessage.id)
        .join(ChatUser, ChatUser.uuid == ChatMessage.sender_uuid)
        .filter(ChatMessage.room_uuid == room_uuid,
                ChatMessage.id > message_id,
                ChatMessage.kind == "message",
                ChatUser.user_type == "human")
        .exists()
    ).scalar()


def post_progress(room_uuid: UUID, sender_uuid: UUID, text: str) -> ChatMessage:
    """Append a kind='progress' status row for an agent's in-flight work.
    Delivered live via the chat NOTIFY channel. Cleared automatically when
    the same sender next posts a kind='message' reply in the same room
    (see post_chat_message)."""
    return post_chat_message(room_uuid, sender_uuid, text, kind="progress")


def progress_started_at(room_uuid: UUID, sender_uuid: UUID) -> datetime | None:
    """When the sender's live working bubble in this room started — its
    created_at, which upsert_progress(restart=True) resets at the start of
    each turn — or None when it has none. The turn's start as the operator
    saw it: the moment they sent, before the responder spawned or the model
    loaded."""
    row = (
        db.session.query(ChatMessage.created_at)
        .filter(
            ChatMessage.room_uuid == room_uuid,
            ChatMessage.sender_uuid == sender_uuid,
            ChatMessage.kind == "progress",
        )
        .order_by(ChatMessage.id.desc())
        .first()
    )
    return row[0] if row else None


def upsert_progress(
    room_uuid: UUID,
    sender_uuid: UUID,
    text: str,
    *,
    meta: dict | None = None,
    restart: bool = False,
) -> ChatMessage:
    """Rewrite the sender's live status row in this room, inserting one if it
    has none.

    A multi-step turn produces a stream of status; one row per update buries
    the conversation under the agent's own bookkeeping. So a sender keeps
    exactly ONE progress row per room: this rewrites its text and NOTIFYs an
    `update`, which browsers apply to that bubble in place rather than
    appending a message. Any older progress rows (a re-post that raced a reap)
    are deleted in the same transaction and ride along in the notify, so open
    browsers drop their nodes too.

    Like every progress row it is reaped when the sender posts its real reply
    (see post_chat_message), so a finished turn leaves the answer, not the
    bookkeeping.

    `meta` is merged into the row's own (the run behind the bubble, so the chat
    client can send a click on it to /assistant while the turn still works).

    `restart` says this is the *start* of a turn rather than an update within
    one, and resets `created_at`. The row survives a run that died without
    replying, and the caller reuses it precisely so a room never shows two
    working bubbles — but its age is what the client counts "Worked for" from,
    so a reused row must start its clock over instead of reporting the dead
    run's hours."""
    rows = (
        db.session.query(ChatMessage)
        .filter(
            ChatMessage.room_uuid == room_uuid,
            ChatMessage.sender_uuid == sender_uuid,
            ChatMessage.kind == "progress",
        )
        .order_by(ChatMessage.id.desc())
        .all()
    )
    if not rows:
        return post_chat_message(room_uuid, sender_uuid, text, kind="progress",
                                 meta=meta)
    live, stale = rows[0], rows[1:]
    deleted_ids = [m.id for m in stale]
    for m in stale:
        db.session.delete(m)
    live.text = text
    if meta:
        live.meta = {**(live.meta or {}), **meta}
    if restart:
        live.created_at = datetime.now(UTC)
    db.session.add(live)
    db.session.flush()
    _chat_notify(
        room_uuid=room_uuid,
        message_id=live.id,
        event="update",
        deleted_progress_ids=deleted_ids,
        kind="progress",
        # Not a streaming row, but the notify's {streaming, text} pair is what
        # makes a browser update one bubble in place instead of fetching rows
        # after its cursor — and an updated row is never after the cursor.
        streaming=False,
        text=text,
    )
    db.session.commit()
    return live


def get_workspace_shell_state(room_uuid: UUID) -> "WorkspaceShellState | None":
    """The persisted workspace-shell state for a room, or None if the room has run nothing yet."""
    return db.session.get(WorkspaceShellState, room_uuid)


def set_workspace_shell_state(room_uuid: UUID, cwd: str, env: dict[str, str]) -> None:
    """Upsert a room's workspace-shell state (working directory + baseline env)."""
    row = db.session.get(WorkspaceShellState, room_uuid)
    if row is None:
        db.session.add(WorkspaceShellState(room_uuid=room_uuid, cwd=cwd, env=env))
    else:
        row.cwd = cwd
        row.env = env
    db.session.commit()


def seed_chat_defaults() -> None:
    """Idempotent chat seed: exactly one human user, an agent chat_user per
    agent_config entry, and — only if there are no rooms yet — a starter
    'general' room so /chat isn't empty on first load.

    The human is named "user", not the person's own name: the name is a
    display label that rides every transcript into the model, and the
    identity behind it belongs in the profile blocks instead."""
    from agents.config import agent_config

    human = get_human_user()
    if human is None:
        human = ChatUser(name="user", user_type="human")
        db.session.add(human)
        db.session.flush()

    existing = {
        u.uuid: u for u in db.session.query(ChatUser).all()
    }
    for name, entry in agent_config.items():
        u = existing.get(entry["uuid"])
        if u is None:
            db.session.add(
                ChatUser(uuid=entry["uuid"], name=name, user_type="agent")
            )
        elif u.name != name:
            # Agent was renamed in agent_config (e.g. edit_document → edit_document_v1);
            # keep the chat_user row's display name in step so /chat doesn't show the
            # stale identifier.
            u.name = name
    # The cron event sender: a plain agent-type chat_user with a fixed uuid,
    # deliberately NOT in agent_config so the supervisor never runs it. It only
    # authors event lines in the cron room.
    if existing.get(CRON_SYSTEM_UUID) is None:
        db.session.add(
            ChatUser(uuid=CRON_SYSTEM_UUID, name=CRON_SYSTEM_NAME, user_type="agent")
        )
    db.session.commit()

    if db.session.query(Chatroom).count() == 0:
        agent_uuids = [entry["uuid"] for entry in agent_config.values()]
        room = create_chatroom("general", human.uuid, agent_uuids[:2])
        post_chat_message(room.uuid, human.uuid, "Channel created.")

    # Dedicated, fixed-uuid "cron" room for cron events. Idempotent on its uuid
    # so it's created once and survives even when other rooms already exist.
    if db.session.query(Chatroom).filter_by(uuid=CRON_ROOM_UUID).count() == 0:
        room = Chatroom(uuid=CRON_ROOM_UUID, name="cron", created_by=human.uuid)
        db.session.add(room)
        db.session.flush()
        db.session.add(ChatroomMember(room_uuid=CRON_ROOM_UUID, user_uuid=human.uuid))
        db.session.add(ChatroomMember(room_uuid=CRON_ROOM_UUID, user_uuid=CRON_SYSTEM_UUID))
        db.session.commit()
        post_chat_message(CRON_ROOM_UUID, CRON_SYSTEM_UUID, "Cron event channel initialized.")


def post_cron_event(text: str) -> ChatMessage | None:
    """Post a one-line cron event to the dedicated cron chatroom, authored by the
    cron system sender. This is what the scheduler/firing path will call once it
    exists — e.g. a start line, an "X fired" line per fire, or an error line:

        post_cron_event('▶ fired "Backup" (command) · 2026-06-06 10:00 UTC')
        post_cron_event('✖ "Backup" failed: exit 1')

    No-op (returns None) if the cron room hasn't been seeded yet."""
    if db.session.query(Chatroom).filter_by(uuid=CRON_ROOM_UUID).count() == 0:
        return None
    return post_chat_message(CRON_ROOM_UUID, CRON_SYSTEM_UUID, text)
