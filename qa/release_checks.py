"""Evaluate evidence for the exact release tree, excluding the evidence manifest."""

import hashlib
import math
import subprocess
from urllib.parse import urlsplit


# A lower bound is inclusive, as is an upper bound. Null means unbounded.
METRICS = {
    "credential_history": {"unresolved_secret_alerts": (0, 0)},
    "webhook_controls": {"failed_cases": (0, 0), "freshness_cases": (2, None),
                         "concurrent_cases": (2, None), "duplicate_side_effects": (0, 0)},
    "model_boundaries": {"unreceipted_claims": (0, 0), "receipt_cases": (6, None)},
    "emergency_handoff": {"unsafe_outcomes": (0, 0), "fallback_cases": (3, None)},
    "customer_data": {"failed_retention_checks": (0, 0)},
    "provider_readiness": {"failed_cutoff_checks": (0, 0)},
    "oracle_soak": {"duration_seconds": (3600, None), "completed_calls": (1000, None),
                    "health_p95_ms": (0, 250), "call_p95_ms": (0, 1000),
                    "peak_rss_mib": (0, 256), "rss_growth_mib_per_min": (0, 1),
                    "fd_growth": (0, 2), "failed_recovery_checks": (0, 0),
                    "duplicate_side_effects": (0, 0)},
    "tenant_isolation": {"api_cases_passed": (12, None), "unauthorized_effects": (0, 0)},
    "billing_safeguards": {"failed_cap_checks": (0, 0), "failed_reconciliation_checks": (0, 0)},
    "browser_mobile": {"mobile_flows": (3, None), "failed_flows": (0, 0)},
    "dependency_secret_scans": {"open_dependency_advisories": (0, 0), "new_secret_alerts": (0, 0)},
    "rollback": {"successful_drills": (1, None), "lost_records": (0, 0)},
}


def candidate_digest():
    tree = subprocess.check_output(["git", "ls-tree", "-r", "-z", "--full-tree", "HEAD"])
    entries = tree.removesuffix(b"\0").split(b"\0")
    manifest = b"qa/production-evidence.json"
    files = [entry for entry in entries if entry.partition(b"\t")[2] != manifest]
    if not tree or len(entries) - len(files) != 1:
        raise RuntimeError("Unable to fingerprint the production candidate")
    if subprocess.run(["git", "diff", "--quiet", "HEAD"], check=False).returncode:
        raise RuntimeError("Production candidate differs from its committed tree")
    return hashlib.sha256(b"\0".join(files) + b"\0").hexdigest()


def evidence_failures(records, candidate):
    if not isinstance(records, dict) or records.keys() != METRICS.keys():
        return ["Evidence must cover exactly the required release checks"]
    failures = []
    for check, required in METRICS.items():
        entry = records[check]
        if not isinstance(entry, dict) or entry.get("status") != "verified":
            failures.append(f"{check}: missing reviewed evidence")
            continue
        if entry.get("candidate_digest") != candidate:
            failures.append(f"{check}: evidence belongs to another candidate")
        try:
            link = urlsplit(entry.get("evidence", ""))
            valid_link = (link.scheme == "https" and bool(link.hostname) and
                          not link.username and not link.password and link.path not in ("", "/"))
        except (TypeError, ValueError, AttributeError):
            valid_link = False
        if not valid_link:
            failures.append(f"{check}: missing HTTPS evidence artifact")
        if not isinstance(entry.get("reviewed_by"), str) or not entry["reviewed_by"].strip():
            failures.append(f"{check}: missing reviewer")
        metrics = entry.get("metrics")
        if not isinstance(metrics, dict):
            failures.append(f"{check}: missing measurements")
            continue
        for name, (minimum, maximum) in required.items():
            value = metrics.get(name)
            if (type(value) not in (int, float) or
                    (isinstance(value, float) and not math.isfinite(value)) or
                    value < minimum or (maximum is not None and value > maximum)):
                failures.append(f"{check}: {name} outside required bounds")
    return failures
