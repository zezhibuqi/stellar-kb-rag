"""E3 实验脚本的离线单测：判分、统计、报告、计量与限流重试。"""

import json

import agent_tools
import llm
from experiments import run_e3


def _judge_rows(code):
    return {
        "code_commit": code,
        "dataset": run_e3.DATASET_PATH,
        "dataset_sha256": "x",
        "branch": "exp/e3-trigger",
        "model_id": "deepseek-flash",
        "model": "deepseek-flash",
        "temperature": 0.0,
        "embedding_model": "bge-m3",
        "reranker_model": "bge-reranker",
        "data_version": "22 docs / 865 chunks",
        "retrieval_protocol": "fixture",
    }


def _record(condition, qid, *, gold, triggered, grade, domain="finance"):
    cell = (
        "TP"
        if gold and triggered
        else "FN"
        if gold
        else "FP"
        if triggered
        else "TN"
    )
    return {
        "condition": condition,
        "question_id": qid,
        "question": f"question-{qid}",
        "domain": domain,
        "type": "chain" if gold else "single_hop",
        "needs_round2_gold": gold,
        "triggered_round2": triggered,
        "confusion_cell": cell,
        "grade": grade,
        "grade_auto": grade,
        "grade_reason": "fixture",
        "grade_reason_auto": "fixture",
        "reviewed": False,
        "answer": f"answer-{condition}-{qid}",
        "error": None,
        "fallback": False,
        "single_hop": not gold and not triggered,
        "round_two_sub_questions": 1 if triggered else 0,
        "llm_calls": 4 if triggered else 2,
        "extra_llm_calls": 1 if triggered else 0,
        "usage": {"total_tokens": 400 if triggered else 200},
        "extra_usage": {"total_tokens": 100 if triggered else 0},
        "timings": {"wall_ms": 1000 if triggered else 500},
        "attempts": 1,
    }


def test_grade_answer_separates_exact_paraphrase_partial_wrong_and_empty():
    item = {
        "required_all": ["增加 61,689,280 千元"],
        "answer_must_contain": ["423,701,834", "362,012,554"],
    }
    assert run_e3.grade_answer("增加 61,689,280 千元", item)[0] == 4
    assert run_e3.grade_answer("增加了61689280千元", item)[0] == 3
    assert run_e3.grade_answer("423,701,834 千元", item)[0] == 2
    assert run_e3.grade_answer("完全无关", item)[0] == 1
    assert run_e3.grade_answer("", item)[0] == 0


def test_summarize_e3_confusion_rates_and_cost():
    records = [
        _record("Before", "p1", gold=True, triggered=True, grade=4),
        _record("Before", "p2", gold=True, triggered=False, grade=2),
        _record("Before", "n1", gold=False, triggered=False, grade=3),
        _record("Before", "n2", gold=False, triggered=True, grade=1),
        _record("After", "p1", gold=True, triggered=True, grade=4),
        _record("After", "p2", gold=True, triggered=True, grade=3),
        _record("After", "n1", gold=False, triggered=False, grade=4),
        _record("After", "n2", gold=False, triggered=False, grade=3),
    ]
    summary = run_e3.summarize_e3(records)
    assert summary["Before"]["confusion"] == {"TP": 1, "FN": 1, "FP": 1, "TN": 1}
    assert summary["Before"]["miss_rate"] == 0.5
    assert summary["Before"]["over_trigger_rate"] == 0.5
    assert summary["Before"]["f1"] == 0.5
    assert summary["After"]["f1"] == 1.0
    assert summary["After"]["complete_rate"] == 0.5
    assert summary["After"]["usable_rate"] == 1.0
    assert summary["After"]["avg_total_tokens"] == 300

    comparison = run_e3.compare_conditions(records)
    assert comparison["paired"] == 4
    assert comparison["score_delta_after_minus_before"] == 1.0
    assert comparison["complete_correct"]["p_value"] == 1.0


