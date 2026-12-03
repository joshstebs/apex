"""
Durable Database & State Layer for ApexVoice AI (Vercel Serverless + Local SQLite)
Supports:
1. Upstash Redis / Vercel Marketplace KV (Atomic SET NX concurrency locks, INCRBYFLOAT spend counters, EX TTL clips)
2. Turso Cloud HTTP SQLite (/v2/pipeline transactional SQL over HTTPS)
3. Local SQLite with BEGIN IMMEDIATE transaction locking for local dev/testing
"""
import sqlite3
import json
import math
import time
import secrets
import hashlib
import os
import re
import base64
import urllib.request
import urllib.parse
from datetime import datetime
from contextlib import contextmanager
from typing import List, Dict, Any, Optional, Tuple
import config as config_module
from config import install_live_settings as _install_live_settings
from config import is_serverless_runtime

# Attribute reads resolve against the live config, so a reloaded config is honoured
# (see config.LiveSettings). `config_module` stays imported for callers that reach
# through this module.
settings = _install_live_settings()

# Columns a call update may write. Shared by the SQLite and shared-state paths so the
# two cannot drift, and so a column name is never taken from an untrusted key.
CALL_FIELD_ALLOWLIST = frozenset({
    "status", "ended_at", "duration_seconds", "cost_telephony", "cost_llm",
    "cost_tts", "cost_total", "extracted_data", "outcome_status", "settlement_source",
})

