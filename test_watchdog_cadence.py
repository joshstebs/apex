"""Watchdog cadence must bound how far a call can overshoot its cap.

A fixed 60 second interval lets an over-duration call run almost a minute past
the limit, and every one of those seconds is billable. The cadence has to tighten
as the deadline approaches and land a check at the deadline rather than after it.

This checks the scheduling rule directly, which is deterministic, and then checks
the rule against a real call's remaining time.
"""
import os
import tempfile
from datetime import datetime, timedelta, timezone

os.environ.pop("VERCEL", None)
os.environ["APEX_HOSTED"] = "1"
from config import settings

IDLE = 60
ACTIVE = 5


def run():
    from app import next_watchdog_delay

    # No active call: the slow cadence applies so an idle process stays quiet.
    assert next_watchdog_delay(None, IDLE, ACTIVE) == IDLE

    # Far from the deadline: never wait longer than idle, never shorter than active.
    for remaining in (1200, 900, 600, 300, 120):
        delay = next_watchdog_delay(remaining, IDLE, ACTIVE)
        assert ACTIVE <= delay <= IDLE, (remaining, delay)
    # The cadence tightens progressively as the deadline gets closer.
    assert next_watchdog_delay(600, IDLE, ACTIVE) <= next_watchdog_delay(1200, IDLE, ACTIVE)

    # Near the deadline: a check lands at the deadline, not after it.
    for remaining in (19, 12, 8, 5, 3, 1):
        delay = next_watchdog_delay(remaining, IDLE, ACTIVE)
        assert delay <= max(ACTIVE, remaining), (remaining, delay)
        assert delay <= remaining + ACTIVE
    # Already overdue: poll immediately rather than waiting.
    assert next_watchdog_delay(0, IDLE, ACTIVE) == 1.0

    # Worst-case overshoot is the active interval, not the idle interval.
    worst_case = max(
        next_watchdog_delay(remaining, IDLE, ACTIVE) - remaining
        for remaining in [x / 2 for x in range(0, 2400)]
    )
    assert worst_case <= ACTIVE, f"overshoot {worst_case}s exceeds the active interval"

    # The real call path reports a shrinking remaining time.
    with tempfile.TemporaryDirectory() as directory:
        import app as module
        from database import Database
        settings.DB_PATH = os.path.join(directory, "calls.db")
        database = Database(settings.DB_PATH)
        settings.UPSTASH_REDIS_REST_URL = "https://mock.invalid"
        settings.UPSTASH_REDIS_REST_TOKEN = "test"
        settings.MAX_CALL_DURATION_SECONDS = 1200
        module.db = database
        # Call state is read from shared state, so the fake holds the record.
        record = {
            "id": "CA-cadence-0001", "status": "in-progress",
            "assistant_id": "tpl_hm_receptionist", "phone_number": "+15195550101",
            "direction": "inbound", "provider": "signalwire",
            "started_at": (datetime.now(timezone.utc) - timedelta(seconds=1190)).isoformat(),
        }
        state = {"live": record, "active": "CA-cadence-0001"}

        def fake(args):
            if args[0] == "GET" and args[1] == database.ACTIVE_CALL_KEY:
                return state["active"]
            return None

        database._upstash_cmd = fake
        database.load_durable_call_state = lambda _id: {"call": state["live"], "transcripts": []}
        remaining = module.active_call_remaining_seconds()
        assert remaining is not None and remaining <= 15, remaining
        assert module.next_watchdog_delay(remaining, IDLE, ACTIVE) <= ACTIVE

        # A finished call reports idle, so the slow cadence resumes.
        state["live"] = dict(record, status="completed")
        assert module.active_call_remaining_seconds() is None
        assert module.next_watchdog_delay(None, IDLE, ACTIVE) == IDLE

    print(f"PASS: watchdog cadence bounds enforcement overshoot to {worst_case:.1f}s "
          f"(active interval {ACTIVE}s, idle {IDLE}s)")


if __name__ == "__main__":
    run()
