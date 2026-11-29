"""Regression tests for each independent-acceptance (Tink) finding.

Every test here reproduces a specific reported probe. Each is written so that
deliberately breaking the corresponding control makes it fail — that property is
verified separately by the mutation harness in `probes/mutate_controls.py`.

Findings covered:
  1. Reserve override bypass (APEX_MAX_CALL_RESERVE_USD below the ceiling)
  2. Repeated 600,000-character dispatch
  3. Fresh-process initialization determinism / circular import
  4. Invalid financial configuration must fail closed, not substitute a minimum
  5. 5,000-second stale call
  6. Excessive carrier callback
  7. Cumulative per-call usage accounting (chars, tokens, STT seconds, ops)
  8. Overage recorded, not dropped
  9. Single authoritative budget (CAD authoritative, USD derived)
 10. No carrier-native duration bound => live admission disabled
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PY = sys.executable


@pytest.fixture(autouse=True)
def _isolate_env():
    """Scrub budget/ceiling env this module sets so sibling suites are unaffected.

    Other suites mutate the shared settings singleton at import and leave APEX_*/
    MONTHLY_*/BUDGET_* variables behind, which made these tests pass alone and fail in a
    whole-tree run. Each test builds its own subprocess with a clean environment anyway;
    this fixture protects the in-process ones.
    """
    prefix = ("APEX_", "MONTHLY_", "BUDGET_", "MAX_", "MIN_", "RATE_", "FX_", "CARRIER_",
              "UPSTASH_", "TURSO_")
    saved = {k: v for k, v in os.environ.items() if k.startswith(prefix)}
    yield
    for k in [k for k in os.environ if k.startswith(prefix)]:
        os.environ.pop(k, None)
    os.environ.update(saved)


def _run(code: str, env: dict | None = None) -> subprocess.CompletedProcess:
    base = {k: v for k, v in os.environ.items()
            if not k.startswith(("APEX_", "MONTHLY_", "BUDGET_", "MAX_", "MIN_", "RATE_", "FX_", "CARRIER_"))}
    base["VERCEL"] = "1"
    if env:
        base.update(env)
    return subprocess.run([PY, "-c", code], capture_output=True, text=True, cwd=str(REPO), env=base)


def _local_ledger():
    """A ledger forced onto the in-process path, independent of ambient Redis env.

    Sibling fixtures set UPSTASH_REDIS_REST_URL, which would otherwise send these unit
    tests down the durable branch and fail on a fake DB that has no HTTP client.
    """
    import usage_ledger as ul

    class FakeDB:
        ACCOUNTING_TTL_SECONDS = 60
        def note_ops_error(self, code):
            self.last_error = code
        def _upstash_cmd(self, *a, **k):
            raise AssertionError("durable path used in a local ledger test")

    ledger = ul.UsageLedger(FakeDB())
    ledger._durable = lambda: False
    return ledger


# ---------------------------------------------------------------------------
# 1. Reserve override bypass
# ---------------------------------------------------------------------------

def test_reserve_override_cannot_go_below_the_ceiling():
    """APEX_MAX_CALL_RESERVE_USD must not be able to lower the reservation."""
    out = _run(
        "from app import db;r,e=db._call_reserve_usd();"
        "from voice_engine import VoiceEngine as V;from config import settings;"
        "print(r,e,V.calculate_call_cost_ceiling(settings.MAX_CALL_DURATION_SECONDS)['cost_total_max'])",
        {"APEX_MAX_CALL_RESERVE_USD": "0.01"},
    )
    assert out.returncode == 0, out.stderr[-500:]
    reserve, err, ceiling = out.stdout.split()
    assert err == "None", f"unexpected error: {err}"
    assert float(reserve) >= float(ceiling) - 1e-6, (
        f"override lowered the reservation to {reserve} against a {ceiling} ceiling"
    )


def test_reserve_override_may_only_raise():
    out = _run(
        "from app import db;r,e=db._call_reserve_usd();print(r,e)",
        {"APEX_MAX_CALL_RESERVE_USD": "3.40"},
    )
    reserve, err = out.stdout.split()
    assert err == "None"
    assert float(reserve) >= 3.40 - 1e-6, "a larger override should be honoured"


# ---------------------------------------------------------------------------
# 2. Repeated 600,000-character dispatch
# ---------------------------------------------------------------------------

def test_600k_character_dispatch_is_bounded():
    """A 600,000-character reply must be truncated before dispatch, every time.

    Behavioural, not structural: it calls create_voice_clip with a fake synthesizer and
    asserts what the provider would actually have received. A source-text check would
    still pass if the guard were present but ineffective.
    """
    code = """
import app
from config import settings

