"""Journal of outbound actions and the daily cap.

Every write attempt (send, file, voice note, reaction, edit, revoke),
allowed or blocked, appends one JSON line to ``WHATSAPP_MCP_AUDIT_LOG``:

    {"ts": "2026-12-12T21:04:05-05:00", "tool": "send_message",
     "recipient": "15145551234", "ok": true, "message_id": "3EB0..."}

The text of the message is never written. Blocked attempts carry
``"blocked": true`` and the reason: a refused send to an unknown recipient is
exactly what a prompt injection looks like, so it is worth keeping.

The daily cap (``WHATSAPP_MCP_DAILY_SEND_LIMIT``) counts successful actions
since local midnight (the container's ``TZ``). Without a journal file the
count is kept in memory and resets on restart. If a journal file is
configured but cannot be written, writes are refused: no journal, no send.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path


class JournalError(Exception):
    """The journal cannot be written; writes must not proceed."""


class SendJournal:
    def __init__(self, path: str | os.PathLike[str] | None, now: Callable[[], datetime] | None = None):
        self.path = Path(path) if path else None
        self._now = now or (lambda: datetime.now().astimezone())
        self._lock = threading.Lock()
        # In-memory fallback: (date, count) of successful actions.
        self._memory_day = ""
        self._memory_count = 0

    def _today(self) -> str:
        return self._now().date().isoformat()

    def ensure_writable(self) -> None:
        """Raise JournalError unless the journal file can be appended to."""
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8"):
                pass
        except OSError as exc:
            raise JournalError(f"send journal {self.path} is not writable: {exc.strerror or exc}") from None

    def successes_today(self) -> int:
        today = self._today()
        if self.path is None:
            return self._memory_count if self._memory_day == today else 0
        count = 0
        try:
            with open(self.path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if entry.get("ok") and str(entry.get("ts", "")).startswith(today):
                        count += 1
        except FileNotFoundError:
            return 0
        return count

    def record(
        self,
        tool: str,
        recipient: str,
        ok: bool,
        *,
        message_id: str | None = None,
        target_id: str | None = None,
        blocked: bool = False,
        reason: str | None = None,
    ) -> None:
        entry: dict[str, object] = {
            "ts": self._now().isoformat(timespec="seconds"),
            "tool": tool,
            "recipient": recipient,
            "ok": bool(ok),
        }
        if message_id:
            entry["message_id"] = message_id
        if target_id:
            entry["target_id"] = target_id
        if blocked:
            entry["blocked"] = True
        if reason:
            entry["reason"] = reason[:300]
        if ok and self.path is None:
            today = self._today()
            if self._memory_day != today:
                self._memory_day, self._memory_count = today, 0
            self._memory_count += 1
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as exc:
            raise JournalError(f"send journal {self.path} is not writable: {exc.strerror or exc}") from None

    @property
    def lock(self) -> threading.Lock:
        return self._lock
