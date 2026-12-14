"""Carrier for ``text_to_speech(instructions=...)``.

Hermes' ``text_to_speech`` tool accepts an ``instructions`` argument (a
natural-language delivery direction) but only forwards it to the *built-in*
OpenAI backend — a plugin ``TTSProvider.synthesize()`` never sees it. MiMo's
whole style-control story depends on that field, so the plugin captures it in a
``tool_request`` middleware and hands it to the very next synthesis.

Two slots, consumed in order:

1. a **thread-local** value, because Hermes dispatches a tool call and the
   provider's ``synthesize()`` on the same worker thread in the common path;
2. a bounded ``session_id -> (text, monotonic)`` map, because the streaming
   voice path may synthesize on other threads.

Both are single-use (`take` clears) so one instruction can never leak into an
unrelated later synthesis. Every operation is fail-open.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Callable

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 600.0
MAX_SESSIONS = 64
MAX_INSTRUCTION_CHARS = 500


class EmotionSlot:
    """Single-use hand-off of a style instruction to the next synthesis."""

    def __init__(self, *, ttl: float = DEFAULT_TTL_SECONDS,
                 clock: Callable[[], float] | None = None,
                 max_sessions: int = MAX_SESSIONS):
        self._local = threading.local()
        self._lock = threading.Lock()
        self._sessions: "OrderedDict[str, tuple[str, float]]" = OrderedDict()
        self._ttl = float(ttl)
        self._clock = clock or time.monotonic
        self._max_sessions = max(1, int(max_sessions))

    # -- writes ------------------------------------------------------------
    def put(self, session_id: str | None, text: str, *, ttl: float | None = None) -> None:
        """Remember a direction for the next synthesis of this thread/session.

        ``ttl`` overrides the slot's default lifetime for this entry only.
        """

        try:
            value = str(text or "").strip()
            if not value:
                return
            value = value[:MAX_INSTRUCTION_CHARS]
            lifetime = float(ttl) if ttl is not None else self._ttl
            self._local.value = value
            self._local.session_id = str(session_id or "")
            self._local.expires_at = float(self._clock()) + lifetime
            key = str(session_id or "")
            if not key:
                return
            with self._lock:
                self._sessions[key] = (value, float(self._clock()), lifetime)
                self._sessions.move_to_end(key)
                while len(self._sessions) > self._max_sessions:
                    self._sessions.popitem(last=False)
        except Exception:  # noqa: BLE001 - never break a tool call
            logger.debug("EmotionSlot.put failed", exc_info=True)

    # -- reads -------------------------------------------------------------
    def take(self, session_id: str | None = None) -> str:
        """Consume and return the pending direction (``""`` when none)."""

        try:
            thread_value = getattr(self._local, "value", "")
            thread_session = getattr(self._local, "session_id", "")
            expires_at = float(getattr(self._local, "expires_at", 0.0) or 0.0)
            if expires_at and self._clock() > expires_at:
                thread_value = ""
            thread_match = bool(thread_value) and (
                not session_id or not thread_session or thread_session == str(session_id)
            )
            session_value = self._consume_session(session_id)
            if thread_match:
                self._local.value = ""
                self._local.session_id = ""
                self._local.expires_at = 0.0
                # A thread match also invalidates the session entry it came from.
                if thread_session:
                    with self._lock:
                        self._sessions.pop(thread_session, None)
                return str(thread_value)
            return session_value
        except Exception:  # noqa: BLE001
            logger.debug("EmotionSlot.take failed", exc_info=True)
            return ""

    def peek(self, session_id: str | None = None) -> str:
        try:
            expires_at = float(getattr(self._local, "expires_at", 0.0) or 0.0)
            if getattr(self._local, "value", "") and (
                    not expires_at or self._clock() <= expires_at):
                return str(self._local.value)
            key = str(session_id or "")
            if not key:
                return ""
            with self._lock:
                entry = self._sessions.get(key)
            if not entry:
                return ""
            value, stamp, lifetime = entry
            if self._clock() - stamp > lifetime:
                with self._lock:
                    self._sessions.pop(key, None)
                return ""
            return value
        except Exception:  # noqa: BLE001
            return ""

    def clear(self, session_id: str | None = None) -> None:
        try:
            self._local.value = ""
            self._local.session_id = ""
            self._local.expires_at = 0.0
            with self._lock:
                if session_id:
                    self._sessions.pop(str(session_id), None)
                else:
                    self._sessions.clear()
        except Exception:  # noqa: BLE001
            logger.debug("EmotionSlot.clear failed", exc_info=True)

    # -- internals ---------------------------------------------------------
    def _consume_session(self, session_id: str | None) -> str:
        """Pop the newest unexpired session entry (specific key, else most recent)."""

        now = float(self._clock())
        with self._lock:
            if session_id:
                entry = self._sessions.pop(str(session_id), None)
                if entry and now - entry[1] <= entry[2]:
                    return entry[0]
                return ""
            while self._sessions:
                key, (value, stamp, lifetime) = self._sessions.popitem(last=True)
                if now - stamp <= lifetime:
                    return value
            return ""

    def pending(self) -> dict:
        """Diagnostics for ``/mimo status`` (no synthesis side effects).

        Also fail-open: ``/mimo status`` must render even if the clock or a stored
        entry is unreadable.
        """

        try:
            now = float(self._clock())
            with self._lock:
                sessions = {
                    key: len(value)
                    for key, (value, stamp, lifetime) in self._sessions.items()
                    if now - stamp <= lifetime
                }
            expires_at = float(getattr(self._local, "expires_at", 0.0) or 0.0)
            thread_pending = bool(getattr(self._local, "value", "")) and (
                not expires_at or now <= expires_at
            )
            return {"thread": thread_pending, "sessions": sessions}
        except Exception:  # noqa: BLE001
            logger.debug("EmotionSlot.pending failed", exc_info=True)
            return {"thread": False, "sessions": {}}


# One process-wide slot: the middleware and the provider must agree on it.
SLOT = EmotionSlot()