seen = []
class FakeEngine:
    elevenlabs_key = "test"
    def synthesize_speech_elevenlabs(self, text, voice_id=None, usage=None, call_id=None, **kw):
        seen.append(len(text))
        return b"audio"

class FakeDB:
    def create_tts_clip(self, text, voice_id=None, ttl_seconds=None):
        return "clip1"
    def cache_tts_audio(self, clip_id, audio):
        return True
    def note_ops_error(self, code):
        pass

app.voice_engine = FakeEngine()
app.db = FakeDB()
app.settings.use_carrier_speech = lambda: False
app.create_voice_clip("x" * 600000, None, call_id="c1")
print(seen[0], settings.MAX_TTS_CHARS_PER_CALL)
"""
    out = _run(code)
    assert out.returncode == 0, out.stderr[-600:]
    sent, limit = (int(x) for x in out.stdout.split())
    assert sent == limit, f"provider would receive {sent} chars, limit is {limit}"
    assert sent <= 30000


def test_repeated_oversized_dispatch_cannot_escalate():
    """Two oversized replies must both be bounded to the same limit."""
    code = """
import app
from config import settings

seen = []
class FakeEngine:
    elevenlabs_key = "test"
    def synthesize_speech_elevenlabs(self, text, voice_id=None, usage=None, call_id=None, **kw):
        seen.append(len(text))
        return b"audio"

class FakeDB:
    def create_tts_clip(self, text, voice_id=None, ttl_seconds=None):
        return "clip1"
    def cache_tts_audio(self, clip_id, audio):
        return True
    def note_ops_error(self, code):
        pass

app.voice_engine = FakeEngine()
app.db = FakeDB()
app.settings.use_carrier_speech = lambda: False
for _ in range(2):
    app.create_voice_clip("y" * 600000, None, call_id="c2")
