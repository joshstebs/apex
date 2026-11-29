"""Block production until the reviewed evidence satisfies the release checklist."""

import argparse
import json
from pathlib import Path

from qa.release_checks import candidate_digest, evidence_failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-digest", action="store_true")
    args = parser.parse_args()
    candidate = candidate_digest()
    if args.candidate_digest:
        print(candidate)
        return
    evidence = json.loads(Path(__file__).with_name("production-evidence.json").read_text())
    failures = evidence_failures(evidence, candidate)
    if failures:
        raise SystemExit("Production promotion is blocked\n" + "\n".join(failures))
    print("Every production readiness requirement has recorded evidence")


if __name__ == "__main__":
    main()
