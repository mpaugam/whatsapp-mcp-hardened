"""Server-side guards: read-only, allow-list, daily cap, journal (guards.py, send_journal.py)."""

import json
from datetime import datetime, timedelta, timezone

import pytest

import guards
import main
import whatsapp
from send_journal import SendJournal

ALLOWED = "15145551234"
GROUP = "120363000000000001@g.us"
SECRET_TEXT = "the secret text that must never be journaled"


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


@pytest.fixture
def bridge(monkeypatch):
    """Record bridge calls; every call succeeds and returns a message ID."""
    calls = []

    def fake_post(url, json=None, headers=None, **kwargs):
        calls.append((url.rsplit("/", 1)[-1], json))
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint == "react":
            return FakeResponse({"ok": True})
        return FakeResponse({"success": True, "message": "done", "id": f"SENT{len(calls)}"})

    monkeypatch.setattr(whatsapp.requests, "post", fake_post)
    monkeypatch.setattr(whatsapp, "_resolve_lid_to_phone", lambda jid: "15145551234@s.whatsapp.net")
    return calls


@pytest.fixture
def policy(tmp_path):
    def make(**env):
        base = {
            "WHATSAPP_MCP_ALLOWED_RECIPIENTS": f"{ALLOWED},{GROUP}",
            "WHATSAPP_MCP_AUDIT_LOG": str(tmp_path / "audit" / "sends.jsonl"),
            "WHATSAPP_MCP_ALLOWED_MEDIA_DIRS": str(tmp_path / "outbox"),
        }
        base.update(env)
        p = guards.load_policy(base)
        guards.set_policy(p)
        return p

    yield make
    guards.set_policy(None)


def journal_entries(p):
    if not p.journal.path.exists():
        return []
    return [json.loads(line) for line in p.journal.path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("15145551234", "15145551234"),
        ("+1 (514) 555-1234", "15145551234"),
        ("0015145551234", "15145551234"),
        ("15145551234@s.whatsapp.net", "15145551234"),
        ("15145551234:7@s.whatsapp.net", "15145551234"),
        ("120363000000000001@G.US", "120363000000000001@g.us"),
    ],
)
def test_normalize_recipient(raw, expected):
    assert guards.normalize_recipient(raw) == expected


def test_lid_is_resolved_to_phone(bridge):
    assert guards.normalize_recipient("98765@lid") == "15145551234"


def test_defaults_are_fail_closed():
    p = guards.load_policy({})
    assert not p.read_only
    assert not p.allow_all_recipients
    assert p.allowed_recipients == frozenset()
    assert p.daily_send_limit == guards.DEFAULT_DAILY_SEND_LIMIT
    with pytest.raises(guards.PolicyError):
        guards.check_recipient(p, ALLOWED)


def test_star_allows_everyone():
    p = guards.load_policy({"WHATSAPP_MCP_ALLOWED_RECIPIENTS": "*"})
    guards.check_recipient(p, "4479000000000")


def test_invalid_limit_is_rejected():
    with pytest.raises(ValueError):
        guards.load_policy({"WHATSAPP_MCP_DAILY_SEND_LIMIT": "lots"})


def test_send_to_allowed_recipient_is_journaled_without_text(bridge, policy):
    p = policy()
    result = main.send_message(ALLOWED, SECRET_TEXT)
    assert result == {"success": True, "message": "done", "message_id": "SENT1"}
    assert bridge[0][0] == "send"
    entries = journal_entries(p)
    assert len(entries) == 1
    assert entries[0]["tool"] == "send_message"
    assert entries[0]["recipient"] == ALLOWED
    assert entries[0]["ok"] is True
    assert entries[0]["message_id"] == "SENT1"
    assert SECRET_TEXT not in p.journal.path.read_text(encoding="utf-8")


def test_send_to_unknown_recipient_is_blocked_and_journaled(bridge, policy):
    p = policy()
    result = main.send_message("4479000000000", SECRET_TEXT)
    assert result["success"] is False
    assert result["blocked"] is True
    assert "ALLOWED_RECIPIENTS" in result["message"]
    assert bridge == []
    entries = journal_entries(p)
    assert entries[0]["blocked"] is True and entries[0]["ok"] is False
    assert SECRET_TEXT not in p.journal.path.read_text(encoding="utf-8")


def test_lid_form_of_allowed_contact_passes(bridge, policy):
    policy()
    assert main.send_message("98765@lid", "hi")["success"] is True


def test_read_only_blocks_every_write(bridge, policy):
    policy(WHATSAPP_MCP_READ_ONLY="1")
    results = [
        main.send_message(ALLOWED, "hi"),
        main.send_reaction(ALLOWED + "@s.whatsapp.net", "MSG", "👍"),
        main.edit_message(ALLOWED + "@s.whatsapp.net", "MSG", "fixed"),
        main.revoke_message(ALLOWED + "@s.whatsapp.net", "MSG"),
        main.mark_messages_read(["MSG"], ALLOWED + "@s.whatsapp.net"),
    ]
    for r in results:
        assert r["success"] is False and r["blocked"] is True
        assert "read-only" in r["message"]
    assert bridge == []