print(seen[0], seen[1], settings.MAX_TTS_CHARS_PER_CALL)
"""
    out = _run(code)
    assert out.returncode == 0, out.stderr[-600:]
    first, second, limit = (int(x) for x in out.stdout.split())
    assert first == second == limit


# ---------------------------------------------------------------------------
# 3. Fresh-process determinism / circular import
# ---------------------------------------------------------------------------

def test_module_settings_equal_fresh_instance():
    """config.settings must match AppSettings() in a fresh process, in any import order."""
    for order in ("import config", "import voice_engine, config"):
        out = _run(f"{order};print(config.settings.MAX_CALL_DURATION_SECONDS,"
                   "config.AppSettings().MAX_CALL_DURATION_SECONDS)")
        assert out.returncode == 0, out.stderr[-400:]
        a, b = out.stdout.split()
        assert a == b, f"import order {order!r}: module={a} fresh={b}"


def test_config_imports_without_voice_engine():
    """config must not require voice_engine to initialise (the cycle's root cause)."""
    out = _run("import config;print('ok')")
    assert out.returncode == 0, out.stderr[-400:]
    assert "ok" in out.stdout


# ---------------------------------------------------------------------------
# 4. Invalid configuration fails closed
# ---------------------------------------------------------------------------

def test_unaffordable_budget_yields_zero_duration():
    out = _run("import config;print(config.settings.MAX_CALL_DURATION_SECONDS)",
               {"MONTHLY_BUDGET_LIMIT_CAD": "0.014"})
    assert out.returncode == 0, out.stderr[-300:]
    assert int(out.stdout.strip()) == 0, "an unaffordable budget must refuse, not substitute"


def test_zero_budget_refuses_admission():
    out = _run("from app import db;print(db._call_reserve_usd())",
               {"MONTHLY_BUDGET_LIMIT_CAD": "0.0"})
    assert out.returncode == 0, out.stderr[-300:]
    reserve, err = out.stdout.strip().strip("()").split(",", 1)
    assert reserve.strip() == "None" and err.strip() != "None"


# ---------------------------------------------------------------------------
# 5. 5,000-second stale call
# ---------------------------------------------------------------------------

def test_5000s_stale_call_cannot_settle_beyond_the_cap():
    """A stale sweep must not settle a call longer than cap + grace."""
    from app import apply_call_settlement
    from config import settings
    cap = settings.MAX_CALL_DURATION_SECONDS + settings.STALE_SETTLEMENT_GRACE_SECONDS
    with pytest.raises(ValueError):
        apply_call_settlement("probe-stale-5000", 5000, "stale_estimate")
    assert 5000 > cap


# ---------------------------------------------------------------------------
# 6. Excessive carrier callback
# ---------------------------------------------------------------------------

def test_excessive_carrier_callback_is_rejected():
    from app import apply_call_settlement
    from config import settings
    cap = settings.MAX_CALL_DURATION_SECONDS + settings.STALE_SETTLEMENT_GRACE_SECONDS
    for source in ("carrier", "stale_estimate", "manual"):
        with pytest.raises(ValueError):
            apply_call_settlement("probe-big", cap + 1, source)


# ---------------------------------------------------------------------------
# 7. Cumulative per-call usage accounting
# ---------------------------------------------------------------------------

def test_usage_is_cumulative_and_atomic():
    from usage_ledger import UsageLedger, KIND_TTS_CHARS
    class FakeDB:
        ACCOUNTING_TTL_SECONDS = 60
        def _upstash_cmd(self, *a, **k):
            raise AssertionError("durable path used; clear UPSTASH env")
    ledger = _local_ledger()
    ledger.record("call-u1", KIND_TTS_CHARS, 100)
    ledger.record("call-u1", KIND_TTS_CHARS, 250)
    assert ledger.get("call-u1")[KIND_TTS_CHARS] == 350.0


def test_usage_records_every_billable_kind():
    from usage_ledger import (UsageLedger, KIND_TTS_CHARS, KIND_LLM_TOKENS,
                              KIND_STT_SECONDS, KIND_OPS)
    class FakeDB:
        ACCOUNTING_TTL_SECONDS = 60
        def _upstash_cmd(self, *a, **k):
            raise AssertionError("durable path used; clear UPSTASH env")
    ledger = _local_ledger()
    for kind, amount in ((KIND_TTS_CHARS, 500), (KIND_LLM_TOKENS, 1200),
                         (KIND_STT_SECONDS, 42), (KIND_OPS, 3)):
        ledger.record("call-u2", kind, amount)
    u = ledger.get("call-u2")
    assert u[KIND_TTS_CHARS] == 500.0
    assert u[KIND_LLM_TOKENS] == 1200.0
    assert u[KIND_STT_SECONDS] == 42.0
    assert u[KIND_OPS] == 3.0


def test_usage_rejects_negative_increment():
    """A negative increment would let spend be hidden by decrementing the ledger."""
    from usage_ledger import UsageLedger, KIND_TTS_CHARS
    class FakeDB:
        ACCOUNTING_TTL_SECONDS = 60
        def _upstash_cmd(self, *a, **k):
            raise AssertionError("durable path used; clear UPSTASH env")
    ledger = _local_ledger()
    with pytest.raises(ValueError):
        ledger.record("call-u3", KIND_TTS_CHARS, -100)


def test_usage_rejects_unknown_kind():
    from usage_ledger import UsageLedger
    class FakeDB:
        ACCOUNTING_TTL_SECONDS = 60
    with pytest.raises(ValueError):
        UsageLedger(FakeDB()).record("call-u4", "made_up_kind", 1)


def test_retry_increments_again_because_a_retry_is_billable():
    from usage_ledger import UsageLedger, KIND_TTS_CHARS
    class FakeDB:
        ACCOUNTING_TTL_SECONDS = 60
        def _upstash_cmd(self, *a, **k):
            raise AssertionError("durable path used; clear UPSTASH env")
    ledger = _local_ledger()
    for _ in range(3):  # three attempts of the same text
        ledger.record("call-u5", KIND_TTS_CHARS, 100)
    assert ledger.get("call-u5")[KIND_TTS_CHARS] == 300.0, (
        "a retry must increment again; undercounting retries is how spend escapes"
    )


# ---------------------------------------------------------------------------
# 8. Overage is recorded, not dropped
# ---------------------------------------------------------------------------

def test_overage_is_recorded_not_swallowed():
    import importlib
    import usage_ledger as _ul
    importlib.reload(_ul)
    from usage_ledger import UsageLedger
    ledger = _local_ledger()
    ledger.record_overage("call-o1", 0.42)
    assert ledger.get("call-o1")["overage_usd"] == pytest.approx(0.42)


# ---------------------------------------------------------------------------
# 9. Single authoritative budget
# ---------------------------------------------------------------------------

def test_usd_budget_is_derived_from_cad():
    out = _run("import config;s=config.settings;"
               "print(s.MONTHLY_BUDGET_LIMIT_CAD,s.MONTHLY_BUDGET_LIMIT_USD,s.BUDGET_FX_WORST_CASE_USD_CAD)")
    cad, usd, fx = (float(x) for x in out.stdout.split())
    assert abs(usd * fx - cad) < 0.02, f"USD {usd} x FX {fx} != CAD {cad}"


def test_usd_budget_cannot_be_set_independently():
    """MONTHLY_BUDGET_LIMIT_USD must be ignored, so USD and CAD cannot drift apart."""
    out = _run("import config;print(config.settings.MONTHLY_BUDGET_LIMIT_USD)",
               {"MONTHLY_BUDGET_LIMIT_USD": "99.00"})
    assert float(out.stdout.strip()) < 10, "USD cap was read from the environment"


def test_cad_cap_uses_floor_and_never_accepts_a_weaker_fx_rate():
    out = _run("import config;s=config.settings;"
               "print(s.MONTHLY_BUDGET_LIMIT_USD,s.BUDGET_FX_WORST_CASE_USD_CAD)",
               {"MONTHLY_BUDGET_LIMIT_CAD": "1.00",
                "BUDGET_FX_WORST_CASE_USD_CAD": "1.44"})
    usd, fx = (float(value) for value in out.stdout.split())
    assert usd == 0.69  # 1 / 1.44 = 0.6944; round() would overstate.
    assert usd * fx <= 1.00
    weak = _run("import config;s=config.settings;"
                "print(s.MONTHLY_BUDGET_LIMIT_USD,s.BUDGET_FX_WORST_CASE_USD_CAD)",
                {"BUDGET_FX_WORST_CASE_USD_CAD": "0.01"})
    weak_usd, weak_fx = (float(value) for value in weak.stdout.split())
    assert weak_fx >= 1.40 and weak_usd <= 3.57


# ---------------------------------------------------------------------------
# 10. No carrier-native bound => live admission disabled
# ---------------------------------------------------------------------------

def test_live_calls_disabled_without_carrier_enforcement():
    out = _run("import config;print(config.settings.carrier_enforces_duration())")
    assert out.stdout.strip() == "False", "carrier enforcement must default to absent"


def test_live_calls_possible_requires_carrier_enforcement():
    code = """
import config
s = config.AppSettings()
s.STAGING = False
s.TELEPHONY_PROVIDER = "signalwire"
s.RECEPTIONIST_ENABLED = True
s.MONTHLY_BUDGET_LIMIT_USD = 3.57
s.CARRIER_DURATION_ENFORCEMENT = "none"
assert s.carrier_enforces_duration() is False
print("blocked")
"""
    out = _run(code)
    assert "blocked" in out.stdout


def test_dial_leg_setting_cannot_unlock_gather_calls():
    """A Dial timeLimit does not bound a Gather based whole call."""
    out = _run("import config;s=config.AppSettings();"
               "s.CARRIER_DURATION_ENFORCEMENT='dial-timelimit';"
               "print(s.carrier_enforces_duration())")
    assert out.returncode == 0, out.stderr[-300:]
    assert out.stdout.strip() == "False"


def test_production_webhook_refuses_without_carrier_bound():
    """The admission route itself must refuse before making a reservation."""
    from app import handle_signalwire_inbound_or_connect, db, settings
    from unittest.mock import patch
    with patch.object(settings, "APEX_ENVIRONMENT", "production"), patch.object(
        settings, "STAGING", False
    ), patch.object(settings, "CARRIER_DURATION_ENFORCEMENT", "dial-timelimit"), patch.object(
        db, "try_acquire_call_slot", side_effect=AssertionError("admission reached")
    ):
        cxml = handle_signalwire_inbound_or_connect({"CallSid": "CA-offline"}, {})
    assert "<Hangup" in cxml


def test_tts_dispatch_budget_is_cumulative():
    from usage_ledger import KIND_TTS_CHARS
    from config import settings
    ledger = _local_ledger()
    cap = min(settings.MAX_TTS_CHARS_PER_CALL,
              int(settings.MAX_TTS_CHARS_PER_MINUTE *
                  max(settings.MAX_CALL_DURATION_SECONDS / 60.0, 0.1)))
    assert ledger.record_tts_dispatch("call-bounded", cap - 1)
    assert not ledger.record_tts_dispatch("call-bounded", 2)
    assert ledger.record_tts_dispatch("call-bounded", 1)
    assert ledger.get("call-bounded")[KIND_TTS_CHARS] == cap


def test_usage_cost_prices_llm_tokens_once():
    from config import settings
    from usage_ledger import KIND_LLM_TOKENS
    ledger = _local_ledger()
    ledger.record("call-llm", KIND_LLM_TOKENS, 1000)
    assert ledger.cost_usd("call-llm") == pytest.approx(settings.RATE_LLM_USD)


def test_tts_accounting_failure_prevents_provider_dispatch():
    from voice_engine import VoiceEngine
    from unittest.mock import patch
    engine = VoiceEngine()
    engine.elevenlabs_key = "offline-test-key"
    class BrokenLedger:
        def record_tts_dispatch(self, call_id, characters):
            raise RuntimeError("ledger unavailable")
    with patch("urllib.request.urlopen", side_effect=AssertionError("provider contacted")):
        assert engine.synthesize_speech_elevenlabs(
            "hello", usage=BrokenLedger(), call_id="CA-no-accounting"
        ) is None
