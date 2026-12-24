"""E1-S 席位策略纯函数测试：门槛、2×2 对照与 S5 不改变 Top-5。"""

import pytest

import seat_policy
from experiments.report import build_e1_seat_report


def _row(doc_id, rank, *, term="", rrf=0.01):
    return {
        "doc_id": doc_id,
        "chunk_id": 0,
        "filename": f"{doc_id}.md",
        "domain": "product",
        "start_line": rank,
        "parent_type": "table",
        "parent_start_line": rank,
        "parent_end_line": rank + 1,
        "text": f"chunk-{doc_id}",
        "matched_text": f"chunk-{doc_id}",
        "matched_term": term,
        "pre_seat_rank": rank,
        "rrf_score": rrf,
        "source_channels": ["vector", "project_keyword"] if term else ["vector"],
    }


def _ranked_12():
    return [_row(index, index, rrf=1 / (61 + index)) for index in range(1, 13)]


def _keyword(doc_id, rank, term, df):
    row = _row(doc_id, rank, term=term, rrf=1 / (61 + rank))
    row["term_df"] = df
    row["source_channel"] = "project_keyword"
    return row


def test_gate_v1_patterns_and_broad_terms():
    query = 'SC-500 的 4000 次循环和“正式全称”，以及标称电压'
    tokens = seat_policy.extract_protected_tokens(query)
    assert seat_policy.term_eligibility("SC-500", tokens, 6) == (
        True,
        "model_code",
    )
    assert seat_policy.term_eligibility("4000", tokens, 1) == (
        True,
        "numeric_unit",
    )
    assert seat_policy.term_eligibility("正式", tokens, 50) == (
        True,
        "quoted_term",
    )
    assert seat_policy.term_eligibility("2025", tokens, 168)[0] is False
    assert seat_policy.term_eligibility("电池", tokens, 100)[0] is False
    assert seat_policy.term_eligibility("标称", tokens, 10)[0] is False
    assert seat_policy.term_eligibility("一体", tokens, 9)[0] is False

    esg = seat_policy.extract_protected_tokens("公司的ESG目标是什么？")
    assert seat_policy.term_eligibility("ESG", esg, 7) == (True, "high_idf")
    assert seat_policy.term_eligibility("ESG", esg, 9) == (
        False,
        "not_protected",
    )


def test_strategy_resolution_and_default_off():
    assert seat_policy.resolve_strategy(None, False) == "off"
    assert seat_policy.resolve_strategy(None, True) == "legacy_early"
    assert seat_policy.resolve_strategy("gated_last", True) == "gated_last"
    with pytest.raises(ValueError):
        seat_policy.resolve_strategy("bad", False)


def test_s0_returns_natural_top5():
    result = seat_policy.apply_seat_strategy(
        _ranked_12(), [], "off", "问题"
    )
    assert [row["doc_id"] for row in result["selected_rows"]] == [1, 2, 3, 4, 5]
    assert result["extra_rows"] == []
    assert result["audit"]["inserted_count"] == 0


def test_s1_legacy_early_inserts_keyword_into_second_position():
    keyword_rows = [_keyword(12, 12, "净利润", 20)]
    result = seat_policy.apply_seat_strategy(
        _ranked_12(),
        keyword_rows,
        "legacy_early",
        "净利润是多少",
        max_reserved=2,
    )
    selected = result["selected_rows"]
    assert [row["doc_id"] for row in selected] == [1, 12, 2, 3, 4]
    assert selected[1]["keyword_seat"] is True
    assert selected[1]["keyword_seat_order"] == 1
    assert result["audit"]["inserted"][0]["pre_seat_rank"] == 12
    assert result["audit"]["replaced_items"][0]["doc_id"] == 5


def test_s2_gated_early_filters_broad_terms():
    keyword_rows = [
        _keyword(12, 12, "2025", 168),
        _keyword(11, 11, "SC-500", 6),
        _keyword(10, 10, "4000", 1),
        _keyword(9, 9, "高IDF", 3),
    ]
    result = seat_policy.apply_seat_strategy(
        _ranked_12(),
        keyword_rows,
        "gated_early",
        "2025年 SC-500 的 4000 次循环",
        max_reserved=2,
    )
    selected = result["selected_rows"]
    seats = [row for row in selected if row.get("keyword_seat")]
    assert [row["matched_term"] for row in seats] == ["4000", "SC-500"]
    assert all(row["matched_term"] != "2025" for row in seats)


def test_s3_and_s4_only_use_last_slot():
    keyword_rows = [
        _keyword(12, 12, "2025", 168),
        _keyword(8, 8, "SC-500", 6),
        _keyword(10, 10, "电池", 100),
    ]
    ungated = seat_policy.apply_seat_strategy(
        _ranked_12(),
        keyword_rows,
        "ungated_last",
        "2025年 SC-500 电池",
    )
    assert [row["doc_id"] for row in ungated["selected_rows"]] == [1, 2, 3, 4, 12]

    gated = seat_policy.apply_seat_strategy(
        _ranked_12(),
        keyword_rows,
        "gated_last",
        "SC-500 电池",
    )
    assert [row["doc_id"] for row in gated["selected_rows"]] == [1, 2, 3, 4, 8]
    assert gated["selected_rows"][4]["keyword_seat"] is True
    assert gated["audit"]["inserted"][0]["position"] == 5
    assert gated["audit"]["replaced_items"][0]["doc_id"] == 5


