"""qa_v2.1-clean 冻结数据集的不可变性与视图派生测试。"""

import hashlib
import json
from collections import Counter
from pathlib import Path

DATASETS = Path("docs/experiments/datasets")


def _load(name: str):
    return json.loads((DATASETS / name).read_text(encoding="utf-8"))


def _sha(name: str) -> str:
    return hashlib.sha256((DATASETS / name).read_bytes()).hexdigest()


def test_qa_v2_0_sources_and_permission_are_unchanged():
    manifest = _load("manifest.json")
    for name, expected in manifest["sha256"].items():
        assert _sha(name) == expected


def test_clean_manifest_hashes_and_counts():
    manifest = _load("manifest_clean.json")
    assert manifest["version"] == "qa_v2.1-clean"
    assert manifest["status"] == "frozen"
    assert manifest["derived_from"]["version"] == "qa_v2.0"
    for name, expected in manifest["sha256"].items():
        assert _sha(name) == expected
    assert manifest["view_counts"] == {
        "core": 100,
        "e1": 90,
        "e2": 99,
        "e3": {"total": 34, "chain": 24, "single_hop": 10},
        "e4": 15,
        "permission": 40,
    }
    assert manifest["excluded_dev_overlap_count"] == 20
    assert len(manifest["excluded_dev_overlap"]) == 20


def test_dev_overlap_exclusions_are_zero_in_all_clean_views():
    manifest = _load("manifest_clean.json")
    excluded = set(manifest["excluded_dev_overlap_ids"])
    assert len(excluded) == 20
    views = {
        "qa_v2_clean.json": 100,
        "qa_v2_clean_e1.json": 90,
        "qa_v2_clean_e2.json": 99,
        "qa_v2_clean_e3.json": 34,
        "qa_v2_clean_e4.json": 15,
    }
    for filename, count in views.items():
        rows = _load(filename)
        assert len(rows) == count
        assert not (excluded & {row["id"] for row in rows})
    core_ids = {row["id"] for row in _load("qa_v2_clean.json")}
    assert "v2-aft-s04" in core_ids


def test_prompt_leakage_case_is_only_excluded_from_e2_and_e3():
    e1 = _load("qa_v2_clean_e1.json")
    e2 = _load("qa_v2_clean_e2.json")
    e3 = _load("qa_v2_clean_e3.json")
    core = _load("qa_v2_clean.json")
    target = "v2-pro-c01"
    assert target in {row["id"] for row in core}
    e1_row = next(row for row in e1 if row["id"] == target)
    assert e1_row["prompt_leakage_risk"] is True
    assert e1_row["llm_eligible"] is False
    assert target not in {row["id"] for row in e2}
    assert target not in {row["id"] for row in e3}


def test_clean_e3_has_24_chain_and_10_single_hop_negatives():
    rows = _load("qa_v2_clean_e3.json")
    assert Counter(row["type"] for row in rows) == {
        "chain": 24,
        "single_hop": 10,
    }
    assert all(
        row["needs_round2"] is True and row["e3_label"] is True
        for row in rows
        if row["type"] == "chain"
    )
    assert all(
        row["needs_round2"] is False and row["e3_label"] is False
        for row in rows
        if row["type"] == "single_hop"
    )


def test_unanswerable_policy_in_core_and_e2():
    for filename in ("qa_v2_clean.json", "qa_v2_clean_e2.json"):
        rows = [
            row for row in _load(filename) if row["type"] == "unanswerable"
        ]
        assert len(rows) == 10
        assert all(
            row["expected_behavior"] == "refuse"
            and row["judge_rule"] == "must_refuse"
            and row["required_all"] == []
            and row["answer_must_contain"] == []
            and row["gold_chunks"] == []
            and row["source_file_role"] == "scope_only"
            and row["gold_files_role"] == "scope_only"
            and row["e1_eligible"] is False
            and row["e2_eligible"] is True
            for row in rows
        )


def test_clean_e4_is_identical_to_frozen_original_view():
    assert _load("qa_v2_clean_e4.json") == _load("qa_v2_e4.json")
