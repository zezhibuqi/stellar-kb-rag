"""共享实验框架的指标与统计单测（不调用外部 API）。"""

import math
from pathlib import Path

import experiments.runner as runner
from experiments import run_e0, run_e1, run_e1_seat, run_e3
from experiments.metrics import (
    first_relevant_rank,
    paired_binary_outcomes,
    paired_outcomes,
    percentile,
    summarize_records,
)
from experiments.report import build_clean_e1_report, build_e1_recheck_report
from experiments.stats import bootstrap_mean_ci, mcnemar_test


def test_experiment_report_filenames_are_chinese_and_synchronized():
    """E0/E1/E1-S/E3 主报告统一为中文文件名，脚本与归档路径一致。"""
    expected = {
        run_e0: "docs/experiments/e0/实验报告.md",
        run_e1: "docs/experiments/e1/实验报告.md",
        run_e1_seat: "docs/experiments/e1-seat/实验报告.md",
        run_e3: "docs/experiments/e3/实验报告.md",
    }
    for module, archived in expected.items():
        assert module.REPORT_FILENAME == "实验报告.md"
        assert Path(archived).is_file()
        assert not Path(archived).with_name("report.md").exists()
    assert Path("docs/experiments/e0/旧版评测报告.md").is_file()
    assert not Path("docs/experiments/e0/legacy_eval_report.md").exists()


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


def _explicit_record(
    setting,
    condition,
    qid,
    *,
    gold=False,
    text=False,
    matched=False,
    candidate=False,
    domain="finance",
):
    rr = 1.0 if matched else 0.0
    return {
        "matrix_setting": setting,
        "group_key": f"{setting}::{condition}",
        "condition": condition,
        "question_id": qid,
        "domain": domain,
        "question": f"q-{qid}",
        "gold_file_hit": gold,
        "gold_file_rr": 1.0 if gold else 0.0,
        "answer_text_hit": text,
        "answer_text_rr": 1.0 if text else 0.0,
        "answer_matched_hit": matched,
        "answer_matched_rr": rr,
        "only_expand": text and not matched,
        "answer_in_fused_candidates": candidate,
        "fused_candidate_count": 30,
        "returned_count": 5,
        "seat_present": False,
        "keyword_seat_effective": False,
        "seat_info": {"inserted_count": 0, "retained_count": 0},
        "timings": {"retrieval_ms": 10.0},
        "error": None,
    }


def test_summarize_explicit_period_and_binary_hit_outcomes():
    records = [
        _explicit_record(
            "seat_off_rerank_on", "hybrid", "1",
            gold=True, text=True, matched=False, candidate=False,
        ),
        _explicit_record(
            "seat_off_rerank_on", "hybrid", "2",
            gold=True, text=True, matched=True, candidate=True,
            domain="product",
        ),
    ]
    summary = summarize_records(records, group_field="group_key")
    stats = summary["seat_off_rerank_on::hybrid"]
    assert stats["gold_file_hit_rate"] == 1.0
    assert stats["answer_text_hit_rate"] == 1.0
    assert stats["answer_matched_hit_rate"] == 0.5
    assert stats["only_expand_count"] == 1
    assert stats["candidate_answer_rate"] == 0.5
    assert stats["candidate_count_lt_30"] == 0

    a = [
        _explicit_record("s", "hybrid", "1", matched=True),
        _explicit_record("s", "hybrid", "2", matched=False),
        _explicit_record("s", "hybrid", "3", matched=True),
    ]
    b = [
        _explicit_record("s", "vector", "1", matched=False),
        _explicit_record("s", "vector", "2", matched=True),
        _explicit_record("s", "vector", "3", matched=True),
    ]
    outcomes = paired_binary_outcomes(a, b)
    assert (outcomes["wins"], outcomes["losses"], outcomes["ties"]) == (1, 1, 1)


