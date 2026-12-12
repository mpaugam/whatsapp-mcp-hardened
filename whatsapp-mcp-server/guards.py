"""Safety policy for every action that leaves the machine.

The server combines private data, text written by strangers (messages) and
the ability to act (send, edit, delete): the "lethal trifecta" for prompt
injection. Approval prompts in the MCP client are the first line; these
server-side guards hold even if a write is approved by mistake.

Environment (all optional):

``WHATSAPP_MCP_READ_ONLY``           ``1`` blocks every write, read receipts included.
``WHATSAPP_MCP_ALLOWED_RECIPIENTS``  comma-separated phone numbers (international,
                                     no ``+``) and group JIDs (``...@g.us``) that
                                     writes may target. **Empty means nobody**;
                                     ``*`` allows everyone; ``contacts`` allows
                                     every contact saved in the phone's address
                                     book, plus this account itself (looked up at
                                     each write, so a new contact counts at once).
                                     Groups always need their JID listed.
``WHATSAPP_MCP_ALLOWED_MEDIA_DIRS``  folders files may be sent from (comma or
                                     ``os.pathsep`` separated). Defaults to
                                     ``WHATSAPP_MEDIA_ROOTS``, the bridge's own list.
``WHATSAPP_MCP_DAILY_SEND_LIMIT``    successful writes per local day (default 30,
                                     ``0`` = no cap).
``WHATSAPP_MCP_AUDIT_LOG``           JSONL journal of writes (see send_journal.py).

Adapted from Kmo187/whatsapp-mcp ``guards.py`` (MIT), made fail-closed.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import whatsapp
from send_journal import JournalError, SendJournal

DEFAULT_DAILY_SEND_LIMIT = 30
CONTACTS_KEYWORD = "contacts"
_DEFAULT_MEDIA_ROOT = os.path.join("~", ".local", "share", "whatsapp-mcp", "outbox")
_PHONE_PUNCTUATION = re.compile(r"[\s+\-().]")
_TRUE = {"1", "true", "yes", "on"}


class PolicyError(Exception):
    """An action was blocked by the operator's safety settings."""


@dataclass(frozen=True)
class Policy:
    read_only: bool = False
    allow_all_recipients: bool = False
    allow_saved_contacts: bool = False
    allowed_recipients: frozenset[str] = frozenset()
    allowed_media_dirs: tuple[Path, ...] = ()
    daily_send_limit: int = DEFAULT_DAILY_SEND_LIMIT
    journal: SendJournal = field(default_factory=lambda: SendJournal(None), compare=False)


def _split(value: str | None) -> list[str]:
    parts = re.split(r"[," + re.escape(os.pathsep) + r"]", value or "")
    return [p.strip() for p in parts if p.strip()]


def normalize_recipient(recipient: str) -> str:
    """Canonical form: digits for a person, ``user@server`` for anything else.

    ``+1 (514) 555-1234``, ``0015145551234``, ``15145551234@s.whatsapp.net`` and
    ``15145551234:7@s.whatsapp.net`` all become ``15145551234``. A ``@lid``
    identifier is mapped to the phone number when the LID map knows it.
    """
    r = (recipient or "").strip()
    if "@" in r:
        user, _, server = r.partition("@")
        user = user.split(":")[0].split(".")[0]
        server = server.lower()
        if server == "lid":
            phone = whatsapp._resolve_lid_to_phone(f"{user}@lid")
            if phone:
                return phone.split("@")[0]
        if server == "s.whatsapp.net":
            return user
        return f"{user}@{server}"
    digits = _PHONE_PUNCTUATION.sub("", r)
    return digits.removeprefix("00")


def load_policy(env: Mapping[str, str] = os.environ) -> Policy:
    raw_recipients = _split(env.get("WHATSAPP_MCP_ALLOWED_RECIPIENTS", "").replace(os.pathsep, ","))
    media = env.get("WHATSAPP_MCP_ALLOWED_MEDIA_DIRS") or env.get("WHATSAPP_MEDIA_ROOTS") or _DEFAULT_MEDIA_ROOT
    limit_raw = (env.get("WHATSAPP_MCP_DAILY_SEND_LIMIT") or "").strip()
    try:
        limit = int(limit_raw) if limit_raw else DEFAULT_DAILY_SEND_LIMIT
    except ValueError:
        raise ValueError(f"Invalid WHATSAPP_MCP_DAILY_SEND_LIMIT={limit_raw!r}; must be an integer") from None
    if limit < 0:
        raise ValueError("WHATSAPP_MCP_DAILY_SEND_LIMIT must be >= 0")
    return Policy(
        read_only=(env.get("WHATSAPP_MCP_READ_ONLY") or "").strip().lower() in _TRUE,
        allow_all_recipients="*" in raw_recipients,
        allow_saved_contacts=CONTACTS_KEYWORD in (r.lower() for r in raw_recipients),
        allowed_recipients=frozenset(
            normalize_recipient(r) for r in raw_recipients if r != "*" and r.lower() != CONTACTS_KEYWORD
        ),
        allowed_media_dirs=tuple(Path(d).expanduser().resolve() for d in _split(media)),
        daily_send_limit=limit,
        journal=SendJournal((env.get("WHATSAPP_MCP_AUDIT_LOG") or "").strip() or None),
    )


