"""
Configuration for ApexVoice AI (Vercel Serverless + SignalWire + ElevenLabs + Hugging Face)
All secrets are read strictly from environment variables and never exposed via API responses.
"""
import json
import math
import os

def is_serverless_runtime() -> bool:
    """True where the filesystem is ephemeral per invocation (Vercel, Cloudflare Workers).

    These runtimes must not treat local SQLite or instance memory as durable state.
    """
    return bool(os.getenv("VERCEL") or os.getenv("CLOUDFLARE_WORKERS"))

def is_hosted_runtime() -> bool:
    """True for any real deployment, including long-lived containers (Oracle, Render, Docker).

    A container keeps its filesystem between requests, so local SQLite can be durable
    when a persistent volume is mounted. Serverless runtimes are always hosted.
    """
    return is_serverless_runtime() or os.getenv("APEX_HOSTED", "").strip().lower() in ("1", "true", "yes")

def _bounded_int(name: str, default: int, low: int, high: int) -> int:
    """Read an integer setting. Bad or out-of-range values fall back, never crash or go unbounded."""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        return default
    return max(low, min(high, value))


def _tenant_overrides(raw: str) -> dict:
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    out = {}
    for key, value in parsed.items():
        if isinstance(key, str) and isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 50:
            out[key] = value
    return out


