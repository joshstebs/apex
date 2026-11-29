"""Run bounded offline benchmark windows and save per-window resource evidence."""

import argparse
import json
from pathlib import Path
import platform
import time

from qa.benchmark import run
from qa.offline import install_egress_guard


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration-seconds", type=int, default=3600)
    parser.add_argument("--calls-per-window", type=int, default=80)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-non-arm", action="store_true", help="Local smoke only")
    args = parser.parse_args()
    if not 1 <= args.duration_seconds <= 7200 or not 1 <= args.calls_per_window <= 500:
        parser.error("Use 1–7200 seconds and 1–500 calls per window")
    arch = platform.machine()
    if arch not in {"aarch64", "arm64"} and not args.allow_non_arm:
        parser.error("The Oracle soak requires native ARM64")
    options = argparse.Namespace(llm_ms=20, tts_ms=20, calls=args.calls_per_window,
                                 requests=400, workers=8, output=None, check=False)
    install_egress_guard()
    started = time.monotonic()
    with args.output.open("x", encoding="utf-8") as output:
        while time.monotonic() - started < args.duration_seconds:
            cpu = time.process_time()
            window_started = time.monotonic()
            report = run(options)
            wall = time.monotonic() - window_started
            report.update(elapsed_seconds=round(time.monotonic() - started, 3),
                          window_cpu_percent=round(100 * (time.process_time() - cpu) / wall, 2),
                          evidence_kind="offline_window" if not args.allow_non_arm else "local_smoke")
            output.write(json.dumps(report) + "\n")
            output.flush()
            if (report["latency"]["health"]["p95_ms"] > 250
                    or report["latency"]["inbound-to-turn-audio"]["p95_ms"] > 1000
                    or report["resources_after"]["rss_kib"] > 256 * 1024
                    or report["resource_delta"]["open_fds"] > 2):
                raise SystemExit("Offline window exceeded a resource or latency limit")


if __name__ == "__main__":
    main()