def test_stratified_limit_covers_all_domains_and_keeps_original_ids():
    golden = []
    for domain in ("a", "b", "c", "d", "e"):
        for index in range(3):
            golden.append({"domain": domain, "question": f"{domain}-{index}"})
    sampled = runner.stratified_limit(golden, 10)
    assert len(sampled) == 10
    assert {item["domain"] for item in sampled} == {"a", "b", "c", "d", "e"}
    assert len({item["_experiment_id"] for item in sampled}) == 10
    assert sampled[0]["_experiment_id"] == "gs-001"
    assert sampled[1]["domain"] == "b"


def test_runner_records_explicit_scoring_and_raw_channels(monkeypatch):
    """source_file 是主判据，text/matched/candidate 分别记录且可区分 only-expand。"""
    result = {
        "items": [
            {
                "doc_id": 1,
                "chunk_id": 0,
                "filename": "a.md",
                "domain": "finance",
                "start_line": 1,
                "parent_start_line": 1,
                "parent_end_line": 2,
                "matched_text": "没有答案",
                "text": "展开后包含 A",
                "matched_term": "A",
                "source_channels": ["vector"],
                "rrf_score": 0.02,
                "keyword_seat": False,
            }
        ],
        "candidates": [
            {
                "doc_id": 1,
                "chunk_id": 0,
                "filename": "a.md",
                "domain": "finance",
                "start_line": 1,
                "matched_text": "没有答案",
                "source_channels": ["vector"],
                "rrf_score": 0.02,
                "rrf_key": {"doc_id": 1, "start_line": 1},
            }
        ],
        "raw_channels": {
            "vector": [
                {
                    "doc_id": 1,
                    "chunk_id": 0,
                    "filename": "a.md",
                    "domain": "finance",
                    "start_line": 1,
                    "matched_text": "没有答案",
                    "channel_rank": 1,
                }
            ]
        },
        "seat_info": {"inserted_count": 0, "retained_count": 0},
        "retrieval": {
            "keyword_seat_effective": False,
            "vector_hits": 1,
            "keyword_hits": 0,
            "fused": 1,
        },
    }
    monkeypatch.setattr(
        runner.rag,
        "hybrid_retrieve_with_permission",
        lambda *args, **kwargs: result,
    )
    metadata = {
        "model_id": None,
        "llm_called": False,
        "configured_llm_model": "deepseek-flash",
        "embedding_model": "BAAI/bge-m3",
        "reranker_model": "BAAI/bge-reranker-v2-m3",
        "temperature": None,
        "code_commit": "abc",
        "data_version": "v",
    }
    records = runner.run_condition(
        [
            {
                "domain": "finance",
                "question": "问题",
                "answer_must_contain": ["A"],
                "source_file": "a.md",
                "gold_files": ["a.md"],
                "gold_chunks": [{"doc_id": 1, "chunk_id": 0}],
            }
        ],
        experiment="T",
        condition="vector",
        metadata=metadata,
        progress_every=0,
    )
    record = records[0]
    assert record["gold_file_hit"] is True
    assert record["gold_chunk_hit"] is True
    assert record["gold_chunk_rr"] == 1.0
    assert record["gold_chunk_in_fused_candidates"] is True
    assert record["gold_chunk_raw_top30_hit"] is True
    assert record["answer_text_hit"] is True
    assert record["answer_matched_hit"] is False
    assert record["only_expand"] is True
    assert record["answer_in_fused_candidates"] is False
    assert record["candidate_counts"]["raw_vector"] == 1
    assert record["raw_channels"]["vector"][0]["gold_file_match"] is True
    assert record["raw_channels"]["vector"][0]["gold_chunk_match"] is True
    assert record["llm_called"] is False