class AppSettings:
    def __init__(self):
        self.HOST: str = os.getenv("HOST", "0.0.0.0")
        self.PORT: int = int(os.getenv("PORT", "8080"))
        vercel_url = os.getenv("VERCEL_PROJECT_PRODUCTION_URL") or os.getenv("VERCEL_URL")
        default_pub = f"https://{vercel_url}" if vercel_url else "http://localhost:8080"
        self.PUBLIC_URL: str = os.getenv("PUBLIC_URL", default_pub)
        
        self.DEFAULT_TELEPHONY_PROVIDER: str = "signalwire"
        
        # SignalWire Configuration (Harbour and Main)
        self.SIGNALWIRE_SPACE_URL: str = os.getenv("SIGNALWIRE_SPACE_URL", "harbour-and-main.signalwire.com")
        self.SIGNALWIRE_PROJECT_ID: str = os.getenv("SIGNALWIRE_PROJECT_ID", "")
        self.SIGNALWIRE_API_TOKEN: str = os.getenv("SIGNALWIRE_API_TOKEN", "")
        self.SIGNALWIRE_SIGNING_KEY: str = os.getenv("SIGNALWIRE_SIGNING_KEY", "")
        self.SIGNALWIRE_PHONE_NUMBER: str = os.getenv("SIGNALWIRE_PHONE_NUMBER", "+12267732234")
        # SignalWire inventory ID is used for number administration, not call authentication.
        self.SIGNALWIRE_PHONE_NUMBER_ID: str = os.getenv(
            "SIGNALWIRE_PHONE_NUMBER_ID", "8f935d8b-bd61-457b-b421-edddfef247ea"
        )
        self.INBOUND_ASSISTANT_ID: str = os.getenv("INBOUND_ASSISTANT_ID", "tpl_hm_receptionist")
        # Disable unauthorized selection of a different assistant from a public webhook URL.
        self.ALLOW_INBOUND_ASSISTANT_OVERRIDE: bool = os.getenv("ALLOW_INBOUND_ASSISTANT_OVERRIDE", "false").lower() == "true"
        self.REQUIRE_MATCHING_INBOUND_NUMBER: bool = os.getenv("REQUIRE_MATCHING_INBOUND_NUMBER", "true").lower() == "true"
        self.RECEPTIONIST_BUSINESS_NAME: str = os.getenv("RECEPTIONIST_BUSINESS_NAME", "Harbour & Main")
        # External scheduler must be configured separately. Never assume a scheduler exists.
        self.CRON_SECRET: str = os.getenv("CRON_SECRET", "")
        self.RECEPTIONIST_ENABLED: bool = os.getenv("RECEPTIONIST_ENABLED", "false").lower() == "true"
        # Enforce webhook signature verification (enabled by default in production)
        # Production cannot disable provider-authenticated webhooks by mistake.
        self.ENFORCE_WEBHOOK_SIGNATURE: bool = is_hosted_runtime() or os.getenv("ENFORCE_WEBHOOK_SIGNATURE", "true").lower() == "true"
        
        # ElevenLabs Configuration
        self.ELEVENLABS_API_KEY: str = os.getenv("ELEVENLABS_API_KEY", "")
        self.ELEVENLABS_DEFAULT_VOICE_ID: str = os.getenv("ELEVENLABS_DEFAULT_VOICE_ID", "21m00Tcm4TlvDq8ikWAM")  # Rachel
        self.ELEVENLABS_MODEL_ID: str = os.getenv("ELEVENLABS_MODEL_ID", "eleven_turbo_v2_5")
        
        # Hugging Face Inference Providers Router (2026 Current Supported Endpoint & Model)
        self.HUGGINGFACE_API_KEY: str = os.getenv("HUGGINGFACE_API_KEY", "")
        self.HUGGINGFACE_ROUTER_URL: str = os.getenv(
            "HUGGINGFACE_ROUTER_URL",
            "https://router.huggingface.co/v1/chat/completions"
        )
        self.HUGGINGFACE_LLM_MODEL: str = os.getenv(
            "HUGGINGFACE_LLM_MODEL",
            "meta-llama/Llama-3.1-8B-Instruct"
        )
        
        # Durable Serverless Storage Providers (Upstash Redis / Vercel KV or Turso Cloud HTTP SQLite)
        self.UPSTASH_REDIS_REST_URL: str = os.getenv("UPSTASH_REDIS_REST_URL") or os.getenv("KV_REST_API_URL", "")
        self.UPSTASH_REDIS_REST_TOKEN: str = os.getenv("UPSTASH_REDIS_REST_TOKEN") or os.getenv("KV_REST_API_TOKEN", "")
        self.TURSO_DATABASE_URL: str = os.getenv("TURSO_DATABASE_URL", "")
        self.TURSO_AUTH_TOKEN: str = os.getenv("TURSO_AUTH_TOKEN", "")
        
        # Hard Budget, Concurrency, Duration & Outbound Lock Guardrails
        # Platform-wide ceiling on simultaneous calls across every tenant. Default 1 keeps the
        # original single-slot behaviour. Values above 1 switch admission to a multi-slot set;
        # change it only while no call is active (see docs/PHASE2_REMEDIATION.md).
        self.MAX_CONCURRENT_CALLS: int = _bounded_int("MAX_CONCURRENT_CALLS", 1, 1, 50)
        # Per-tenant ceiling. A tenant can never exceed the platform ceiling, and holding its
        # own slots never blocks another tenant.
        self.TENANT_MAX_CONCURRENT_CALLS: int = _bounded_int("TENANT_MAX_CONCURRENT_CALLS", 1, 1, 50)
        # Optional operator-set per-tenant ceilings, e.g. {"ten_abc": 3}. Set in the environment,
        # never from tenant-editable configuration, so a customer cannot raise its own limit.
        self.TENANT_CONCURRENCY_OVERRIDES: dict = _tenant_overrides(os.getenv("TENANT_CONCURRENCY_OVERRIDES", ""))
        # Login throttling for the customer API.
        self.LOGIN_MAX_FAILURES_PER_EMAIL: int = _bounded_int("LOGIN_MAX_FAILURES_PER_EMAIL", 8, 1, 1000)
        self.LOGIN_MAX_FAILURES_PER_IP: int = _bounded_int("LOGIN_MAX_FAILURES_PER_IP", 30, 1, 10000)
        self.LOGIN_THROTTLE_WINDOW_SECONDS: int = _bounded_int("LOGIN_THROTTLE_WINDOW_SECONDS", 900, 30, 86400)
        # Name spoken as the owner on the single-business line only. Tenant calls never use it.
        self.RECEPTIONIST_OWNER_NAME: str = os.getenv("RECEPTIONIST_OWNER_NAME", "Josh Stebs")
        # Requested ceiling on call length. The EFFECTIVE value is derived below: it is
        # lowered automatically so the worst-case charge for one call always fits inside
        # the budget. A duration that cannot be reserved must not be allowed to run.
        #
        # Default 1140s (19 min) is a starting proposal, not a guarantee. At the shipped
        # $5 CAD budget it does NOT fit (ceiling 3.7917 USD vs 3.57 USD available), so the
        # derivation reduces it further -- currently to 1073s. That is the intended
        # behaviour: this number states intent, and _resolve_effective_duration states
        # what is affordable.
        self.REQUESTED_MAX_CALL_DURATION_SECONDS: int = int(os.getenv("MAX_CALL_DURATION_SECONDS", "1140"))
        # Hard bound on characters sent to TTS in one call. TTS is billed per character,
        # so without a bound the maximum possible charge for a call is not knowable and no
        # reservation can be a true ceiling.
        self.MAX_TTS_CHARS_PER_CALL: int = max(1000, int(os.getenv("MAX_TTS_CHARS_PER_CALL", "30000")))
        # Upper bound on characters per call-minute used for the reserve CEILING (the
        # average 425 is used for the expected charge). A fast talker or long prompts push
        # past the average; the ceiling must use the high figure or the reservation is an
        # estimate rather than a bound.
        self.MAX_TTS_CHARS_PER_MINUTE: int = max(int(os.getenv("MAX_TTS_CHARS_PER_MINUTE", "900")), 1)
        # Minimum call length worth admitting at all. Below this the receptionist cannot
        # complete a greeting and take a message, so refusing is more honest than
        # admitting a call that cannot function.
        self.MIN_CALL_DURATION_SECONDS: int = max(int(os.getenv("MIN_CALL_DURATION_SECONDS", "60")), 1)
        # Whether the CARRIER can enforce a hard whole-call duration bound.
        #
        # This is the difference between a bound and a promise. SignalWire LaML has no
        # native whole-call time limit for a Gather-based flow: <Dial timeLimit> applies
        # only to a dialed leg, and <Gather timeout> bounds one turn. Enforcement today
        # is a ~5s watchdog plus the settle-time cap, i.e. application-side only, and a
        # watchdog can always overshoot by one interval.
        #
        # Values:
        #   "none"            -- no carrier-native bound. Live admission stays disabled.
        #   "dial-timelimit"  -- a carrier-native bound exists and is applied per leg.
        # Anything unrecognised falls back to "none", because guessing that enforcement
        # exists is exactly how an unbounded call gets admitted.
        _carrier_enforcement = os.getenv("CARRIER_DURATION_ENFORCEMENT", "none").strip().lower()
        self.CARRIER_DURATION_ENFORCEMENT: str = (
            _carrier_enforcement if _carrier_enforcement in ("none", "dial-timelimit") else "none"
        )
        self.RATE_TELEPHONY_SIGNALWIRE_USD: float = float(os.getenv("RATE_TELEPHONY_SIGNALWIRE_USD", "0.0066"))
        self.RATE_STT_USD: float = float(os.getenv("RATE_STT_USD", "0.01118"))
        self.RATE_LLM_USD: float = float(os.getenv("RATE_LLM_USD", "0.005"))
        self.ELEVENLABS_USD_PER_1000_CHARS: float = float(os.getenv("ELEVENLABS_USD_PER_1000_CHARS", "0.18"))
        self.FX_BUFFER_FACTOR: float = float(os.getenv("FX_BUFFER_FACTOR", "1.08"))
        try:
            grace = int(os.getenv("STALE_SETTLEMENT_GRACE_SECONDS", "300"))
        except (TypeError, ValueError):
            grace = 300
        # Wait this long after the hard cap before a missing status callback is settled once.
        self.STALE_SETTLEMENT_GRACE_SECONDS: int = max(60, min(grace, 3600))
        # Spend ceiling, held in CAD because that is what was approved and what
        # customers are quoted. The admission path debits USD-denominated model
        # costs, so the CAD figure is converted once here rather than comparing a
        # USD spend counter against the raw CAD number.
        #
        # The live pilot ceiling is $5.00 CAD (docs/LIVE_PILOT_PROPOSAL.md). At the
        # audited rate (voice/cost_model.json meta.fx_usd_cad = 1.36) that is
        # 3.6765 USD. The default is sized from a WORST-CASE rate of 1.40, not the
        # current 1.36, so FX drift plus card/processor fees cannot push real spend
        # past the approved CAD ceiling. 5.00 / 1.40 = 3.5714, floored to 3.57 USD,
        # which is 4.86 CAD at today's rate and stays at or under 5.00 CAD to 1.40.
        # ONE AUTHORITATIVE BUDGET: the CAD ceiling.
        #
        # The approved figure is $5.00 CAD. The admission path debits USD model costs, so
        # the USD cap is DERIVED from the CAD figure at the worst-case FX rate, never set
        # independently. MONTHLY_BUDGET_LIMIT_USD is no longer readable from the
        # environment: allowing it let USD and CAD drift apart, which is how a CAD
        # ceiling silently became a USD one. It is retained as a computed attribute
        # because several call sites read it, but it cannot be configured.
        _AUDITED_FX_USD_CAD = 1.36
        _WORST_CASE_FX_USD_CAD = 1.40
        _PILOT_CEILING_CAD = 5.00
        self.MONTHLY_BUDGET_LIMIT_CAD: float = float(
            os.getenv("MONTHLY_BUDGET_LIMIT_CAD", f"{_PILOT_CEILING_CAD:.2f}")
        )
        self.BUDGET_FX_USD_CAD: float = float(
            os.getenv("BUDGET_FX_USD_CAD", f"{_AUDITED_FX_USD_CAD:.4f}")
        )
        try:
            configured_fx = float(os.getenv(
                "BUDGET_FX_WORST_CASE_USD_CAD", f"{_WORST_CASE_FX_USD_CAD:.4f}"))
        except ValueError:
            configured_fx = float("nan")
        # An operator may increase the conservative rate, never lower it.
        self.BUDGET_FX_WORST_CASE_USD_CAD: float = (
            max(configured_fx, _WORST_CASE_FX_USD_CAD)
            if math.isfinite(configured_fx) else float("nan")
        )
        # Floor to cents. round() can round upward and break the CAD inequality.
        self.MONTHLY_BUDGET_LIMIT_USD: float = (
            math.floor(self.MONTHLY_BUDGET_LIMIT_CAD /
                       self.BUDGET_FX_WORST_CASE_USD_CAD * 100) / 100
            if math.isfinite(self.MONTHLY_BUDGET_LIMIT_CAD)
            and self.MONTHLY_BUDGET_LIMIT_CAD > 0
            and math.isfinite(self.BUDGET_FX_WORST_CASE_USD_CAD)
            else 0.0
        )
        self.TTS_CLIP_TTL_SECONDS: int = int(os.getenv("TTS_CLIP_TTL_SECONDS", "120"))  # Short-lived 120s TTL
        self.HTTP_UPSTREAM_TIMEOUT_SECONDS: float = float(os.getenv("HTTP_UPSTREAM_TIMEOUT_SECONDS", "5.5"))

        environment = os.getenv("APEX_ENVIRONMENT", "production" if is_hosted_runtime() else "local").strip().lower()
        self.APEX_ENVIRONMENT: str = environment if environment in ("local", "staging", "production") else "local"
        self.STAGING: bool = self.APEX_ENVIRONMENT == "staging"
        # Staging spend is fixed in code. MONTHLY_BUDGET_LIMIT_USD cannot raise it.
        if self.STAGING:
            self.MONTHLY_BUDGET_LIMIT_USD = 0.0
        provider = os.getenv("APEX_TELEPHONY_PROVIDER", "mock" if self.STAGING else "signalwire").strip().lower()
        self.TELEPHONY_PROVIDER: str = "mock" if self.STAGING or provider == "mock" else "signalwire"
        try:
            staging_rate = int(os.getenv("STAGING_WEBHOOK_RATE_LIMIT_PER_MINUTE", "10"))
        except (TypeError, ValueError):
            staging_rate = 10
        self.STAGING_WEBHOOK_RATE_LIMIT_PER_MINUTE: int = max(1, min(staging_rate, 60))
        # Resolve the affordable duration from the budget.
        #
        # Determinism matters more than convenience here. config is imported by
        # voice_engine at module scope, and this method needs voice_engine, so calling
        # into it during module initialisation creates a cycle: whichever module is
        # imported first wins and the other sees a partially built one. When that
        # happened the old code caught the exception and substituted MIN_CALL_DURATION,
        # so config.settings silently reported 60s while a fresh AppSettings() reported
        # 1073s -- a split-brain budget in a single process.
        #
        # The fix is to compute the rate arithmetic LOCALLY rather than importing
        # voice_engine here. These constants mirror VoiceEngine.CEILING_* and a test
        # asserts the two agree, so drift is caught rather than hidden.
        self.MAX_CALL_DURATION_SECONDS: int = self._resolve_effective_duration()
        try:
            interval = int(os.getenv("MAINTENANCE_INTERVAL_SECONDS", "60"))
        except (TypeError, ValueError):
            interval = 60
        self.MAINTENANCE_INTERVAL_SECONDS: int = max(15, min(interval, 300))
        # While a call approaches its cap the watchdog polls faster, which bounds
        # the overshoot to a few seconds instead of a full interval.
        try:
            active_interval = int(os.getenv("MAINTENANCE_ACTIVE_INTERVAL_SECONDS", "5"))
        except (TypeError, ValueError):
            active_interval = 5
        self.MAINTENANCE_ACTIVE_INTERVAL_SECONDS: int = max(1, min(active_interval, 60))
        self.AUTO_MAINTENANCE: bool = (
            os.getenv("AUTO_MAINTENANCE", "true" if is_hosted_runtime() and not is_serverless_runtime() else "false")
            .strip().lower() in ("1", "true", "yes")
        )
        self.OUTBOUND_NUMBER_ALLOWLIST: tuple = tuple(
            item.strip() for item in os.getenv("OUTBOUND_NUMBER_ALLOWLIST", "").split(",") if item.strip()
        )
        
        # Outbound calling is completely disabled. The allowlist cannot turn it on.
        self.OUTBOUND_CALLING_ENABLED: bool = False
        
        default_db = "/tmp/voice_agents.db" if is_serverless_runtime() else "voice_agents.db"
        self.DB_PATH: str = os.getenv("DB_PATH", default_db)

        # Multi-tenant routing. Off during rollout: while false, the legacy
        # single-business configuration below still drives calls.
        self.TENANCY_ENABLED: bool = os.getenv("TENANCY_ENABLED", "false").strip().lower() in ("1", "true", "yes")
        # Tenant metadata lives in its own store so a tenant delete can purge it
        # without touching operator call state.
        default_tenancy = "/tmp/tenancy.db" if is_serverless_runtime() else "tenancy.db"
        self.TENANCY_DB_PATH: str = os.getenv("TENANCY_DB_PATH", default_tenancy)
        try:
            session_ttl = int(os.getenv("SESSION_TTL_SECONDS", "43200"))
        except (TypeError, ValueError):
            session_ttl = 43200
        # The contract caps customer sessions at 12 hours.
        self.SESSION_TTL_SECONDS: int = max(300, min(session_ttl, 43200))

    def _resolve_effective_duration(self) -> int:
        """Largest call length whose worst-case charge fits the budget.

        This is the fix for "clamping is not a ceiling". Rather than reserving a number
        smaller than the maximum exposure and hoping, the maximum exposure itself is
        reduced until it genuinely fits. The requested value is an upper bound on what
        this may return, never a promise that it will be honoured:

          - if the requested duration fits, it is kept unchanged;
          - if it does not, it is lowered to the largest duration that does;
          - if even MIN_CALL_DURATION_SECONDS does not fit, the result is 0, which callers
            must treat as "admission impossible" rather than "run anyway".

        The arithmetic is duplicated from VoiceEngine.calculate_call_cost_ceiling
        deliberately instead of imported. See the call site for why: importing
        voice_engine from here closes an import cycle and previously caused a silent
        fallback that made module-level settings disagree with a fresh instance.
        tests/test_config_determinism.py asserts the two implementations agree.
        """
        requested = max(1, int(getattr(self, "REQUESTED_MAX_CALL_DURATION_SECONDS", 1200)))
        budget = float(getattr(self, "MONTHLY_BUDGET_LIMIT_USD", 0) or 0)
        cad = float(getattr(self, "MONTHLY_BUDGET_LIMIT_CAD", 0) or 0)
        if cad <= 0:
            # A zero CAD ceiling is the explicit "no spend" state (staging). Keep the
            # requested duration so configuration reporting shows intent; admission
            # refuses separately because budget is also 0.
            return requested
        if budget <= 0:
            # A positive CAD ceiling that derives to 0 USD means the configured budget is
            # too small to buy anything. That must refuse, NOT fall back to the requested
            # duration: silently substituting a working duration here is exactly the
            # "invalid configuration fails open" defect this replaces.
            return 0
        fits = self.ceiling_max_duration(budget)
        effective = min(requested, fits)
        if effective < self.MIN_CALL_DURATION_SECONDS:
            # Cannot admit a usable call inside this budget. 0 means "refuse admission".
            return 0
        return effective

    def ceiling_cost_usd(self, duration_seconds: int) -> float:
        """Worst-case cost for a call of this duration. Mirrors VoiceEngine's ceiling."""
        minutes = max(duration_seconds / 60.0, 0.1)
        chars = min(minutes * self.MAX_TTS_CHARS_PER_MINUTE, self.MAX_TTS_CHARS_PER_CALL)
        tts = (self.ELEVENLABS_USD_PER_1000_CHARS / 1000.0) * chars
        other = (self.RATE_TELEPHONY_SIGNALWIRE_USD
                 + self.RATE_STT_USD + self.RATE_LLM_USD)
        return round((minutes * other + tts) * self.FX_BUFFER_FACTOR, 4)

    def ceiling_max_duration(self, budget_usd: float) -> int:
        """Largest whole-second duration whose ceiling fits the budget."""
        if budget_usd is None or not (budget_usd > 0):
            return 0
        lo, hi = 0, 3600
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.ceiling_cost_usd(mid) <= budget_usd:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def get_webhook_signing_key(self) -> str:
        """Returns the configured SignalWire Signing Key (or API Token fallback)."""
        return self.SIGNALWIRE_SIGNING_KEY or self.SIGNALWIRE_API_TOKEN

    def use_carrier_speech(self) -> bool:
        """Staging and the mock carrier speak with <Say> and do not call ElevenLabs."""
        if self.STAGING or self.TELEPHONY_PROVIDER == "mock":
            return True
        return os.getenv("APEX_TTS_PROVIDER", "elevenlabs").strip().lower() == "carrier"

    def inbound_live_calls_possible(self) -> bool:
        return (
            not self.STAGING
            and self.TELEPHONY_PROVIDER == "signalwire"
            and self.RECEPTIONIST_ENABLED
            and self.MONTHLY_BUDGET_LIMIT_USD > 0
            and self.durable_storage_usable()
            # A carrier-native duration bound must exist before live calls are allowed.
            # Callback-only and watchdog-only enforcement cannot bound a call: the
            # watchdog overshoots by one interval and a callback arrives after the spend
            # already happened. Without a carrier bound, admission stays disabled.
            and self.carrier_enforces_duration()
            and self.MAX_CALL_DURATION_SECONDS > 0
        )

    def carrier_enforces_duration(self) -> bool:
        """True only when the carrier itself bounds call length."""
        # This application uses Gather, not a Dial leg. A configured Dial timeLimit
        # does not constrain the whole call, so no current setting proves this bound.
        return False

    def durable_storage_backend(self) -> str:
        if self.UPSTASH_REDIS_REST_URL and self.UPSTASH_REDIS_REST_TOKEN:
            return "upstash_redis"
        if self.TURSO_DATABASE_URL and self.TURSO_AUTH_TOKEN:
            return "turso_libsql"
        return "local_sqlite"

    def durable_storage_usable(self) -> bool:
        """Whether call state written here survives the next request.

        Serverless filesystems are per-invocation, so only a remote store counts.
        A container keeps its filesystem, so SQLite on a mounted volume is durable.
        """
        backend = self.durable_storage_backend()
        if backend in ("upstash_redis", "turso_libsql"):
            return True
        return not is_serverless_runtime() and is_hosted_runtime()

    def call_state_store(self) -> str:
        """The store the running process actually uses for call state.

        Serverless runtimes are Redis-only. A hosted container without Redis uses
        SQLite on its own filesystem, which is only safe on a persistent volume.
        """
        if self.UPSTASH_REDIS_REST_URL and self.UPSTASH_REDIS_REST_TOKEN:
            return "upstash_redis"
        return "local_sqlite"

settings = AppSettings()


class LiveSettings:
    """Proxy that always reads the current `config.settings`.

    Consumer modules that write `from config import settings` capture whichever
    object existed at first import. Anything that reloads `config` (tests flipping
    TENANCY_ENABLED or pointing DB_PATH at a temp directory) replaces that object,
    so the captured copies go stale and silently keep using old paths and flags.

    Rebinding a module's `settings` to this proxy makes every attribute read resolve
    against the live instance, so a reload is honoured without editing each
    consumer's call sites. Assigning a concrete object back onto a module defeats it,
    which is why the test fixtures rebind through `install_live_settings` instead.
    """

    def __getattr__(self, name):
        return getattr(settings, name)


def install_live_settings(*modules):
    """Rebind each module's `settings` name to the live proxy."""
    proxy = LiveSettings()
    for module in modules:
        if module is not None:
            module.settings = proxy
    return proxy
