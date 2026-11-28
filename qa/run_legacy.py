"""Run standalone tests in separate processes with synthetic configuration defaults."""

import argparse
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

from qa.offline import install_egress_guard


ROOT = Path(__file__).resolve().parents[1]

# The child needs a working interpreter and toolchain, but must not inherit the
# operator's ApexVoice configuration. Replacing the whole environment breaks
# toolchains that depend on inherited variables (LD_PRELOAD, TMPDIR, PREFIX,
# SystemRoot, DYLD_*), so isolation is done by removing the settings namespace
# and by pointing the state directory at a per-test temporary directory.
SETTING_PREFIXES = (
    "APEX_", "SIGNALWIRE_", "ELEVENLABS_", "HUGGINGFACE_", "UPSTASH_", "TURSO_",
    "KV_REST_", "OUTBOUND_", "STAGING_", "RECEPTIONIST_", "INBOUND_", "ENFORCE_",
    "REQUIRE_", "ALLOW_", "MAX_", "MIN_", "MONTHLY_", "TTS_", "HTTP_", "CRON_",
    "AUTO_", "MAINTENANCE_",
)
SETTING_NAMES = {"DB_PATH", "PUBLIC_URL", "VERCEL", "CLOUDFLARE_WORKERS", "APEX_HOSTED"}


def child_environment(directory: str, stem: str) -> dict:
    """Inherit the toolchain, drop every application setting."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in SETTING_NAMES and not key.startswith(SETTING_PREFIXES)
    }
    env.update({
        "HOME": directory,
        "DB_PATH": str(Path(directory) / f"{stem}.db"),
        "PYTHONUNBUFFERED": "1",
    })
    env.setdefault("PATH", os.defpath)
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", type=Path)
    args, passthrough = parser.parse_known_args()
    if args.child:
        install_egress_guard()
        # Give the script its own argv so scripts that call argparse/unittest see
        # their normal command line instead of the runner's flags.
        sys.argv = [str(args.child), *passthrough]
        runpy.run_path(str(args.child), run_name="__main__")
        return

    with tempfile.TemporaryDirectory(prefix="apex-legacy-") as directory:
        failures = []
        paths = sorted(ROOT.glob("test_*.py"))
        if not paths:
            raise SystemExit("No standalone tests found")
        for path in paths:
            print(f"Running {path.name}", flush=True)
            env = child_environment(directory, path.stem)
            try:
                result = subprocess.run(
                    [sys.executable, "-m", "qa.run_legacy", "--child", str(path)],
                    cwd=ROOT, env=env, timeout=90, check=False,
                )
                if result.returncode:
                    failures.append(path.name)
            except subprocess.TimeoutExpired:
                failures.append(path.name + " (timeout)")
        print(f"{len(paths) - len(failures)}/{len(paths)} scripts passed")
        if failures:
            raise SystemExit("Failed: " + ", ".join(failures))


if __name__ == "__main__":
    main()