def test_s4_skips_candidates_already_in_natural_top5():
    keyword_rows = [
        _keyword(3, 3, "SC-500", 6),
        _keyword(8, 8, "4000", 1),
    ]
    result = seat_policy.apply_seat_strategy(
        _ranked_12(),
        keyword_rows,
        "gated_last",
        "SC-500 4000 次",
    )
    assert result["selected_rows"][4]["doc_id"] == 8
    assert all(
        item["candidate"]["doc_id"] != 3
        for item in result["audit"]["eligible_candidates"]
    )


def test_s5_keeps_natural_top5_and_adds_sixth_extra_context():
    keyword_rows = [_keyword(8, 8, "SC-500", 6)]
    result = seat_policy.apply_seat_strategy(
        _ranked_12(),
        keyword_rows,
        "extra_context",
        "SC-500 是什么",
    )
    assert [row["doc_id"] for row in result["selected_rows"]] == [1, 2, 3, 4, 5]
    assert [row["doc_id"] for row in result["extra_rows"]] == [8]
    assert result["audit"]["inserted_count"] == 0
    assert result["audit"]["replaced_items"] == []
    assert result["audit"]["extra_context"][0]["doc_id"] == 8
    assert result["audit"]["extra_context"][0]["pre_seat_rank"] == 8


def test_e1_seat_report_builds_from_replayed_records():
    records = []
    for condition in ("C4", "C3"):
        for sid, strategy, position, gate in (
            ("S0", "off", "关闭", "—"),
            ("S1", "legacy_early", "第 2、4 位", "无门槛"),
            ("S2", "gated_early", "第 2、4 位", "有门槛"),
            ("S3", "ungated_last", "第 5 位", "无门槛"),
            ("S4", "gated_last", "第 5 位", "有门槛"),
            ("S5", "extra_context", "第 6 条", "有门槛"),
        ):
            for qid in ("q1", "q2"):
                hit = sid in ("S0", "S4", "S5") and qid == "q1"
                records.append(
                    {
                        "experiment": "E1-S",
                        "condition": condition,
                        "strategy_id": sid,
                        "strategy": strategy,
                        "position_policy": position,
                        "gate_policy": gate,
                        "group_key": f"{condition}::{sid}",
                        "question_id": qid,
                        "question": "问题",
                        "domain": "product",
                        "gold_chunk_hit": hit,
                        "gold_chunk_rr": 1.0 if hit else 0.0,
                        "gold_chunk_in_context": hit or (sid == "S5" and qid == "q2"),
                        "gold_chunk_fused_candidate_rate": True,
                        "gold_chunk_in_fused_candidates": True,
                        "answer_matched_hit": hit,
                        "answer_matched_rr": 1.0 if hit else 0.0,
                        "answer_text_hit": hit,
                        "answer_text_rr": 1.0 if hit else 0.0,
                        "injected_chars": 1000,
                        "extra_context_chars": 200 if sid == "S5" else 0,
                        "extra_context_count": 1 if sid == "S5" else 0,
                        "context_count": 6 if sid == "S5" else 5,
                        "returned": [],
                        "returned_count": 5,
                        "seat_present": sid in ("S1", "S2", "S3", "S4"),
                        "seat_info": {
                            "attempted": [],
                            "inserted": [],
                            "duplicate_skipped": [],
                            "replaced_items": [],
                            "original_top5": [],
                        },
                        "timings": {"capture_retrieval_ms": 10, "replay_ms": 0.1},
                        "error": None,
                    }
                )
    metadata = {
        "code_commit": "abc",
        "data_version": "22 docs / 865 chunks",
        "embedding_model": "BAAI/bge-m3",
        "reranker_model": "BAAI/bge-reranker-v2-m3",
        "seat_gate_version": "seat-gate-v1",
        "gate_calibration_dev": {"idf_df_max": 8},
        "strategies": [
            {"id": sid, "strategy": strategy, "position": position, "gate": gate}
            for sid, strategy, position, gate in (
                ("S0", "off", "关闭", "—"),
                ("S1", "legacy_early", "第 2、4 位", "无门槛"),
                ("S2", "gated_early", "第 2、4 位", "有门槛"),
                ("S3", "ungated_last", "第 5 位", "无门槛"),
                ("S4", "gated_last", "第 5 位", "有门槛"),
                ("S5", "extra_context", "第 6 条", "有门槛"),
            )
        ],
    }
    report = build_e1_seat_report(
        records,
        metadata,
        test_dataset="docs/experiments/datasets/qa_v2_clean_e1.json",
        output_path="results.jsonl",
        command="cmd",
    )
    assert "E1-S" in report
    assert "表 E1S-3" in report
    assert "S4" in report
    assert "Context Coverage" in report