def test_report_and_judgment_override_are_reproducible():
    records = [
        _record("Before", "p1", gold=True, triggered=True, grade=4),
        _record("Before", "n1", gold=False, triggered=False, grade=2),
        _record("After", "p1", gold=True, triggered=True, grade=4),
        _record("After", "n1", gold=False, triggered=False, grade=3),
    ]
    report = run_e3.build_e3_report(
        records,
        _judge_rows("abc123"),
        output_path="docs/experiments/e3/results.jsonl",
        command="fixture-command",
    )
    assert "表 E3-1 触发决策混淆矩阵" in report
    assert "McNemar p" in report
    assert "bootstrap 95% CI" in report
    assert "错误与边界案例" in report
    assert "Before" in report and "After" in report

    # 可审计复核：自动档保持不动，final_level 覆盖最终统计口径。
    records[1]["grade_source"] = "auto_rubric_v1"
    judgments = [
        {
            "condition": row["condition"],
            "question_id": row["question_id"],
            "final_level": 3 if row["question_id"] == "n1" else row["grade"],
            "rationale": "复核理由" if row["question_id"] == "n1" else "fixture",
            "reviewed": True,
        }
        for row in records
    ]
    payload = {"items": judgments}
    # 用临时目录验证 JSON 落盘与读回；文件写由测试夹具路径隔离。
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "judgments.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        updated = run_e3.apply_judgments(records, path)
        assert next(row for row in updated if row["question_id"] == "n1")["grade"] == 3
        assert all(row["reviewed"] for row in updated)
        assert all(row["grade_source"] == "assistant_review" for row in updated)

        override_path = Path(directory) / "manual_review.json"
        override_path.write_text(
            json.dumps(
                {
                    "default_rationale": "逐题复核，与自动初判一致。",
                    "overrides": {
                        "Before::p1": {
                            "final_level": 3,
                            "rationale": "有轻微表述问题",
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        fresh = [dict(row, grade=row["grade_auto"], reviewed=False) for row in records]
        updated = run_e3.apply_judgments(fresh, path, override_path)
        changed = next(row for row in updated if row["condition"] == "Before" and row["question_id"] == "p1")
        unchanged = next(row for row in updated if row["condition"] == "After" and row["question_id"] == "p1")
        assert changed["grade"] == 3
        assert changed["grade_reason"] == "有轻微表述问题"
        assert changed["grade_auto"] == 4
        assert unchanged["grade"] == unchanged["grade_auto"] == 4
        assert unchanged["grade_reason"] == "逐题复核，与自动初判一致。"
        assert all(row["reviewed"] for row in updated)


def test_llm_instrumentation_forwards_usage_and_restores(monkeypatch):
    def fake_invoke_json(prompt, temperature=0.0, max_tokens=None, usage=None):
        usage.update(
            {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
        )
        return {"ok": True}

    monkeypatch.setattr(llm, "invoke_json", fake_invoke_json)
    sink = {}
    with run_e3.LLMInstrumentation() as instrumentation:
        assert llm.invoke_json("p", max_tokens=5, usage=sink) == {"ok": True}
    assert sink["total_tokens"] == 10
    assert instrumentation.snapshot()[0]["usage"]["total_tokens"] == 10
    assert llm.invoke_json is fake_invoke_json


def test_retrieval_controller_caches_and_retries_rate_limit(monkeypatch):
    calls = []
    original = agent_tools.build_knowledge_search

    def fake_build(user_role, **kwargs):
        attempts = {"n": 0}

        def search(query):
            calls.append(query)
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("429 TPM limit reached")
            return {"status": "ok", "items": [query]}

        return search

    monkeypatch.setattr(agent_tools, "build_knowledge_search", fake_build)
    with run_e3.RetrievalController(
        pace_seconds=0.0, max_retries=1, retry_backoff_seconds=0.0
    ) as controller:
        tool = agent_tools.build_knowledge_search("admin")
        controller.set_run("run-a")
        first = tool("SC-300")
        controller.set_run("run-b")
        second = tool("SC-300")
        events = controller.events_for("run-b")
        stats = controller.stats()

    assert first == second == {"status": "ok", "items": ["SC-300"]}
    assert calls == ["SC-300", "SC-300"]
    assert events[0]["cache_hit"] is True
    assert stats["unique_network_queries"] == 1
    assert stats["retry_attempts"] == 1
    assert agent_tools.build_knowledge_search is fake_build
    monkeypatch.setattr(agent_tools, "build_knowledge_search", original)

