from copy import deepcopy

import pytest

from qa.release_checks import METRICS, evidence_failures


@pytest.fixture
def records():
    return {name: {"status": "verified", "candidate_digest": "candidate",
                   "reviewed_by": "qa-reviewer", "evidence": "https://example.invalid/run/1",
                   "metrics": {metric: bounds[0] for metric, bounds in metrics.items()}}
            for name, metrics in METRICS.items()}


def test_complete_reviewed_evidence_passes(records):
    assert evidence_failures(records, "candidate") == []


@pytest.mark.parametrize("check", METRICS)
def test_every_check_is_mandatory(records, check):
    del records[check]
    assert evidence_failures(records, "candidate")


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), "3600", 3599])
def test_bad_or_insufficient_soak_evidence_blocks(records, value):
    records["oracle_soak"]["metrics"]["duration_seconds"] = value
    assert evidence_failures(records, "candidate")


def test_stale_snapshots_and_missing_review_block(records):
    revised = deepcopy(records)
    revised["tenant_isolation"]["reviewed_by"] = ""
    assert evidence_failures(revised, "candidate") == ["tenant_isolation: missing reviewer"]
    assert len(evidence_failures(records, "different-candidate")) == len(records)