class Database:
    # Durable accounting outlives the short marker and 24h call-state TTL.
    ACCOUNTING_TTL_SECONDS = 604800
    CALL_PAUSE_KEY = "apex:operations:paused"
    ACTIVE_CALL_KEY = "apex:active_call_lock"
    SCHEDULER_KEY = "apex:operations:scheduler_at"

    def __init__(self, db_path: str = None):
        self.db_path = db_path or settings.DB_PATH
        self._recent_errors: List[Dict[str, str]] = []
        self._local_tts_audio: Dict[str, bytes] = {}
        self._webhook_times: List[float] = []
        if not os.getenv("VERCEL"):
            self._init_db()

    def uses_shared_state(self) -> bool:
        """True when call state must come from Redis instead of this process's SQLite.

        Serverless filesystems cannot hold call state, so those runtimes always read
        shared state. A container follows whatever store admission reserved against,
        so a container with Redis cannot read an empty local database.
        """
        return is_serverless_runtime() or settings.call_state_store() == "upstash_redis"

    @contextmanager
    def get_connection(self):
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS assistants (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                category TEXT,
                system_prompt TEXT NOT NULL,
                first_message TEXT NOT NULL,
                voice_provider TEXT DEFAULT 'elevenlabs',
                voice_id TEXT DEFAULT '21m00Tcm4TlvDq8ikWAM',
                voice_settings TEXT,
                llm_provider TEXT DEFAULT 'huggingface',
                llm_model TEXT DEFAULT 'meta-llama/Llama-3.1-8B-Instruct',
                temperature REAL DEFAULT 0.4,
                dynamic_variables TEXT,
                tools TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS calls (
                id TEXT PRIMARY KEY,
                assistant_id TEXT,
                phone_number TEXT NOT NULL,
                direction TEXT DEFAULT 'inbound',
                provider TEXT DEFAULT 'signalwire',
                status TEXT DEFAULT 'pending',
                goal TEXT,
                dynamic_vars_applied TEXT,
                started_at TIMESTAMP,
                ended_at TIMESTAMP,
                duration_seconds INTEGER DEFAULT 0,
                cost_telephony REAL DEFAULT 0.0,
                cost_llm REAL DEFAULT 0.0,
                cost_tts REAL DEFAULT 0.0,
                cost_total REAL DEFAULT 0.0,
                sentiment_score REAL DEFAULT 0.0,
                outcome_status TEXT,
                extracted_data TEXT,
                recording_url TEXT,
                settlement_source TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)
            try:
                cursor.execute("ALTER TABLE calls ADD COLUMN settlement_source TEXT")
            except sqlite3.OperationalError:
                pass

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS transcripts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL,
                speaker TEXT NOT NULL,
                message TEXT NOT NULL,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                latency_ms INTEGER DEFAULT 0
            )
            """)

            # Short-lived opaque TTS clip table (stores text server-side only, never in URLs)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS tts_clips (
                clip_id TEXT PRIMARY KEY,
                text_content TEXT NOT NULL,
                voice_id TEXT NOT NULL,
                expires_at REAL NOT NULL,
                created_at REAL NOT NULL
            )
            """)
            conn.commit()

    # -------------------------------------------------------------------------
    # UPSTASH REDIS / TURSO CLOUD DURABLE HELPERS
    # -------------------------------------------------------------------------
    def _upstash_cmd(self, command: List[Any]) -> Any:
        if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
            return None
        url = settings.UPSTASH_REDIS_REST_URL.rstrip("/")
        req = urllib.request.Request(
            url,
            data=json.dumps(command).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {settings.UPSTASH_REDIS_REST_TOKEN}",
                "Content-Type": "application/json"
            },
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if payload.get("error"):
                        raise RuntimeError("Durable Redis command rejected")
                    return payload.get("result")
        except Exception as e:
            raise RuntimeError("Durable Redis request failed") from e
        raise RuntimeError("Durable Redis returned an unsuccessful response")

    def _turso_pipeline(self, statements: List[Dict[str, Any]]) -> Optional[List[Any]]:
        if not (settings.TURSO_DATABASE_URL and settings.TURSO_AUTH_TOKEN):
            return None
        http_url = settings.TURSO_DATABASE_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
        requests_list = [{"type": "execute", "stmt": s} for s in statements] + [{"type": "close"}]
        req = urllib.request.Request(
            http_url,
            data=json.dumps({"requests": requests_list}).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {settings.TURSO_AUTH_TOKEN}",
                "Content-Type": "application/json"
            },
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8")).get("results", [])
        except Exception as e:
            print(f"[Database] Turso pipeline error: {e}")
        return None

    # -------------------------------------------------------------------------
    # SHORT-LIVED OPAQUE AUDIO CLIPS (ZERO CONVERSATION TEXT IN URLS)
    # -------------------------------------------------------------------------
    def create_tts_clip(self, text: str, voice_id: str, ttl_seconds: Optional[int] = None) -> str:
        """
        Stores spoken text under a short-lived cryptographic opaque ID (clip_...).
        Conversation text never appears in any URL.
        """
        ttl = ttl_seconds or settings.TTS_CLIP_TTL_SECONDS
        # Synthesis cost is proportional to the text, so the same words reuse the
        # same clip. A retried webhook then hits the audio cache instead of paying again.
        clip_id = "clip_" + hashlib.sha256(f"{voice_id}\n{text}".encode("utf-8")).hexdigest()[:32]
        now = time.time()
        expires_at = now + ttl
        payload = {"text": text, "voice_id": voice_id, "expires_at": expires_at}

        # 1. Durable Upstash Redis with native EX expiration
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            self._upstash_cmd(["SET", f"tts_clip:{clip_id}", json.dumps(payload), "EX", str(int(ttl))])

        # 2. Durable Turso HTTP SQLite
        if settings.TURSO_DATABASE_URL and settings.TURSO_AUTH_TOKEN:
            self._turso_pipeline([
                {"sql": "CREATE TABLE IF NOT EXISTS tts_clips (clip_id TEXT PRIMARY KEY, payload TEXT, expires_at REAL)"},
                {
                    "sql": "INSERT OR REPLACE INTO tts_clips (clip_id, payload, expires_at) VALUES (?, ?, ?)",
                    "args": [
                        {"type": "text", "value": clip_id},
                        {"type": "text", "value": json.dumps(payload)},
                        {"type": "float", "value": expires_at}
                    ]
                }
            ])

        # A production clip must be accessible to another invocation.
        if os.getenv("VERCEL"):
            if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
                raise RuntimeError("Shared Redis clip storage is required")
            return clip_id
        if self.uses_shared_state():
            return clip_id
        # 3. Local SQLite
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM tts_clips WHERE expires_at < ?", (now,))
            cursor.execute(
                "INSERT OR REPLACE INTO tts_clips (clip_id, text_content, voice_id, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
                (clip_id, text, voice_id, expires_at, now)
            )
            conn.commit()

        return clip_id

    def get_tts_clip(self, clip_id: str) -> Optional[Dict[str, str]]:
        """Retrieves a non-expired TTS clip by its opaque ID."""
        if not clip_id or not clip_id.startswith("clip_"):
            return None
        now = time.time()

        # 1. Check Upstash Redis
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            raw = self._upstash_cmd(["GET", f"tts_clip:{clip_id}"])
            if raw:
                try:
                    data = json.loads(raw)
                    if float(data.get("expires_at", 0)) >= now:
                        return {"text": data["text"], "voice_id": data["voice_id"]}
                except Exception:
                    pass

        # 2. Check Turso HTTP SQLite
        if settings.TURSO_DATABASE_URL and settings.TURSO_AUTH_TOKEN:
            res = self._turso_pipeline([
                {
                    "sql": "SELECT payload, expires_at FROM tts_clips WHERE clip_id = ?",
                    "args": [{"type": "text", "value": clip_id}]
                }
            ])
            if res and len(res) > 0:
                rows = res[0].get("response", {}).get("result", {}).get("rows", [])
                if rows:
                    try:
                        payload_str = rows[0][0].get("value")
                        exp_val = float(rows[0][1].get("value", 0))
                        if exp_val >= now:
                            data = json.loads(payload_str)
                            return {"text": data["text"], "voice_id": data["voice_id"]}
                    except Exception:
                        pass

        # Never serve instance-local clips when the clip store is shared.
        if os.getenv("VERCEL") or self.uses_shared_state():
            return None
        # 3. Check Local SQLite
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT text_content, voice_id, expires_at FROM tts_clips WHERE clip_id = ?", (clip_id,))
            row = cursor.fetchone()
            if row and float(row["expires_at"]) >= now:
                return {"text": row["text_content"], "voice_id": row["voice_id"]}
        return None

    # -------------------------------------------------------------------------
    # ATOMIC CONCURRENCY LOCK & SPENDING COUNTERS ACROSS VERCEL INSTANCES
    # -------------------------------------------------------------------------
    def _call_reserve_usd(self) -> Tuple[Optional[float], Optional[str]]:
        """Reads the per-call budget reservation; fails closed on bad configuration."""
        # The reservation is a CEILING, not the expected charge: it is what admission
        # withholds so concurrent calls cannot jointly overrun the cap. Settlement later
        # books the measured cost and refunds the difference, so reserving high is safe
        # while reserving low silently permits overspend.
        #
        # It is computed from calculate_call_cost_ceiling(), which bounds TTS characters,
        # NOT from the average per-minute estimate. A margin over an average is not a
        # ceiling: TTS is billed per character, so without a character bound the worst
        # case is unbounded and no reservation could be a true limit.
        # NO OVERRIDE PATH. There is deliberately no environment variable that can set
        # the reservation below the computed ceiling. APEX_MAX_CALL_RESERVE_USD used to
        # do exactly that: setting it to 0.01 admitted calls while reserving 0.01 against
        # a 3.57 ceiling, leaving the difference unbacked. An override can only ever make
        # the reservation LARGER (more conservative), never smaller.
        budget = settings.MONTHLY_BUDGET_LIMIT_USD
        try:
            from voice_engine import VoiceEngine
            ceiling = VoiceEngine.calculate_call_cost_ceiling(
                settings.MAX_CALL_DURATION_SECONDS, provider="signalwire")
            reserve = ceiling["cost_total_max"]
        except Exception as exc:
            # Fail closed: an uncomputable ceiling means admission stops, not that it
            # proceeds with a guessed reservation.
            try:
                self.note_ops_error("reserve_ceiling_uncomputable")
            except Exception:
                pass
            return None, f"Reservation ceiling unavailable ({type(exc).__name__})"
        if settings.MAX_CALL_DURATION_SECONDS <= 0:
            # The effective duration collapsed to 0 because even the minimum call cannot
            # be reserved inside this budget. Refuse rather than run unreserved.
            return None, "No call length fits the budget"
        if budget > 0 and reserve > budget + 1e-9:
            try:
                self.note_ops_error("reserve_exceeds_budget_refused")
            except Exception:
                pass
            return None, "Maximum call exposure exceeds the budget"
        # Raising the reservation is allowed; lowering it is not.
        try:
            requested = float(os.getenv("APEX_MAX_CALL_RESERVE_USD", "0") or 0)
        except (TypeError, ValueError):
            return None, "Invalid call budget reservation"
        if not math.isfinite(requested) or requested < 0:
            return None, "Invalid call budget reservation"
        if requested > reserve:
            reserve = requested
        if not math.isfinite(reserve) or not math.isfinite(budget) or not 0 < reserve <= budget:
            return None, "Invalid call budget reservation"
        return reserve, None

    def note_ops_error(self, code: str) -> None:
        """Record a short error code for the operations dashboard. Never store exception text."""
        safe = code if re.fullmatch(r"[a-z0-9_]{1,64}", code or "") else "unspecified"
        entry = {"at": datetime.utcnow().isoformat() + "Z", "code": safe}
        self._recent_errors.append(entry)
        del self._recent_errors[:-50]
        if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
            return
        try:
            self._upstash_cmd(["LPUSH", "apex:ops:errors", json.dumps(entry)])
            self._upstash_cmd(["LTRIM", "apex:ops:errors", "0", "49"])
        except Exception:
            return

    def list_ops_errors(self) -> List[Dict[str, str]]:
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            try:
                raw = self._upstash_cmd(["LRANGE", "apex:ops:errors", "0", "49"])
            except Exception:
                raw = None
            if isinstance(raw, list):
                errors = []
                for item in raw:
                    try:
                        parsed = json.loads(item) if isinstance(item, str) else item
                    except (TypeError, json.JSONDecodeError):
                        continue
                    if isinstance(parsed, dict) and re.fullmatch(r"[a-z0-9_]{1,64}", str(parsed.get("code", ""))):
                        errors.append({"at": str(parsed.get("at", "")), "code": parsed["code"]})
                return errors
        return list(self._recent_errors)

    def staging_request_allowed(self) -> bool:
        """Count staging webhook attempts. Production never consults this limit."""
        if not settings.STAGING:
            return True
        limit = settings.STAGING_WEBHOOK_RATE_LIMIT_PER_MINUTE
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            try:
                count = int(self._upstash_cmd(["INCR", "apex:staging:webhook_rate"]))
                if count == 1:
                    self._upstash_cmd(["EXPIRE", "apex:staging:webhook_rate", "60"])
                return count <= limit
            except Exception:
                self.note_ops_error("staging_rate_limit_unavailable")
                return False
        now = time.time()
        self._webhook_times = [stamp for stamp in self._webhook_times if now - stamp < 60]
        if len(self._webhook_times) >= limit:
            return False
        self._webhook_times.append(now)
        return True

    def cache_tts_audio(self, clip_id: str, audio: bytes) -> bool:
        """Store synthesized audio so a carrier retry does not buy the clip again."""
        if not clip_id or not audio:
            return False
        self._local_tts_audio[clip_id] = audio
        if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
            return True
        try:
            encoded = base64.b64encode(audio).decode("ascii")
            result = self._upstash_cmd(["SET", f"apex:tts_audio:{clip_id}", encoded, "EX", "120"])
        except Exception:
            return False
        return result == "OK"

    def note_paid_tts(self, clip_id: str, audio: bytes) -> None:
        """Remember audio that was already paid for, even when the shared cache write fails.

        This keeps a cache outage from charging the same clip twice on the next
        carrier retry, without pretending the shared cache succeeded.
        """
        if clip_id and audio:
            self._local_tts_audio[clip_id] = audio

    def read_cached_tts_audio(self, clip_id: str) -> Optional[bytes]:
        cached = self._local_tts_audio.get(clip_id)
        if cached:
            return cached
        if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
            return None
        encoded = self._upstash_cmd(["GET", f"apex:tts_audio:{clip_id}"])
        if not encoded or not isinstance(encoded, str):
            return None
        try:
            return base64.b64decode(encoded)
        except Exception:
            return None

    # ---- platform call slots -------------------------------------------------
    # MAX_CONCURRENT_CALLS == 1 keeps the original single string key (every existing
    # script, mock and runbook is unchanged). A value above 1 stores the slots as a sorted
    # set under the same key name: member = call id, score = expiry (a far-future score for
    # hosted calls, which keep the slot until the carrier or the stale sweep settles them).
    HOSTED_SLOT_SCORE = "9999999999"

    def multi_slot_mode(self) -> bool:
        return settings.MAX_CONCURRENT_CALLS > 1

    def slot_holder_matches(self, call_id: str) -> bool:
        if self.multi_slot_mode():
            return self._upstash_cmd(["ZSCORE", self.ACTIVE_CALL_KEY, call_id]) is not None
        return self._upstash_cmd(["GET", self.ACTIVE_CALL_KEY]) == call_id

    def active_slot_ids(self) -> List[str]:
        """Call ids currently holding a platform slot (empty when idle)."""
        if self.multi_slot_mode():
            self._upstash_cmd(["ZREMRANGEBYSCORE", self.ACTIVE_CALL_KEY, "-inf", str(int(time.time()))])
            ids = self._upstash_cmd(["ZRANGE", self.ACTIVE_CALL_KEY, "0", "-1"])
            return [i for i in (ids or []) if isinstance(i, str) and i]
        holder = self._upstash_cmd(["GET", self.ACTIVE_CALL_KEY])
        return [holder] if isinstance(holder, str) and holder else []

    @staticmethod
    def _multi_slot_acquire_script(script: str) -> str:
        """Derive the multi-slot admission script from the single-slot one.

        Budget reservation, replay and recovery logic stay byte-identical; only how the
        slot is read, counted and held changes. Each replacement must match exactly once,
        so a future edit to the base script fails loudly instead of silently diverging.
        """
        swaps = [
            ("local lock = redis.call('GET', KEYS[1])",
             "local limit = tonumber(ARGV[8])\n"
             "            redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[9])\n"
             "            local lock = nil\n"
             "            if redis.call('ZSCORE', KEYS[1], ARGV[1]) then lock = ARGV[1] end\n"
             "            local full = (not lock) and (redis.call('ZCARD', KEYS[1]) >= limit)"),
            ("redis.call('SET', KEYS[1], ARGV[1], 'EX', tonumber(ARGV[2]))",
             "redis.call('ZADD', KEYS[1], tonumber(ARGV[9]) + tonumber(ARGV[2]), ARGV[1])"),
            ("redis.call('SET', KEYS[1], ARGV[1])",
             "redis.call('ZADD', KEYS[1], 9999999999, ARGV[1])"),
            ("if lock then return 0 end", "if full then return 0 end"),
        ]
        for old, new in swaps:
            if script.count(old) != 1:
                raise RuntimeError("Admission script changed; multi-slot derivation needs review")
            script = script.replace(old, new)
        return script

    @staticmethod
    def _multi_slot_release_script(script: str) -> str:
        old = "if redis.call('GET', KEYS[1]) == ARGV[1] then redis.call('DEL', KEYS[1]) end"
        if script.count(old) != 1:
            raise RuntimeError("Settlement script changed; multi-slot derivation needs review")
        return script.replace(old, "redis.call('ZREM', KEYS[1], ARGV[1])")

    def try_acquire_call_slot(self, call_record: Dict[str, Any]) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Atomically checks $5.00 monthly budget cap and 1-concurrent-call limit across instances.
        Returns (admitted, error, outcome) where outcome is "created" for a fresh admission,
        "replay" for a same-CallSid retry/recovery that reused its existing reservation, and
        "duplicate" when a known completed CallSid must not be re-admitted as billable.
        """
        call_id = call_record["id"]
        if settings.STAGING or settings.MONTHLY_BUDGET_LIMIT_USD <= 0:
            return False, "Call admission blocked by staging or budget cap", None
        month_key = datetime.utcnow().strftime("%Y-%m")

        state_payload = {"call": call_record, "transcripts": []}
        # A single Redis Lua operation checks budget and acquires the slot atomically.
        # Reserve a conservative full-call allowance before allowing another call.
        shared_state = settings.call_state_store() == "upstash_redis"
        if is_serverless_runtime() and not shared_state:
            return False, "Upstash Redis is required for live serverless calls", None
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            reserve, reserve_err = self._call_reserve_usd()
            if reserve_err:
                return False, reserve_err, None
            accounting = {"call_id": call_id, "month": month_key, "reserve": reserve, "reconciled": False}
            accounting_value = json.dumps(accounting)
            state_payload = {"call": call_record, "transcripts": [], "accounting": accounting}
            marker_ttl = str(settings.MAX_CALL_DURATION_SECONDS + 60)
            acct_ttl = str(self.ACCOUNTING_TTL_SECONDS)
            # Every deployment without a per-request filesystem keeps its slot until
            # the carrier confirms. A container must not fall back to an expiring lease.
            hosted = is_serverless_runtime() or os.getenv("APEX_HOSTED", "").strip().lower() in ("1", "true", "yes")
            # KEYS: slot, spend, short marker, accounting, call state, pause, scheduler
            script = """
            if redis.call('EXISTS', KEYS[6]) == 1 then return 6 end
            local lock = redis.call('GET', KEYS[1])
            local hosted = ARGV[2] == '0'
            if hosted and redis.call('EXISTS', KEYS[7]) == 0 then return 7 end
            local function hold_slot()
              if hosted then
                redis.call('SET', KEYS[1], ARGV[1])
              else
                redis.call('SET', KEYS[1], ARGV[1], 'EX', tonumber(ARGV[2]))
              end
            end
            if lock == ARGV[1] then
              local tracked = redis.call('GET', KEYS[5])
              if tracked then
                local valid, saved = pcall(cjson.decode, tracked)
                if not valid or type(saved) ~= 'table' or type(saved.call) ~= 'table'
                   or saved.call.status ~= 'in-progress' then return 5 end
              end
              if redis.call('EXISTS', KEYS[4]) == 1 or redis.call('EXISTS', KEYS[3]) == 1 then
                if hosted then redis.call('PERSIST', KEYS[1]) end
                return 2
              end
              return 3
            end
            if lock then return 0 end
            local state_raw = redis.call('GET', KEYS[5])
            if state_raw then
              local decoded, state = pcall(cjson.decode, state_raw)
              if decoded and type(state) == 'table' and type(state['call']) == 'table' then
                if state['call']['status'] == 'in-progress' then
                  -- Authoritative accounting always wins over possibly stale call state.
                  local acct_raw = redis.call('GET', KEYS[4])
                  if acct_raw then
                    local acct_ok, acct = pcall(cjson.decode, acct_raw)
                    if not acct_ok or type(acct) ~= 'table' or acct['reconciled'] == true then return 5 end
                    hold_slot()
                    redis.call('SET', KEYS[3], acct_raw, 'EX', tonumber(ARGV[3]))
                    return 4
                  end
                  local state_acct = state['accounting']
                  if type(state_acct) == 'table' and state_acct['reconciled'] ~= true then
                    local state_json = cjson.encode(state_acct)
                    local armed = redis.call('SET', KEYS[4], state_json, 'NX', 'EX', tonumber(ARGV[7]))
                    local chosen = state_json
                    if not armed then
                      local racing = redis.call('GET', KEYS[4])
                      if not racing then return 5 end
                      local racing_ok, racing_acct = pcall(cjson.decode, racing)
                      if not racing_ok or type(racing_acct) ~= 'table' or racing_acct['reconciled'] == true then return 5 end
                      chosen = racing
                    end
                    hold_slot()
                    redis.call('SET', KEYS[3], chosen, 'EX', tonumber(ARGV[3]))
                    return 4
                  end
                  return 5
                end
                return 5
              end
            end
            if redis.call('EXISTS', KEYS[4]) == 1 then return 5 end
            local spent = tonumber(redis.call('GET', KEYS[2]) or '0')
            if not spent or spent < 0 or spent + tonumber(ARGV[4]) > tonumber(ARGV[5]) then return 0 end
            redis.call('INCRBYFLOAT', KEYS[2], ARGV[4])
            hold_slot()
            redis.call('SET', KEYS[3], ARGV[6], 'EX', tonumber(ARGV[3]))
            redis.call('SET', KEYS[4], ARGV[6], 'EX', tonumber(ARGV[7]))
            return 1
            """
            extra_args: List[str] = []
            if self.multi_slot_mode():
                script = self._multi_slot_acquire_script(script)
                extra_args = [str(settings.MAX_CONCURRENT_CALLS), str(int(time.time()))]
            try:
                ok = self._upstash_cmd(["EVAL", script, "7", self.ACTIVE_CALL_KEY,
                                        f"apex:spend:{month_key}", f"apex:reserve:{call_id}",
                                        f"apex:acct:{call_id}", f"apex:call:{call_id}", self.CALL_PAUSE_KEY, self.SCHEDULER_KEY,
                                        call_id, "0" if hosted else str(settings.MAX_CALL_DURATION_SECONDS + 15),
                                        marker_ttl, str(reserve), str(settings.MONTHLY_BUDGET_LIMIT_USD),
                                        accounting_value, acct_ttl, *extra_args])
            except RuntimeError:
                return False, "Durable budget/lock store unavailable", None
            if ok == 7:
                return False, "Call deadline scheduler unavailable", None
            if ok == 6:
                return False, "Call handling is paused", "paused"
            if ok == 0:
                return False, "Concurrent call or budget limit reached", None
            if ok == 5:
                # Known CallSid with an ended/unknown session must not be re-admitted as billable.
                return False, "Call already completed; duplicate admission refused", "duplicate"
            if ok == 2:
                # Same call, already reserved: retry must not reserve twice.
                if os.getenv("VERCEL") or self.uses_shared_state():
                    try:
                        self.ensure_durable_call_state(call_id, state_payload)
                    except Exception:
                        return False, "Durable call state unavailable", None
                return True, None, "replay"
            if ok == 3:
                # Lock is ours but reservation accounting is missing. Recover only from
                # durable state; never assume a month or amount.
                if os.getenv("VERCEL") or self.uses_shared_state():
                    try:
                        state = self.load_durable_call_state(call_id) or {}
                        recovered = state.get("accounting") if isinstance(state, dict) else None
                        if not isinstance(recovered, dict) or not recovered.get("month") or recovered.get("reserve") is None:
                            return False, "Reservation accounting unavailable", None
                        recovered_value = json.dumps(recovered)
                        self._upstash_cmd(["SET", f"apex:acct:{call_id}", recovered_value, "EX", acct_ttl, "NX"])
                        self._upstash_cmd(["SET", f"apex:reserve:{call_id}", recovered_value, "EX", marker_ttl, "NX"])
                        self.ensure_durable_call_state(call_id, state_payload)
                    except Exception:
                        return False, "Durable call state unavailable", None
                return True, None, "replay"
            if ok == 4:
                # Lock was lost while the call remained active: reacquired without charging again.
                return True, None, "replay"
            if ok != 1:
                return False, "Durable admission could not be verified", None

        # A Redis admission is final. Falling through to SQLite would reserve the
        # slot twice and hide the call from every read that uses shared state.
        if os.getenv("VERCEL") or self.uses_shared_state():
            try:
                self.ensure_durable_call_state(call_id, state_payload)
            except Exception:
                # Do not allow a call to proceed without shared state.
                self.release_call_slot(call_id)
                return False, "Durable call state unavailable", None
            return True, None, "created"

        # 2. Local SQLite BEGIN IMMEDIATE atomic check + insert
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                cursor.execute("SELECT COALESCE(SUM(cost_total), 0.0) as total FROM calls")
                spend = float(cursor.fetchone()["total"])
                if settings.durable_storage_backend() != "upstash_redis" and spend >= settings.MONTHLY_BUDGET_LIMIT_USD:
                    conn.rollback()
                    return False, f"Monthly budget limit of ${settings.MONTHLY_BUDGET_LIMIT_USD:.2f} USD reached.", None

                cursor.execute(
                    "SELECT COUNT(*) as cnt FROM calls WHERE status IN ('ringing', 'in-progress') AND id != ?",
                    (call_id,)
                )
                active_cnt = int(cursor.fetchone()["cnt"])
                if settings.durable_storage_backend() != "upstash_redis" and active_cnt >= settings.MAX_CONCURRENT_CALLS:
                    conn.rollback()
                    return False, f"Maximum concurrent call limit ({settings.MAX_CONCURRENT_CALLS}) reached.", None

                cursor.execute("""
                INSERT OR REPLACE INTO calls (
                    id, assistant_id, phone_number, direction, provider, status,
                    goal, dynamic_vars_applied, started_at, duration_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """, (
                    call_id,
                    call_record.get("assistant_id"),
                    call_record["phone_number"],
                    call_record.get("direction", "inbound"),
                    call_record.get("provider", "signalwire"),
                    call_record.get("status", "in-progress"),
                    call_record.get("goal", ""),
                    json.dumps(call_record.get("dynamic_vars_applied", {})),
                    datetime.utcnow().isoformat()
                ))
                conn.commit()
            except Exception as e:
                conn.rollback()
                if settings.durable_storage_backend() == "upstash_redis":
                    self.release_call_slot(call_id)
                return False, str(e), None

        # Persist initial durable state
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            try:
                self.ensure_durable_call_state(call_id, {
                    "call": call_record,
                    "transcripts": [],
                    "accounting": {"call_id": call_id, "month": month_key, "reserve": 0.0, "reconciled": True},
                })
            except Exception:
                self.release_call_slot(call_id)
                return False, "Durable call state unavailable", None
        return True, None, "created"

    def probe_redis(self) -> bool:
        """Round-trip a nonce. The caller reports only the boolean, never the nonce."""
        if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
            return False
        nonce = secrets.token_hex(8)
        key = "apex:staging:probe"
        try:
            self._upstash_cmd(["SET", key, nonce, "EX", "30"])
            seen = self._upstash_cmd(["GET", key])
            self._upstash_cmd(["DEL", key])
        except Exception:
            return False
        return seen == nonce

    def get_reservation(self, call_id: str, ledger: str = "live") -> Optional[Dict[str, Any]]:
        key = f"apex:acct:{call_id}" if ledger == "live" else f"apex:drill:acct:{call_id}"
        if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
            return None
        raw = self._upstash_cmd(["GET", key])
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def list_stale_calls(self) -> List[Dict[str, Any]]:
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            ids = self._upstash_cmd(["ZREVRANGE", "apex:stale_calls", "0", "49"])
            if not isinstance(ids, list):
                raise RuntimeError("Stale call index unavailable")
            calls = []
            for call_id in ids:
                if not isinstance(call_id, str):
                    continue
                call = self.get_call(call_id)
                if call and call.get("status") == "stale_unsettled":
                    calls.append(call)
            return calls
        if is_serverless_runtime():
            return []
        return [call for call in self.list_calls(50) if call.get("status") == "stale_unsettled"]

    def release_call_slot(self, call_id: str, cost_delta: float = 0.0, source: str = "carrier", ledger: str = "live"):
        """Reconcile one call's reservation.

        cost_delta is the expected total incurred cost (not an increment).
        The first settlement replaces the reserve with that total. A later carrier
        callback may replace a stale or manual estimate with the carrier total.
        A second carrier settlement does not move the ledger.
        Returns (ok, error, outcome): released, adjusted, already_released, or None.
        """
        if source not in ("carrier", "stale_estimate", "manual"):
            return False, "Invalid settlement source", None
        if ledger not in ("live", "drill"):
            return False, "Invalid settlement ledger", None
        if ledger == "drill" and not settings.STAGING:
            return False, "Drill ledger is staging-only", None
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            acct_key = f"apex:acct:{call_id}" if ledger == "live" else f"apex:drill:acct:{call_id}"
            try:
                acct_raw = self._upstash_cmd(["GET", acct_key])
            except RuntimeError:
                return False, "Durable budget/lock store unavailable", None
            if not acct_raw and ledger == "drill":
                return False, "Reservation accounting unavailable", None
            if not acct_raw:
                # Recover accounting only from durable call state. Never guess month/amount.
                try:
                    state = self.load_durable_call_state(call_id) or {}
                except RuntimeError:
                    return False, "Durable budget/lock store unavailable", None
                recovered = state.get("accounting") if isinstance(state, dict) else None
                if not isinstance(recovered, dict) or not recovered.get("month") or recovered.get("reserve") is None:
                    return False, "Reservation accounting unavailable", None
                try:
                    self._upstash_cmd(["SET", f"apex:acct:{call_id}", json.dumps(recovered),
                                       "EX", str(self.ACCOUNTING_TTL_SECONDS), "NX"])
                    acct_raw = self._upstash_cmd(["GET", f"apex:acct:{call_id}"])
                except RuntimeError:
                    return False, "Durable budget/lock store unavailable", None
                if not acct_raw:
                    return False, "Reservation accounting unavailable", None
            try:
                accounting = json.loads(acct_raw)
                if not isinstance(accounting, dict):
                    raise ValueError
                acct_month = str(accounting["month"])
                acct_reserve = float(accounting["reserve"])
            except (TypeError, ValueError, KeyError):
                return False, "Reservation accounting corrupt", None
            if (acct_month.count("-") != 1 or len(acct_month) != 7
                    or not math.isfinite(acct_reserve) or acct_reserve < 0
                    or not math.isfinite(cost_delta) or cost_delta < 0):
                return False, "Reservation accounting corrupt", None
            script = """
            local raw = redis.call('GET', KEYS[3])
            if not raw then return 0 end
            local decoded, acct = pcall(cjson.decode, raw)
            if not decoded or type(acct) ~= 'table' then return 3 end
            local source = ARGV[5]
            local reserve = tonumber(acct['reserve']) or 0
            local new_cost = tonumber(ARGV[6])
            if not new_cost then new_cost = reserve + (tonumber(ARGV[2]) or 0) end
            if new_cost < 0 then return 3 end
            local function remember(kind)
              acct['reconciled'] = true
              acct['reconciled_at'] = ARGV[3]
              acct['settlement_source'] = kind
              acct['settled_cost'] = new_cost
              redis.call('SET', KEYS[3], cjson.encode(acct), 'EX', tonumber(ARGV[4]))
              redis.call('SET', 'apex:settle:' .. ARGV[1], kind, 'EX', tonumber(ARGV[4]))
            end
            if acct['reconciled'] == true then
              local previous = acct['settlement_source'] or 'carrier'
              if source == 'carrier' and (previous == 'stale_estimate' or previous == 'manual') then
                local settled = tonumber(acct['settled_cost'])
                if not settled then return 3 end
                redis.call('INCRBYFLOAT', KEYS[2], tostring(new_cost - settled))
                remember('carrier')
                return 4
              end
              return 2
            end
            redis.call('INCRBYFLOAT', KEYS[2], tostring(new_cost - reserve))
            if redis.call('GET', KEYS[1]) == ARGV[1] then redis.call('DEL', KEYS[1]) end
            remember(source)
            redis.call('DEL', KEYS[4])
            return 1
            """
            new_cost = max(0.0, float(cost_delta))
            if ledger == "live" and self.multi_slot_mode():
                script = self._multi_slot_release_script(script)
            if ledger == "live":
                keys = [self.ACTIVE_CALL_KEY, f"apex:spend:{acct_month}", f"apex:acct:{call_id}", f"apex:reserve:{call_id}"]
            else:
                keys = [
                    f"apex:drill:lock:{call_id}", f"apex:drill:spend:{call_id}",
                    f"apex:drill:acct:{call_id}", f"apex:drill:reserve:{call_id}",
                ]
            try:
                result = self._upstash_cmd(["EVAL", script, "4", *keys, call_id,
                                            str(new_cost - acct_reserve),
                                            datetime.utcnow().isoformat(), str(self.ACCOUNTING_TTL_SECONDS),
                                            source, str(new_cost)])
            except RuntimeError:
                return False, "Durable budget/lock store unavailable", None
            if result == 1:
                return True, None, "released"
            if result == 2:
                return True, None, "already_released"
            if result == 4:
                return True, None, "adjusted"
            if result == 3:
                return False, "Reservation accounting corrupt", None
            # Accounting disappeared between read and EVAL; do not guess success.
            try:
                still = self._upstash_cmd(["GET", acct_key])
            except RuntimeError:
                return False, "Durable budget/lock store unavailable", None
            if not still:
                return False, "Reservation accounting unavailable", None
            return False, "Budget reconciliation not confirmed", None
        if ledger == "drill":
            return False, "Redis is not configured", None
        return True, None, "released"

    def save_durable_call_state(self, call_id: str, state_payload: Dict[str, Any]):
        """Creates initial state; subsequent mutations use atomic Redis updates."""
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            created = self._upstash_cmd(["SET", f"apex:call:{call_id}", json.dumps(state_payload), "EX", "86400", "NX"])
            if created != "OK":
                raise RuntimeError("Could not create unique durable call state")
        if settings.TURSO_DATABASE_URL and settings.TURSO_AUTH_TOKEN:
            self._turso_pipeline([
                {"sql": "CREATE TABLE IF NOT EXISTS durable_calls (call_id TEXT PRIMARY KEY, state_json TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"},
                {
                    "sql": "INSERT OR REPLACE INTO durable_calls (call_id, state_json, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
                    "args": [
                        {"type": "text", "value": call_id},
                        {"type": "text", "value": json.dumps(state_payload)}
                    ]
                }
            ])

    def mark_call_ending(self, call_id: str) -> None:
        self._atomic_update_state(call_id, updates={"status": "ending"}, only_if_active=True)

    def _atomic_update_state(self, call_id: str, updates=None, transcript=None, only_if_active=False):
        if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
            raise RuntimeError("Shared Redis is required for production call state")
        script = """
        local raw = redis.call('GET', KEYS[1])
        if not raw then return 0 end
        local state = cjson.decode(raw)
        if ARGV[5] == 'active' and state.call.status ~= 'in-progress' then return 2 end
        local updates = cjson.decode(ARGV[1])
        for k,v in pairs(updates) do state.call[k] = v end
        if ARGV[2] ~= '' then
          local msg = cjson.decode(ARGV[2])
          table.insert(state.transcripts, msg)
        end
        redis.call('SET', KEYS[1], cjson.encode(state), 'EX', 86400)
        local noted_at = tonumber(ARGV[4])
        if noted_at and ARGV[3] ~= '' then
          redis.call('ZADD', 'apex:recent_calls', noted_at, ARGV[3])
          redis.call('ZREMRANGEBYRANK', 'apex:recent_calls', 0, -51)
          redis.call('EXPIRE', 'apex:recent_calls', 86400)
        end
        local message = updates.extracted_data and updates.extracted_data.save_receptionist_message
        if type(message) == 'table' and next(message) and noted_at then
          redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', noted_at - 86400)
          redis.call('ZADD', KEYS[2], noted_at, ARGV[3])
          redis.call('EXPIRE', KEYS[2], 86400)
        end
        return 1
        """
        # ARGV: updates, transcript, call id, unix time, optional "active".
        # Recent-call indexing uses a fixed key because this command shape is
        # shared with the receptionist message index (two KEYS).
        command = ["EVAL", script, "2", f"apex:call:{call_id}", "apex:receptionist_messages",
                   json.dumps(updates or {}), json.dumps(transcript) if transcript else "",
                   call_id, str(int(time.time()))]
        if only_if_active:
            command.append("active")
        result = self._upstash_cmd(command)
        if result != 1 and not (only_if_active and result == 2):
            raise RuntimeError("Call state missing; refusing unsafe local fallback")

    def ensure_durable_call_state(self, call_id: str, state_payload: Dict[str, Any]) -> str:
        """Guarantees durable state exists without discarding an in-progress call.

        Returns "existing" when state is already present (retry of an ongoing call)
        or "created" when state was (re)built. Raises RuntimeError when shared
        state cannot be read/created, so admission can fail closed.
        """
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            created = self._upstash_cmd(["SET", f"apex:call:{call_id}", json.dumps(state_payload), "EX", "86400", "NX"])
            if created == "OK":
                return "created"
            existing = self._upstash_cmd(["GET", f"apex:call:{call_id}"])
            if existing:
                return "existing"
            # Slot was reserved but state is missing; rebuild it rather than strand the call.
            self._upstash_cmd(["SET", f"apex:call:{call_id}", json.dumps(state_payload), "EX", "86400"])
            return "created"
        if settings.TURSO_DATABASE_URL and settings.TURSO_AUTH_TOKEN:
            res = self._turso_pipeline([
                {"sql": "SELECT state_json FROM durable_calls WHERE call_id = ?",
                 "args": [{"type": "text", "value": call_id}]}
            ])
            if res and len(res) > 0:
                rows = res[0].get("response", {}).get("result", {}).get("rows", [])
                if rows:
                    return "existing"
            self.save_durable_call_state(call_id, state_payload)
            return "created"
        return "existing"

    def load_durable_call_state(self, call_id: str) -> Optional[Dict[str, Any]]:
        """Loads durable call state across Vercel instances if local SQLite does not have it."""
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            raw = self._upstash_cmd(["GET", f"apex:call:{call_id}"])
            if raw:
                try:
                    return json.loads(raw)
                except Exception:
                    pass
        if settings.TURSO_DATABASE_URL and settings.TURSO_AUTH_TOKEN:
            res = self._turso_pipeline([
                {
                    "sql": "SELECT state_json FROM durable_calls WHERE call_id = ?",
                    "args": [{"type": "text", "value": call_id}]
                }
            ])
            if res and len(res) > 0:
                rows = res[0].get("response", {}).get("result", {}).get("rows", [])
                if rows:
                    try:
                        return json.loads(rows[0][0].get("value"))
                    except Exception:
                        pass
        return None

    # -------------------------------------------------------------------------
    # STANDARD CRUD OPERATIONS
    # -------------------------------------------------------------------------
    def create_or_update_assistant(self, assistant_data: Dict[str, Any]) -> str:
        if os.getenv("VERCEL"):
            raise RuntimeError("Assistant editing disabled in serverless mode; edit version-controlled prompt templates")
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO assistants (
                id, name, description, category, system_prompt, first_message,
                voice_provider, voice_id, voice_settings, llm_provider, llm_model,
                temperature, dynamic_variables, tools, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                description=excluded.description,
                category=excluded.category,
                system_prompt=excluded.system_prompt,
                first_message=excluded.first_message,
                voice_provider=excluded.voice_provider,
                voice_id=excluded.voice_id,
                voice_settings=excluded.voice_settings,
                llm_provider=excluded.llm_provider,
                llm_model=excluded.llm_model,
                temperature=excluded.temperature,
                dynamic_variables=excluded.dynamic_variables,
                tools=excluded.tools,
                updated_at=CURRENT_TIMESTAMP
            """, (
                assistant_data["id"],
                assistant_data["name"],
                assistant_data.get("description", ""),
                assistant_data.get("category", "custom"),
                assistant_data["system_prompt"],
                assistant_data.get("first_message", "Hello!"),
                assistant_data.get("voice_provider", "elevenlabs"),
                assistant_data.get("voice_id", "21m00Tcm4TlvDq8ikWAM"),
                json.dumps(assistant_data.get("voice_settings", {"stability": 0.5, "similarity_boost": 0.75})),
                assistant_data.get("llm_provider", "huggingface"),
                assistant_data.get("llm_model", "meta-llama/Llama-3.1-8B-Instruct"),
                assistant_data.get("temperature", 0.4),
                json.dumps(assistant_data.get("dynamic_variables", [])),
                json.dumps(assistant_data.get("tools", []))
            ))
            conn.commit()
            return assistant_data["id"]

    def get_assistant(self, assistant_id: str) -> Optional[Dict[str, Any]]:
        if self.uses_shared_state():
            return next((a for a in self.list_assistants() if a.get("id") == assistant_id), None)
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM assistants WHERE id = ?", (assistant_id,))
            row = cursor.fetchone()
            if row:
                d = dict(row)
                d["voice_settings"] = json.loads(d["voice_settings"]) if d["voice_settings"] else {}
                d["dynamic_variables"] = json.loads(d["dynamic_variables"]) if d["dynamic_variables"] else []
                d["tools"] = json.loads(d["tools"]) if d["tools"] else []
                return d
            return None

    def list_assistants(self) -> List[Dict[str, Any]]:
        if self.uses_shared_state():
            from pathlib import Path
            return [json.loads(f.read_text()) for f in sorted((Path(__file__).parent / "prompts").glob("*.json"))]
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM assistants ORDER BY updated_at DESC")
            results = []
            for row in cursor.fetchall():
                d = dict(row)
                d["voice_settings"] = json.loads(d["voice_settings"]) if d["voice_settings"] else {}
                d["dynamic_variables"] = json.loads(d["dynamic_variables"]) if d["dynamic_variables"] else []
                d["tools"] = json.loads(d["tools"]) if d["tools"] else []
                results.append(d)
            return results

    def create_call(self, call_data: Dict[str, Any]) -> str:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO calls (
                id, assistant_id, phone_number, direction, provider, status,
                goal, dynamic_vars_applied, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                call_data["id"],
                call_data.get("assistant_id"),
                call_data["phone_number"],
                call_data.get("direction", "inbound"),
                call_data.get("provider", "signalwire"),
                call_data.get("status", "in-progress"),
                call_data.get("goal", ""),
                json.dumps(call_data.get("dynamic_vars_applied", {})),
                datetime.utcnow().isoformat()
            ))
            conn.commit()
            return call_data["id"]

    def update_call(self, call_id: str, updates: Dict[str, Any]):
        if self.uses_shared_state():
            allowed = CALL_FIELD_ALLOWLIST
            if set(updates) - allowed:
                raise ValueError("Invalid call update field")
            self._atomic_update_state(call_id, updates=updates)
            return
        fields = []
        params = []
        for k, v in updates.items():
            # The column name is interpolated into SQL, so it must come from the
            # allowlist. Without this a caller-supplied key could inject a column
            # expression; the shared-state path above already enforces the same set.
            if k not in CALL_FIELD_ALLOWLIST:
                raise ValueError("Invalid call update field")
            if k in ["dynamic_vars_applied", "extracted_data"] and isinstance(v, (dict, list)):
                v = json.dumps(v)
            fields.append(f"{k} = ?")
            params.append(v)
        if not fields:
            return
        params.append(call_id)
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE calls SET {', '.join(fields)} WHERE id = ?", params)
            conn.commit()

    def get_call(self, call_id: str) -> Optional[Dict[str, Any]]:
        if self.uses_shared_state():
            state = self.load_durable_call_state(call_id)
            return state.get("call") if state else None
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
            if not row:
                return None
            data = dict(row)
            for key in ("dynamic_vars_applied", "extracted_data"):
                data[key] = json.loads(data[key]) if data.get(key) else {}
            return data

    def list_recent_calls(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Recent calls for the operations dashboard. Phone numbers stay out of this index."""
        limit = max(1, min(int(limit), 50))
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            ids = self._upstash_cmd(["ZREVRANGE", "apex:recent_calls", "0", str(limit - 1)])
            if not isinstance(ids, list):
                raise RuntimeError("Recent call index unavailable")
            calls = []
            for call_id in ids:
                if not isinstance(call_id, str):
                    continue
                call = self.get_call(call_id)
                if call:
                    calls.append(call)
            return calls
        if is_serverless_runtime():
            raise RuntimeError("Recent call index requires Redis")
        return self.list_calls(limit)

    def list_receptionist_messages(self) -> List[Dict[str, Any]]:
        """Return the newest 50 captured receptionist messages from shared call state."""
        if not (settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN):
            if is_serverless_runtime():
                raise RuntimeError("Shared Redis message storage is required")
            messages = []
            for call in self.list_calls(50):
                message = (call.get("extracted_data") or {}).get("save_receptionist_message")
                if isinstance(message, dict) and message:
                    messages.append({
                        "call_id": call.get("id"),
                        "started_at": call.get("started_at"),
                        "message": message,
                    })
            return messages
        script = """
        local ids = redis.call('ZREVRANGEBYSCORE', KEYS[1], '+inf', ARGV[1], 'LIMIT', 0, 50)
        local messages = {}
        for _, id in ipairs(ids) do
          local raw = redis.call('GET', 'apex:call:' .. id)
          if raw then
            local call = cjson.decode(raw).call
            local message = call.extracted_data and call.extracted_data.save_receptionist_message
            if type(message) == 'table' and next(message) then
              table.insert(messages, cjson.encode({
                call_id = id, started_at = call.started_at, message = message
              }))
            end
          end
        end
        return messages
        """
        cutoff = str(int(time.time()) - 86400)
        messages = self._upstash_cmd(["EVAL", script, "1", "apex:receptionist_messages", cutoff])
        if not isinstance(messages, list):
            raise RuntimeError("Message storage returned an invalid response")
        return [json.loads(message) for message in messages]

    def list_calls(self, limit: int = 50) -> List[Dict[str, Any]]:
        if self.uses_shared_state():
            raise RuntimeError("Call listing requires a durable indexed store; not implemented")
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT c.*, a.name as assistant_name 
            FROM calls c
            LEFT JOIN assistants a ON c.assistant_id = a.id
            ORDER BY c.created_at DESC LIMIT ?
            """, (limit,))
            results = []
            for row in cursor.fetchall():
                d = dict(row)
                d["dynamic_vars_applied"] = json.loads(d["dynamic_vars_applied"]) if d["dynamic_vars_applied"] else {}
                d["extracted_data"] = json.loads(d["extracted_data"]) if d["extracted_data"] else {}
                results.append(d)
            return results

    def add_transcript_message(self, call_id: str, speaker: str, message: str, latency_ms: int = 0):
        if self.uses_shared_state():
            self._atomic_update_state(call_id, transcript={"speaker": speaker, "message": message, "latency_ms": latency_ms, "timestamp": datetime.utcnow().isoformat()})
            return
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO transcripts (call_id, speaker, message, latency_ms)
            VALUES (?, ?, ?, ?)
            """, (call_id, speaker, message, latency_ms))
            conn.commit()

    def get_call_transcripts(self, call_id: str) -> List[Dict[str, Any]]:
        if self.uses_shared_state():
            state = self.load_durable_call_state(call_id)
            return state.get("transcripts", []) if state else []
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM transcripts WHERE call_id = ? ORDER BY id ASC", (call_id,))
            return [dict(r) for r in cursor.fetchall()]

    def count_active_calls(self) -> int:
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            # In multi-slot mode the slots are a sorted set, so counting them matters.
            return len(self.active_slot_ids())
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) as cnt FROM calls WHERE status IN ('ringing', 'in-progress')")
            row = cursor.fetchone()
            return int(row["cnt"]) if row else 0

    def get_monthly_spend(self) -> float:
        month_key = datetime.utcnow().strftime("%Y-%m")
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            spend_raw = self._upstash_cmd(["GET", f"apex:spend:{month_key}"])
            if spend_raw is not None:
                return round(float(spend_raw), 4)
        # Serverless skips local schema creation and its disk is read-only.
        # Do not open SQLite there; the caller shows an empty spend instead of HTTP 500.
        if is_serverless_runtime():
            raise RuntimeError("Shared Redis is not configured")
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COALESCE(SUM(cost_total), 0.0) as total FROM calls")
            row = cursor.fetchone()
            return round(float(row["total"]), 4) if row else 0.0
