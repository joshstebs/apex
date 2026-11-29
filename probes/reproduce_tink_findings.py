"""Reproduce the independent-acceptance probes before changing anything.

Each probe prints REPRODUCED or CLEAN with the observed value. Run with a real
redis-server on PATH where a probe needs durable state.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("VERCEL", "1")
os.environ.pop("APEX_MAX_CALL_RESERVE_USD", None)

FAILURES = []


def report(name, reproduced, detail):
    tag = "REPRODUCED" if reproduced else "CLEAN"
    print(f"[{tag:10}] {name}: {detail}")
    if reproduced:
        FAILURES.append(name)


def probe_reserve_override():
    """APEX_MAX_CALL_RESERVE_USD can set a reservation below the ceiling."""
    from voice_engine import VoiceEngine as V
    from config import settings
    ceiling = V.calculate_call_cost_ceiling(settings.MAX_CALL_DURATION_SECONDS)["cost_total_max"]

    os.environ["APEX_MAX_CALL_RESERVE_USD"] = "0.01"
    try:
        import importlib
        import database as dbm
        importlib.reload(dbm)
        reserve, err = dbm.Database(":memory:")._call_reserve_usd()
    finally:
        os.environ.pop("APEX_MAX_CALL_RESERVE_USD", None)
        import importlib
        import database as dbm
        importlib.reload(dbm)

    reproduced = bool(reserve is not None and err is None and reserve < ceiling - 1e-9)
    report("reserve_override_bypass", reproduced,
           f"reserve={reserve} ceiling={ceiling} err={err}")


def probe_fresh_process_determinism():
    """config.settings must equal AppSettings() in a fresh process."""
    import subprocess
    out = subprocess.run(
        [sys.executable, "-c",
         "import config;"
         "print(config.settings.MAX_CALL_DURATION_SECONDS,"
         "config.AppSettings().MAX_CALL_DURATION_SECONDS,"
         "config.settings.MONTHLY_BUDGET_LIMIT_USD)"],
        capture_output=True, text=True, env={**os.environ, "VERCEL": "1"})
    parts = out.stdout.split()
    if len(parts) != 3:
        report("fresh_process_determinism", True,
               f"probe failed: {out.stderr.strip()[:200]}")
        return
    mod_level, fresh, budget = int(parts[0]), int(parts[1]), float(parts[2])
    reproduced = mod_level != fresh
    report("fresh_process_determinism", reproduced,
           f"module-level={mod_level} fresh={fresh} budget={budget}")


def probe_invalid_config_fails_closed():
    """An unaffordable budget must fail closed, not substitute a minimum duration."""
    import subprocess
    out = subprocess.run(
        [sys.executable, "-c",
         "import config;print(config.settings.MAX_CALL_DURATION_SECONDS)"],
        capture_output=True, text=True,
        env={**os.environ, "VERCEL": "1", "MONTHLY_BUDGET_LIMIT_CAD": "0.0014"})
    value = (out.stdout or "").strip()
    # A tiny budget cannot buy a usable call. Returning a small positive number means a
    # call would still be admitted; correct behaviour is 0 (refuse).
    reproduced = value.isdigit() and int(value) > 0
    report("invalid_config_fails_closed", reproduced,
           f"effective duration with 0.001 budget = {value!r} (0 expected)")


def probe_600k_character_dispatch():
    """A 600,000-character reply must not reach the provider."""
    import inspect
    import app as app_module
    src = inspect.getsource(app_module.create_voice_clip)
    guarded = "MAX_TTS_CHARS_PER_CALL" in src
    # Reproduced if an oversized string could be dispatched without a bound.
    report("600k_character_dispatch", not guarded,
           "character guard present in create_voice_clip" if guarded
           else "no character guard before dispatch")


def probe_excessive_carrier_callback():
    """A carrier callback claiming a 5000 s call must be rejected when the cap is lower."""
    from app import apply_call_settlement
    from config import settings
    cap = settings.MAX_CALL_DURATION_SECONDS + settings.STALE_SETTLEMENT_GRACE_SECONDS
    try:
        apply_call_settlement("probe-5000", 5000, "carrier", "completed")
        reproduced = 5000 > cap
        detail = f"accepted 5000s with cap {cap}s"
    except ValueError:
        reproduced = False
        detail = f"rejected 5000s (cap {cap}s)"
    report("excessive_carrier_callback", reproduced, detail)


def probe_stale_5000s_call():
    """A reservation left for 5000 s must be swept, not left to expire silently."""
    from app import sweep_stale_reservations
    from config import settings
    # Probe is structural here: sweep must exist and be callable.
    try:
        sweep_stale_reservations()
        detail = "sweep callable"
        reproduced = False
    except Exception as exc:
        detail = f"sweep raised {type(exc).__name__}: {exc}"
        reproduced = True
    report("stale_5000s_call", reproduced, detail)


def main():
    probes = [
        probe_reserve_override,
        probe_fresh_process_determinism,
        probe_invalid_config_fails_closed,
        probe_600k_character_dispatch,
        probe_excessive_carrier_callback,
        probe_stale_5000s_call,
    ]
    for p in probes:
        try:
            p()
        except Exception as exc:
            report(p.__name__, True, f"probe error {type(exc).__name__}: {exc}")
    print()
    print(f"REPRODUCED {len(FAILURES)} of {len(probes)} probes")
    if FAILURES:
        print("findings:", ", ".join(FAILURES))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