_policy: Policy | None = None


def get_policy() -> Policy:
    global _policy
    if _policy is None:
        _policy = load_policy()
    return _policy


def set_policy(policy: Policy | None) -> None:
    """Replace the active policy (tests); None reloads from the environment."""
    global _policy
    _policy = policy


def check_not_read_only(policy: Policy) -> None:
    if policy.read_only:
        raise PolicyError("Blocked: the WhatsApp MCP server is in read-only mode (WHATSAPP_MCP_READ_ONLY=1).")


def is_saved_contact_or_self(normalized: str) -> bool:
    """True if a normalized phone number is saved in the address book, or is this account.

    "Saved" means WhatsApp synced a name from the phone's address book
    (``full_name`` or ``first_name``); a ``push_name`` alone is what a stranger
    chose for themselves and does not count. Groups and anything that is not a
    bare number never match. Any error means False (fail closed).
    """
    if not normalized.isdecimal():
        return False
    conn = None
    try:
        uri = Path(whatsapp.WHATSMEOW_DB_PATH).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        row = conn.execute(
            "SELECT 1 FROM whatsmeow_contacts WHERE their_jid = ? "
            "AND (COALESCE(full_name, '') <> '' OR COALESCE(first_name, '') <> '') LIMIT 1",
            (f"{normalized}@s.whatsapp.net",),
        ).fetchone()
        if row:
            return True
        own = conn.execute("SELECT jid FROM whatsmeow_device").fetchall()
        return any(jid and jid.split("@")[0].split(":")[0].split(".")[0] == normalized for (jid,) in own)
    except (sqlite3.Error, OSError, ValueError):
        return False
    finally:
        if conn is not None:
            conn.close()


def check_recipient(policy: Policy, recipient: str) -> None:
    if not recipient or not recipient.strip():
        raise PolicyError("Recipient must be provided.")
    if policy.allow_all_recipients:
        return
    normalized = normalize_recipient(recipient)
    if normalized in policy.allowed_recipients:
        return
    if policy.allow_saved_contacts and is_saved_contact_or_self(normalized):
        return
    raise PolicyError(
        f"Blocked: {recipient} is not an allowed recipient (WHATSAPP_MCP_ALLOWED_RECIPIENTS"
        + (": saved contacts and listed groups only" if policy.allow_saved_contacts else "")
        + "). Only the operator can add a recipient, on the server. Do not retry with another identifier."
    )


def check_media_path(policy: Policy, media_path: str) -> str:
    """Validate a file to send and return its resolved absolute path."""
    if not media_path:
        raise PolicyError("Media path must be provided.")
    path = Path(media_path).expanduser()
    if not path.is_absolute():
        raise PolicyError(f"Media path must be absolute: {media_path}")
    resolved = path.resolve()
    if not any(resolved.is_relative_to(d) for d in policy.allowed_media_dirs):
        raise PolicyError(
            "Blocked: files can only be sent from " + ", ".join(str(d) for d in policy.allowed_media_dirs) + "."
        )
    if not resolved.is_file():
        raise PolicyError(f"Media file not found: {media_path}")
    return str(resolved)


def guarded_write(
    tool: str,
    recipient: str,
    action: Callable[[], tuple[bool, str]],
    *,
    target_id: str | None = None,
    pre_checks: Callable[[Policy], None] | None = None,
) -> dict[str, Any]:
    """Run one outbound action through read-only, allow-list, quota and journal.

    ``action`` performs the bridge call and returns ``(success, message)``; the
    ID of a sent message is picked up from ``whatsapp.take_last_sent_id()``.
    """
    policy = get_policy()
    journal = policy.journal
    with journal.lock:
        try:
            check_not_read_only(policy)
            check_recipient(policy, recipient)
            if pre_checks:
                pre_checks(policy)
            journal.ensure_writable()
            if policy.daily_send_limit and journal.successes_today() >= policy.daily_send_limit:
                raise PolicyError(
                    f"Blocked: daily limit of {policy.daily_send_limit} WhatsApp actions reached "
                    "(WHATSAPP_MCP_DAILY_SEND_LIMIT). It resets at midnight."
                )
        except (PolicyError, JournalError) as exc:
            try:
                journal.record(tool, recipient, False, target_id=target_id, blocked=True, reason=str(exc))
            except JournalError:
                pass
            return {"success": False, "blocked": True, "message": str(exc)}

        whatsapp.take_last_sent_id()  # clear anything stale
        success, message = action()
        sent_id = whatsapp.take_last_sent_id()
        result: dict[str, Any] = {"success": success, "message": message}
        if sent_id:
            result["message_id"] = sent_id
        try:
            journal.record(
                tool, recipient, success, message_id=sent_id, target_id=target_id, reason=None if success else message
            )
        except JournalError as exc:
            result["warning"] = f"Action done, but not journaled: {exc}"
        return result


def guarded_mark_read(chat_jid: str) -> dict[str, Any] | None:
    """Read receipts are visible to the sender: same read-only switch and allow-list as a write.

    Not counted against the daily cap (no message leaves) and not journaled.
    """
    policy = get_policy()
    try:
        check_not_read_only(policy)
        check_recipient(policy, chat_jid)
    except PolicyError as exc:
        return {"success": False, "blocked": True, "message": str(exc)}
    return None