def test_daily_cap(bridge, policy):
    p = policy(WHATSAPP_MCP_DAILY_SEND_LIMIT="2")
    assert main.send_message(ALLOWED, "1")["success"]
    assert main.send_reaction(GROUP, "MSG", "👍", sender_jid=ALLOWED + "@s.whatsapp.net")["success"]
    third = main.send_message(ALLOWED, "3")
    assert third["blocked"] is True and "daily limit" in third["message"]
    assert len(bridge) == 2
    # Blocked attempts do not count toward the cap.
    assert p.journal.successes_today() == 2


def test_cap_counts_only_today():
    now = datetime(2026, 12, 12, 23, 59, tzinfo=timezone(timedelta(hours=-5)))
    clock = {"t": now}
    journal = SendJournal(None, now=lambda: clock["t"])
    journal.record("send_message", ALLOWED, True)
    assert journal.successes_today() == 1
    clock["t"] = now + timedelta(minutes=2)
    assert journal.successes_today() == 0


def test_unwritable_journal_blocks_sends(bridge, policy, tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    policy(WHATSAPP_MCP_AUDIT_LOG=str(blocker / "sends.jsonl"))
    result = main.send_message(ALLOWED, "hi")
    assert result["blocked"] is True and "not writable" in result["message"]
    assert bridge == []


def test_send_file_must_come_from_allowed_dir(bridge, policy, tmp_path):
    policy()
    outbox = tmp_path / "outbox"
    outbox.mkdir()
    good = outbox / "photo.jpg"
    good.write_bytes(b"jpg")
    outside = tmp_path / "secret.txt"
    outside.write_text("nope")

    blocked = main.send_file(ALLOWED, str(outside))
    assert blocked["blocked"] is True
    traversal = main.send_file(ALLOWED, str(outbox / ".." / "secret.txt"))
    assert traversal["blocked"] is True
    assert bridge == []

    ok = main.send_file(ALLOWED, str(good), caption="look")
    assert ok["success"] is True
    assert bridge[0][1]["media_path"] == str(good.resolve())


def test_edit_and_revoke_reach_their_endpoints(bridge, policy):
    p = policy()
    chat = ALLOWED + "@s.whatsapp.net"
    assert main.edit_message(chat, "MSG1", "fixed")["success"]
    assert main.revoke_message(chat, "MSG1")["success"]
    assert [c[0] for c in bridge] == ["edit", "revoke"]
    assert bridge[0][1] == {"chat_jid": chat, "message_id": "MSG1", "message": "fixed"}
    entries = journal_entries(p)
    assert [e["tool"] for e in entries] == ["edit_message", "revoke_message"]
    assert all(e["target_id"] == "MSG1" for e in entries)
    assert "fixed" not in p.journal.path.read_text(encoding="utf-8")


def test_edit_to_group_outside_allow_list_is_blocked(bridge, policy):
    policy()
    r = main.edit_message("120363999999999999@g.us", "MSG1", "fixed")
    assert r["blocked"] is True
    assert bridge == []


def test_mark_read_follows_the_allow_list(bridge, policy):
    policy()
    r = main.mark_messages_read(["MSG"], ALLOWED + "@s.whatsapp.net")
    assert bridge[0][0] == "mark-read"
    assert r["success"] is True
    r = main.mark_messages_read(["MSG"], "4479000000000@s.whatsapp.net")
    assert r["blocked"] is True and len(bridge) == 1


def test_request_history_is_not_a_write(bridge, policy):
    policy(WHATSAPP_MCP_READ_ONLY="1")
    r = main.request_history(ALLOWED + "@s.whatsapp.net", count=5000)
    assert r["success"] is True
    assert bridge[0] == ("history", {"chat_jid": ALLOWED + "@s.whatsapp.net", "count": 500})


def test_bridge_error_is_journaled_as_failure(monkeypatch, policy):
    p = policy()
    monkeypatch.setattr(
        whatsapp.requests, "post", lambda *a, **k: FakeResponse({"success": False, "message": "boom"}, status=409)
    )
    r = main.edit_message(ALLOWED + "@s.whatsapp.net", "OLD", "late")
    assert r["success"] is False and "blocked" not in r
    entry = journal_entries(p)[0]
    assert entry["ok"] is False and entry["reason"] == "boom"


@pytest.mark.parametrize(
    ("func", "args"),
    [
        (whatsapp.send_message, (ALLOWED, "hi")),
        (whatsapp.send_reaction, (ALLOWED + "@s.whatsapp.net", "MSG", "👍")),
        (whatsapp.mark_messages_read, (["MSG"], ALLOWED + "@s.whatsapp.net")),
        (whatsapp.download_media, ("MSG", ALLOWED + "@s.whatsapp.net")),
        (whatsapp.edit_message, (ALLOWED + "@s.whatsapp.net", "MSG", "x")),
        (whatsapp.revoke_message, (ALLOWED + "@s.whatsapp.net", "MSG")),
        (whatsapp.request_history, (ALLOWED + "@s.whatsapp.net",)),
    ],
)
def test_every_bridge_call_has_a_timeout(monkeypatch, func, args):
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["timeout"] = timeout
        return FakeResponse({"success": True, "ok": True, "message": "", "path": "/x"})

    monkeypatch.setattr(whatsapp.requests, "post", fake_post)
    func(*args)
    assert seen["timeout"] == whatsapp.BRIDGE_TIMEOUT_SECONDS


# --- "contacts" mode: saved address-book contacts + this account ----------------------------

SAVED = "15145550001"
PUSH_ONLY = "15145550002"  # a stranger who only set a WhatsApp display name
SELF = "15145550009"


@pytest.fixture
def whatsmeow_db(tmp_path, monkeypatch):
    import sqlite3

    path = tmp_path / "whatsapp.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE whatsmeow_contacts (our_jid TEXT, their_jid TEXT, first_name TEXT, full_name TEXT,"
        " push_name TEXT, business_name TEXT, redacted_phone TEXT)"
    )
    conn.execute("CREATE TABLE whatsmeow_device (jid TEXT, lid TEXT)")
    own = f"{SELF}:26@s.whatsapp.net"
    conn.executemany(
        "INSERT INTO whatsmeow_contacts VALUES (?, ?, ?, ?, ?, ?, NULL)",
        [
            (own, f"{SAVED}@s.whatsapp.net", "Ann", "Ann Example", "annie", None),
            (own, f"{PUSH_ONLY}@s.whatsapp.net", None, None, "totally a friend", None),
        ],
    )
    conn.execute("INSERT INTO whatsmeow_device VALUES (?, ?)", (own, "999@lid"))
    conn.commit()
    conn.close()
    monkeypatch.setattr(whatsapp, "WHATSMEOW_DB_PATH", str(path))
    return path


