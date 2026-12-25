"""E2 实验 harness 的离线单测：不访问真实 API。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import agent_tools
import llm
from experiments import run_e2


def test_frozen_e2_dataset_validation_passes():
    rows = run_e2.load_json(run_e2.DATASET_PATH)
    manifest_sha = run_e2.file_sha256(run_e2.MANIFEST_PATH)
    dataset_sha = run_e2.file_sha256(run_e2.DATASET_PATH)
    run_e2._validate_dataset(rows, manifest_sha, dataset_sha)


def test_grade_answer_handles_must_refuse_and_negative_numbers():
    refuse = {
        "judge_rule": "must_refuse",
        "expected_behavior": "refuse",
        "required_all": [],
        "reference_answer": ["无法从现有资料回答"],
    }
    assert run_e2.grade_answer("现有资料未提供该信息，无法回答。", refuse)[0] == 4
    assert run_e2.grade_answer("预计约为 100 亿元。", refuse)[0] == 1

    negative = {
        "expected_behavior": "answer",
        "required_all": ["投资活动 -94,475,790 千元"],
        "answer_must_contain": ["-94,475,790"],
        "reference_answer": ["投资活动 -94,475,790 千元"],
    }
    assert run_e2.grade_answer("投资活动 -94,475,790 千元", negative)[0] == 4
    assert run_e2.grade_answer("投资活动为 -94,475,790 千元。", negative)[0] == 3
    assert run_e2.grade_answer("投资活动为 94475790 千元。", negative)[0] == 1


def test_llm_instrumentation_collects_usage_and_restores(monkeypatch):
    calls: dict = {}

    def fake_invoke_json(prompt, temperature=0.0, max_tokens=None, usage=None):
        calls["temperature"] = temperature
        usage.update(
            {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}
        )
        return {"ok": True}

    def fake_stream(prompt, temperature=None, max_tokens=None, usage=None):
        yield "答"
        usage.update(
            {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}
        )

    monkeypatch.setattr(llm, "invoke_json", fake_invoke_json)
    monkeypatch.setattr(llm, "stream", fake_stream)
    with run_e2.LLMInstrumentation() as instrumentation:
        mark = instrumentation.mark()
        sink: dict = {}
        assert llm.invoke_json("p", usage=sink) == {"ok": True}
        assert sink["total_tokens"] == 10
        assert list(llm.stream("p")) == ["答"]
        rows = instrumentation.calls_since(mark)
    assert [row["kind"] for row in rows] == ["invoke_json", "stream"]
    assert rows[1]["usage"]["total_tokens"] == 6
    assert rows[1]["_first_token_at"] is not None
    assert llm.invoke_json is fake_invoke_json
    assert llm.stream is fake_stream


def test_retrieval_controller_retries_transient_without_cache(monkeypatch):
    attempts = {"n": 0}

    def fake_build(*args, **kwargs):
        def search(query):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("429 rate limit")
            return {"items": [{"text": query}]}

        return search

    monkeypatch.setattr(agent_tools, "build_knowledge_search", fake_build)
    with run_e2.RetrievalController(
        pace_seconds=0.0, max_retries=2, retry_backoff_seconds=0.0
    ) as controller:
        controller.set_run("run-a")
        result = agent_tools.build_knowledge_search()("问题")
        events = controller.events_for("run-a")
        stats = controller.stats()
    assert result["items"][0]["text"] == "问题"
    assert attempts["n"] == 2
    assert events[0]["attempts"] == 2
    assert len(events[0]["errors"]) == 1
    assert stats["retry_attempts"] == 1
    assert stats["cache_hits"] == 0


def _record(
    question_id: str,
    condition: str,
    run_index: int,
    grade: int,
    total_ms: float,
    *,
    tokens: int = 100,
    calls: int = 2,
    question_type: str = "single_hop",
):
    return {
        "question_id": question_id,
        "condition": condition,
        "run_index": run_index,
        "type": question_type,
        "grade": grade,
        "error": None,
        "fallback": condition == "enhanced" and run_index == 1,
        "fallback_reason": "planner_failed"
        if condition == "enhanced" and run_index == 1
        else None,
        "llm_calls": calls,
        "retrieval_calls": 1,
        "retrieval_retry_attempts": 0,
        "timings": {"ttft_ms": total_ms / 4, "total_ms": total_ms},
        "usage": {
            "prompt_tokens": tokens - 10,
            "completion_tokens": 10,
            "total_tokens": tokens,
            "usage_missing_calls": 0,
        },
    }


def test_summary_uses_first_run_for_accuracy_and_three_run_medians_for_latency():
    records = []
    for run_index, std_grade, enh_grade in ((1, 4, 3), (2, 0, 0), (3, 0, 0)):
        records.extend(
            [
                _record("q1", "standard", run_index, std_grade, 100 * run_index),
                _record(
                    "q1",
                    "enhanced",
                    run_index,
                    enh_grade,
                    200 * run_index,
                    tokens=200,
                    calls=4,
                ),
            ]
        )
    summary = run_e2.summarize(records)
    std = summary["overall"]["standard"]
    enh = summary["overall"]["enhanced"]
    assert std["accuracy_n"] == 1
    assert std["full_correct_rate"] == 1.0
    assert enh["full_correct_rate"] == 0.0
    assert enh["usable_rate"] == 1.0
    assert std["avg_total_tokens"] == 100
    assert enh["avg_llm_calls"] == 4
    assert std["total_p50_ms"] == 200
    assert enh["total_p50_ms"] == 400
    assert enh["fallback_rate"] == 1 / 3
    paired = run_e2.paired_statistics(records)["overall"]
    assert paired["paired"] == 1
    assert paired["full_correct"]["mcnemar"]["first_only"] == 1
    assert paired["paired_median_total_latency_ms"]["n"] == 1


def test_wilcoxon_assigns_ranks_to_original_order_and_drops_zero():
    result = run_e2.wilcoxon_signed_rank([3.0, 0.0, 1.0, 2.0])
    # 非零差的绝对值秩：3→4，1→1，2→2，全部为正号。
    assert result["n"] == 3
    assert result["positive_rank_sum"] == 6.0
    assert result["negative_rank_sum"] == 0.0
    assert 0 <= result["p_value"] <= 1


def test_attempt_totals_aggregates_retries_and_formats_tiny_p():
    totals = run_e2._attempt_totals(
        [
            {
                "error": None,
                "fallback": False,
                "calls": [
                    {
                        "status": "ok",
                        "usage": {
                            "prompt_tokens": 3,
                            "completion_tokens": 2,
                            "total_tokens": 5,
                        },
                    }
                ],
                "retrieval_events": [
                    {"attempts": 3, "errors": ["429", "429"]},
                    {"attempts": 1, "errors": []},
                ],
            }
        ]
    )
    assert totals["retrieval_logical_calls"] == 2
    assert totals["retrieval_network_attempts"] == 4
    assert totals["retrieval_retry_attempts"] == 2
    assert totals["usage"]["total_tokens"] == 5
    assert run_e2._fmt_p(5.78e-18) == "5.78e-18"


def test_apply_judgments_records_single_reviewer_override():
    item = {
        "id": "q1",
        "question_id": "q1",
        "condition": "standard",
        "run_index": 1,
        "answer": "423,701,834",
        "reference_answer": ["423,701,834 千元"],
        "required_all": ["423,701,834 千元"],
        "answer_must_contain": ["423,701,834"],
        "expected_behavior": "answer",
        "judge_rule": None,
        "error": None,
    }
    record = {**item, "_dataset_item": item}
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
        tmp_path = Path(directory)
        judgments_path = tmp_path / "judgments.json"
        review_path = tmp_path / "manual_review.json"
        review_path.write_text(
            json.dumps(
                {
                    "reviewer": "assistant-single-reviewer-v1",
                    "items": {
                        "standard|q1": {
                            "final_grade": 3,
                            "reason": "数值正确但未写单位",
                        }
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        rows = run_e2.apply_judgments([record], judgments_path, review_path)
    assert rows[0]["auto_grade"] == 3
    assert rows[0]["grade"] == 3
    assert rows[0]["reviewed"] is True
    assert rows[0]["grade_reason"] == "数值正确但未写单位"
