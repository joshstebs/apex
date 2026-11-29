"""Atomic, cumulative per-call usage accounting.

Every billable provider operation is recorded here as it happens, not inferred at
settlement. Settlement previously estimated TTS cost from call DURATION alone, which is
why a call that spoke far more than average could bill more than was ever reserved.

The accounting is cumulative and monotonic per call:

  tts_chars        characters actually sent to the TTS provider
  llm_tokens       tokens actually sent + received
  stt_seconds      seconds of audio actually billed for speech-to-text
  ops              count of other billable operations (telephony legs, requests)

Each record is an atomic increment in Redis, so concurrent webhook turns for the same call
cannot lose an update. A retry increments again, because a retry can itself be billable;
that is deliberate -- undercounting a retry is how spend escapes a reservation.

Everything is recorded at ACTUAL values. Nothing is truncated in the ledger. If a call
exceeds its reservation the overage is recorded and surfaced, never dropped, because a
silently dropped overage is worse than a visible one.
"""
from __future__ import annotations

import json
import math
import threading
from typing import Any, Dict, Optional

# Billable operation kinds. Kept explicit so an unknown kind is a programming error
# rather than a silently unaccounted charge.
KIND_TTS_CHARS = "tts_chars"
KIND_LLM_TOKENS = "llm_tokens"
KIND_STT_SECONDS = "stt_seconds"
KIND_OPS = "ops"
KNOWN_KINDS = (KIND_TTS_CHARS, KIND_LLM_TOKENS, KIND_STT_SECONDS, KIND_OPS)


def _usage_key(call_id: str, ledger: str = "live") -> str:
    prefix = "apex:usage" if ledger == "live" else "apex:drill:usage"
    return f"{prefix}:{call_id}"


class UsageLedger:
    """Cumulative per-call usage, stored atomically alongside the reservation."""

    def __init__(self, db, clock=None):
        self._db = db
        self._clock = clock
        # In-process fallback for environments without durable storage (tests, local).
        self._local: Dict[str, Dict[str, float]] = {}
        self._local_lock = threading.Lock()

    # -- internals ---------------------------------------------------------

    def _durable(self) -> bool:
        from config import settings
        return bool(settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN)

    def _empty(self) -> Dict[str, float]:
        record = {kind: 0.0 for kind in KNOWN_KINDS}
        record["overage_usd"] = 0.0
        return record

    # -- public API --------------------------------------------------------

    def record_tts_dispatch(self, call_id: str, characters: int) -> bool:
        """Reserve one billable synthesis within the cumulative call character bound.

        Return False before dispatch when this attempt would exceed the bound. Redis
        checks and increments in one script so concurrent turns cannot both pass.
        """
        from config import settings
        if not isinstance(characters, int) or characters < 0:
            raise ValueError("Invalid TTS character count")
        limit = min(settings.MAX_TTS_CHARS_PER_CALL,
                    int(settings.MAX_TTS_CHARS_PER_MINUTE *
                        max(settings.MAX_CALL_DURATION_SECONDS / 60.0, 0.1)))
        if not self._durable():
            with self._local_lock:
                store = self._local.setdefault(call_id, self._empty())
                if store[KIND_TTS_CHARS] + characters > limit:
                    return False
                store[KIND_TTS_CHARS] += characters
                return True
        script = """
local used = tonumber(redis.call('HGET', KEYS[1], 'tts_chars') or '0')
local amount = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
if not used or not amount or used + amount > limit then return 0 end
redis.call('HINCRBYFLOAT', KEYS[1], 'tts_chars', amount)
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 1
"""
        result = self._db._upstash_cmd([
            "EVAL", script, "1", _usage_key(call_id), str(characters), str(limit),
            str(self._db.ACCOUNTING_TTL_SECONDS),
        ])
        if result not in (0, 1):
            raise RuntimeError("Usage reservation unavailable")
        return result == 1

    def record(self, call_id: str, kind: str, amount: float, ledger: str = "live") -> Dict[str, float]:
        """Atomically add `amount` of `kind` to this call's cumulative usage.

        Raises ValueError on an unknown kind or a negative/non-finite amount: a negative
        increment would let spend be hidden by decrementing the ledger.
        """
        if kind not in KNOWN_KINDS:
            raise ValueError(f"Unknown billable kind: {kind!r}")
        if not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount < 0:
            raise ValueError("Usage increment must be a finite non-negative number")

        if not self._durable():
            store = self._local.setdefault(call_id, self._empty())
            store[kind] = store.get(kind, 0.0) + float(amount)
            return dict(store)

        key = _usage_key(call_id, ledger)
        # HINCRBYFLOAT is atomic per field, so concurrent turns cannot lose an update.
        self._db._upstash_cmd(["HINCRBYFLOAT", key, kind, str(float(amount))])
        self._db._upstash_cmd(["EXPIRE", key, str(self._db.ACCOUNTING_TTL_SECONDS)])
        return self.get(call_id, ledger)

    def get(self, call_id: str, ledger: str = "live") -> Dict[str, float]:
        if not self._durable():
            return dict(self._local.get(call_id, self._empty()))
        key = _usage_key(call_id, ledger)
        raw = self._db._upstash_cmd(["HGETALL", key])
        record = self._empty()
        if isinstance(raw, dict):
            pairs = raw.items()
        elif isinstance(raw, list):
            pairs = ((raw[i], raw[i + 1]) for i in range(0, len(raw) - 1, 2))
        else:
            raise RuntimeError("Usage ledger response unavailable")
        for field, value in pairs:
            if field in record:
                record[field] = float(value)
        return record

    def cost_usd(self, call_id: str, ledger: str = "live") -> float:
        """Actual incurred cost from recorded usage, at settlement rates.

        Uses the same per-unit rates as the ceiling so the two cannot disagree about what
        a character or a token costs.
        """
        from config import settings
        u = self.get(call_id, ledger)
        return round(
            u[KIND_TTS_CHARS] / 1000.0 * settings.ELEVENLABS_USD_PER_1000_CHARS
            + u[KIND_STT_SECONDS] / 60.0 * settings.RATE_STT_USD
            + u[KIND_LLM_TOKENS] / 1000.0 * settings.RATE_LLM_USD
            + u[KIND_OPS] * settings.RATE_TELEPHONY_SIGNALWIRE_USD,
            4,
        )

    def record_overage(self, call_id: str, overage_usd: float, ledger: str = "live") -> None:
        """Record that actual cost exceeded the reservation, and raise an incident.

        Overage is never silently absorbed: it is persisted so the ledger shows the true
        figure, and an incident code is recorded so operations can see it and stop.
        """
        if overage_usd <= 0:
            return
        try:
            self._db.note_ops_error("call_reservation_overage")
        except Exception:
            pass
        if not self._durable():
            store = self._local.setdefault(call_id, self._empty())
            store["overage_usd"] = store.get("overage_usd", 0.0) + float(overage_usd)
            return
        key = _usage_key(call_id, ledger)
        self._db._upstash_cmd(["HINCRBYFLOAT", key, "overage_usd", str(float(overage_usd))])
        self._db._upstash_cmd(["EXPIRE", key, str(self._db.ACCOUNTING_TTL_SECONDS)])

    def clear(self, call_id: str, ledger: str = "live") -> None:
        self._local.pop(call_id, None)