def test_contacts_keyword_parsed(policy, whatsmeow_db):
    p = policy(WHATSAPP_MCP_ALLOWED_RECIPIENTS=f"Contacts,{GROUP}")
    assert p.allow_saved_contacts and not p.allow_all_recipients
    assert p.allowed_recipients == frozenset({GROUP})


def test_contacts_mode_allows_saved_contact_and_self(bridge, policy, whatsmeow_db):
    policy(WHATSAPP_MCP_ALLOWED_RECIPIENTS="contacts")
    assert main.send_message("+1 514 555 0001", "hi")["success"] is True
    assert main.send_message(f"{SELF}@s.whatsapp.net", "note to self")["success"] is True


def test_contacts_mode_blocks_strangers_push_names_and_groups(bridge, policy, whatsmeow_db):
    policy(WHATSAPP_MCP_ALLOWED_RECIPIENTS="contacts")
    for target in ("15145559999", PUSH_ONLY, GROUP, "not-a-number"):
        r = main.send_message(target, "hi")
        assert r["success"] is False and r["blocked"] is True, target
        assert "saved contacts" in r["message"]
    assert bridge == []


def test_contacts_mode_resolves_lid(bridge, policy, whatsmeow_db, monkeypatch):
    policy(WHATSAPP_MCP_ALLOWED_RECIPIENTS="contacts")
    monkeypatch.setattr(whatsapp, "_resolve_lid_to_phone", lambda jid: f"{SAVED}@s.whatsapp.net")
    assert main.send_message("123456789012345@lid", "hi")["success"] is True


def test_contacts_mode_plus_listed_group(bridge, policy, whatsmeow_db):
    policy(WHATSAPP_MCP_ALLOWED_RECIPIENTS=f"contacts,{GROUP}")
    assert main.send_message(GROUP, "hi all")["success"] is True
    assert main.send_message(SAVED, "hi")["success"] is True


def test_contacts_mode_fails_closed_without_store(bridge, policy, tmp_path, monkeypatch):
    policy(WHATSAPP_MCP_ALLOWED_RECIPIENTS="contacts")
    monkeypatch.setattr(whatsapp, "WHATSMEOW_DB_PATH", str(tmp_path / "missing.db"))
    assert main.send_message(SAVED, "hi")["blocked"] is True
    assert bridge == []


def test_contacts_mode_still_respects_read_only(bridge, policy, whatsmeow_db):
    policy(WHATSAPP_MCP_ALLOWED_RECIPIENTS="contacts", WHATSAPP_MCP_READ_ONLY="1")
    assert main.send_message(SAVED, "hi")["blocked"] is True
