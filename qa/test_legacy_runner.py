"""The legacy runner must isolate settings without stripping the toolchain.

Replacing the whole child environment removed operator configuration, but also
removed variables the interpreter and its toolchain need (LD_PRELOAD on Termux,
TMPDIR, SystemRoot on Windows). Redis-backed scripts then failed to start and
the runner reported them as test failures. Isolation has to be selective.
"""
import os
from pathlib import Path

from qa.run_legacy import SETTING_NAMES, SETTING_PREFIXES, child_environment

CONFIGURED = {
    "APEX_ADMIN_TOKEN": "leak",
    "APEX_OPERATIONS_TOKEN": "leak",
    "SIGNALWIRE_API_TOKEN": "leak",
    "RECEPTIONIST_ENABLED": "true",
    "UPSTASH_REDIS_REST_URL": "https://leak.invalid",
    "HUGGINGFACE_API_KEY": "leak",
    "CRON_SECRET": "leak",
    "DB_PATH": "/operator/real.db",
    "PUBLIC_URL": "https://leak.invalid",
    "VERCEL": "1",
}

PRESERVED = {
    "LD_PRELOAD": "/usr/lib/libandroid-support.so",
    "TMPDIR": "/tmp/operator",
    "PREFIX": "/usr",
    "SystemRoot": r"C:\Windows",
}


def build_child_environment():
    saved = dict(os.environ)
    try:
        for key, value in {**CONFIGURED, **PRESERVED}.items():
            os.environ[key] = value
        return child_environment("/tmp/apex-runner-check", "sample")
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_runner_does_not_inherit_operator_settings():
    env = build_child_environment()
    # DB_PATH is assigned deliberately; every other setting must be absent. No
    # inherited value may survive, including DB_PATH's.
    leaked = sorted(key for key in CONFIGURED if key in env and env[key] == CONFIGURED[key])
    assert not leaked, f"runner inherited operator settings: {leaked}"
    assert "APEX_ADMIN_TOKEN" not in env
    assert "VERCEL" not in env
    assert env["DB_PATH"] != CONFIGURED["DB_PATH"]


def test_runner_preserves_toolchain_variables():
    env = build_child_environment()
    missing = sorted(key for key in PRESERVED if key not in env)
    assert not missing, f"runner stripped toolchain variables: {missing}"


def test_runner_points_state_at_the_temporary_directory():
    env = build_child_environment()
    assert env["DB_PATH"] == str(Path("/tmp/apex-runner-check") / "sample.db")
    assert env["HOME"] == "/tmp/apex-runner-check"
    assert env["PYTHONUNBUFFERED"] == "1"
    assert env.get("PATH")


def test_every_application_setting_is_covered():
    for key in CONFIGURED:
        assert key in SETTING_NAMES or key.startswith(SETTING_PREFIXES), key