def test_runner_error_record_is_returned_not_lost(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(runner.rag, "hybrid_retrieve_with_permission", boom)
    metadata = {
        "model_id": None,
        "llm_called": False,
        "configured_llm_model": "deepseek-flash",
        "embedding_model": "BAAI/bge-m3",
        "reranker_model": "BAAI/bge-reranker-v2-m3",
        "temperature": None,
        "code_commit": "abc",
        "data_version": "v",
    }
    records = runner.run_condition(
        [
            {
                "domain": "finance",
                "question": "问题",
                "answer_must_contain": ["A"],
                "source_file": "a.md",
            }
        ],
        experiment="T",
        condition="vector",
        metadata=metadata,
        progress_every=0,
    )
    assert len(records) == 1
    assert "network down" in records[0]["error"]


def test_e1_recheck_report_builds_with_explicit_metrics():
    records = []
    for setting in ("seat_on_rerank_on", "seat_off_rerank_on", "seat_off_rerank_off"):
        for condition in ("vector", "bm25", "keyword", "hybrid"):
            records.append(
                _explicit_record(
                    setting,
                    condition,
                    f"{setting}-{condition}",
                    gold=True,
                    text=True,
                    matched=condition != "bm25",
                    candidate=condition != "bm25",
                )
            )
    metadata = {
        "code_commit": "abc",
        "branch": "exp/harness",
        "data_version": "22 docs / 865 chunks",
        "embedding_model": "BAAI/bge-m3",
        "reranker_model": "BAAI/bge-reranker-v2-m3",
        "configured_llm_model": "deepseek-flash",
        "rrf_k": 60,
        "vector_top_k": 30,
        "keyword_top_k": 80,
        "fusion_top_n": 30,
        "rerank_top_n": 12,
        "returned_top_k": 5,
        "chunk_size": 1024,
        "chunk_overlap": 50,
        "evidence_max_chars": 3000,
        "fused_dedup_key": ["doc_id", "start_line"],
        "returned_dedup_key": ["doc_id", "parent_start_line"],
    }
    report = build_e1_recheck_report(
        records,
        metadata,
        golden_path="docs/golden_set.json",
        output_path="results.jsonl",
        command="cmd",
    )
    assert "Gold File Hit@5" in report
    assert "Matched Chunk" in report
    assert "McNemar p" in report
    assert "seat=off + rerank=on" in report


def test_clean_e1_report_builds_with_gold_chunk_primary_metric():
    records = []
    for setting in ("seat_on_rerank_on", "seat_off_rerank_on", "seat_off_rerank_off"):
        for condition in ("vector", "bm25", "keyword", "hybrid"):
            row = _explicit_record(
                setting,
                condition,
                f"{setting}-{condition}",
                gold=True,
                text=True,
                matched=condition != "bm25",
                candidate=condition != "bm25",
            )
            row.update(
                {
                    "gold_chunk_hit": condition == "hybrid",
                    "gold_chunk_rr": 1.0 if condition == "hybrid" else 0.0,
                    "gold_chunk_in_fused_candidates": condition != "bm25",
                    "gold_chunk_raw_top30_hit": condition != "bm25",
                }
            )
            records.append(row)
    metadata = {
        "code_commit": "abc",
        "branch": "exp/harness",
        "data_version": "22 docs / 865 chunks",
        "embedding_model": "BAAI/bge-m3",
        "reranker_model": "BAAI/bge-reranker-v2-m3",
        "configured_llm_model": "deepseek-flash",
        "rrf_k": 60,
        "vector_top_k": 30,
        "keyword_top_k": 80,
        "fusion_top_n": 30,
        "rerank_top_n": 12,
        "returned_top_k": 5,
        "chunk_size": 1024,
        "chunk_overlap": 50,
        "evidence_max_chars": 3000,
    }
    report = build_clean_e1_report(
        records,
        metadata,
        golden_path="docs/experiments/datasets/qa_v2_clean_e1.json",
        output_path="results.jsonl",
        command="cmd",
    )
    assert "qa_v2.1-clean" in report
    assert "Gold Chunk Hit@5" in report
    assert "Raw Top-30 Recall" in report
