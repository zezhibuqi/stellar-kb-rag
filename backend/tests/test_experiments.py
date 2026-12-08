"""共享实验框架的指标与统计单测（不调用外部 API）。"""

import math

from experiments.metrics import (
    first_relevant_rank,
    paired_outcomes,
    percentile,
    summarize_records,
)
from experiments.stats import bootstrap_mean_ci, mcnemar_test


def _record(condition, qid, rr, hit, recall, ms=10.0, domain="finance"):
    return {
        "condition": condition,
        "question_id": qid,
        "domain": domain,
        "hit": hit,
        "reciprocal_rank": rr,
        "recall_at_30": recall,
        "timings": {"retrieval_ms": ms},
        "error": None,
    }


def test_first_relevant_rank_uses_evidence_text_for_returned_items():
    items = [
        {"text": "无关", "matched_text": "A"},
        {"text": "证据含 A", "matched_text": "无关"},
    ]
    assert first_relevant_rank(items, ["A"]) == 2
    assert first_relevant_rank(items, ["A"], prefer_matched_text=True) == 1


def test_summarize_records_overall_and_per_domain():
    records = [
        _record("hybrid", "1", 1.0, True, True, 10),
        _record("hybrid", "2", 0.0, False, True, 30),
        _record("vector", "1", 0.5, True, True, 20),
        _record("vector", "2", 0.0, False, False, 40, domain="product"),
    ]
    summary = summarize_records(records)
    assert summary["hybrid"]["hit_rate"] == 0.5
    assert summary["hybrid"]["mrr"] == 0.5
    assert summary["hybrid"]["recall_at_30"] == 1.0
    assert summary["hybrid"]["retrieval_p50_ms"] == 20.0
    assert summary["vector"]["per_domain"]["product"]["recall_at_30"] == 0.0


def test_percentile_linear_interpolation():
    assert percentile([10, 20, 30], 0.5) == 20
    assert math.isclose(percentile([10, 20], 0.95), 19.5)
    assert percentile([], 0.5) is None


def test_paired_outcomes_and_mcnemar():
    a = [
        _record("hybrid", "1", 1.0, True, True),
        _record("hybrid", "2", 0.0, False, False),
        _record("hybrid", "3", 0.5, True, True),
    ]
    b = [
        _record("vector", "1", 0.5, True, True),
        _record("vector", "2", 0.5, True, True),
        _record("vector", "3", 0.5, True, True),
    ]
    outcomes = paired_outcomes(a, b)
    assert (outcomes["wins"], outcomes["losses"], outcomes["ties"]) == (1, 1, 1)
    test = mcnemar_test(outcomes["hit_pairs"])
    assert test["first_only"] == 0
    assert test["second_only"] == 1
    assert test["p_value"] == 1.0


def test_bootstrap_mean_ci_is_deterministic_and_bounded():
    first = bootstrap_mean_ci([0.0, 0.5, 1.0], iterations=200)
    second = bootstrap_mean_ci([0.0, 0.5, 1.0], iterations=200)
    assert first == second
    assert 0.0 <= first[0] <= first[1] <= 1.0
