"""Mutation harness: break a control, prove its regression test fails.

A regression test that still passes when the control is broken is worthless. This runs
each mutation, executes the corresponding test, and asserts it FAILS. It restores the file
after every mutation, so an interrupted run leaves the tree clean.

Usage:  python probes/mutate_controls.py
Exit 0 only if every mutation was caught.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PYTHON = sys.executable

# (name, file, find, replace, test that must fail)
MUTATIONS = [
    (
        "reserve_override_bypass",
        "database.py",
        "        if requested > reserve:\n            reserve = requested",
        "        if requested > 0 and requested < reserve:\n            reserve = requested",
        "tests/test_tink_findings.py::test_reserve_override_cannot_go_below_the_ceiling",
    ),
    (
        "character_bound_removed",
        "app.py",
        "    limit = settings.MAX_TTS_CHARS_PER_CALL\n    if len(spoken_text) > limit:",
        "    limit = 10**9\n    if len(spoken_text) > limit:",
        "tests/test_tink_findings.py::test_600k_character_dispatch_is_bounded",
    ),
    (
        "carrier_cycle_reintroduced",
        "config.py",
        "        fits = self.ceiling_max_duration(budget)",
        "        from voice_engine import VoiceEngine as _V; fits = _V.max_duration_that_fits(budget)",
        "tests/test_tink_findings.py::test_config_imports_without_voice_engine",
    ),
    (
        "invalid_config_substitutes_minimum",
        "config.py",
        "        if effective < self.MIN_CALL_DURATION_SECONDS:\n            # Cannot admit a usable call inside this budget. 0 means \"refuse admission\".\n            return 0",
        "        if effective < self.MIN_CALL_DURATION_SECONDS:\n            return self.MIN_CALL_DURATION_SECONDS",
        "tests/test_tink_findings.py::test_unaffordable_budget_yields_zero_duration",
    ),
    (
        "carrier_callback_cap_removed",
        "app.py",
        "    if duration < 0 or duration > ceiling or duration > 86400:",
        "    if duration < 0 or (source != \"carrier\" and duration > ceiling) or duration > 86400:",
        "tests/test_tink_findings.py::test_excessive_carrier_callback_is_rejected",
    ),
    (
        "usage_not_cumulative",
        "usage_ledger.py",
        "            store[kind] = store.get(kind, 0.0) + float(amount)",
        "            store[kind] = float(amount)",
        "tests/test_tink_findings.py::test_usage_is_cumulative_and_atomic",
    ),
    (
        "overage_swallowed",
        "usage_ledger.py",
        "        if overage_usd <= 0:\n            return",
        "        if overage_usd <= 0:\n            return\n        return",
        "tests/test_tink_findings.py::test_overage_is_recorded_not_swallowed",
    ),
    (
        "usd_budget_independently_settable",
        "config.py",
        "        self.MONTHLY_BUDGET_LIMIT_USD: float = round(",
        "        self.MONTHLY_BUDGET_LIMIT_USD: float = float(os.getenv(\"MONTHLY_BUDGET_LIMIT_USD\", round(",
        "tests/test_tink_findings.py::test_usd_budget_cannot_be_set_independently",
    ),
    (
        "carrier_enforcement_assumed",
        "config.py",
        "        return self.CARRIER_DURATION_ENFORCEMENT in (\"dial-timelimit\",)",
        "        return True",
        "tests/test_tink_findings.py::test_live_calls_disabled_without_carrier_enforcement",
    ),
]


def run_test(node: str) -> bool:
    """True if the test PASSED (which means the mutation was NOT caught)."""
    r = subprocess.run([PYTHON, "-m", "pytest", node, "-q", "-p", "no:cacheprovider"],
                       capture_output=True, text=True, cwd=str(REPO))
    return r.returncode == 0


def main() -> int:
    missed = []
    for name, filename, find, replace, node in MUTATIONS:
        path = REPO / filename
        if not path.exists():
            print(f"[SKIP] {name}: {filename} not found")
            missed.append(name)
            continue
        original = path.read_text()
        if find not in original:
            print(f"[SKIP] {name}: anchor not found in {filename}")
            missed.append(name)
            continue
        try:
            path.write_text(original.replace(find, replace, 1))
            still_passes = run_test(node)
        finally:
            path.write_text(original)
        if still_passes:
            print(f"[MISSED] {name}: test still passed with the control broken")
            missed.append(name)
        else:
            print(f"[CAUGHT] {name}")
    print()
    print(f"caught {len(MUTATIONS) - len(missed)} of {len(MUTATIONS)}")
    if missed:
        print("missed:", ", ".join(missed))
    return 1 if missed else 0


if __name__ == "__main__":
    raise SystemExit(main())
