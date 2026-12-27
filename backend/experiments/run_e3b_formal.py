"""E3-B 冻结诊断集正式运行：同题固定真实 plan，Before/After 规则配对。

JSON 子调用可跨条件回放以固定首轮覆盖；流式合成始终真实调用，不缓存。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
DIAG_ROOT = (BACKEND_DIR / "data/e3-b-bridge-v1").resolve()
os.environ["DATABASE_URL"] = str(DIAG_ROOT / "app.db")
os.environ["CHROMA_PERSIST_DIR"] = str(DIAG_ROOT / "chroma")
os.environ["JWT_SECRET_KEY"] = "e3-b-diagnostic-only-not-production"
sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402
import llm  # noqa: E402
import orchestrator  # noqa: E402
from config import Config  # noqa: E402
from experiments import run_e3, run_e3_replay  # noqa: E402
from experiments.replay import LLMResponseCache, ReplayInstrumentation  # noqa: E402
from experiments.runner import collect_metadata, load_json, write_jsonl  # noqa: E402

ROOT = PROJECT_ROOT / "docs/experiments/e3-b-bridge"
QUESTIONS = ROOT / "questions.json"
CORPUS = ROOT / "corpus_documents.json"
FREEZE = ROOT / "freeze.json"
OUT_DIR = ROOT / "formal"
CONDITIONS = {
    "Before": {
        "trigger_rule": orchestrator.TRIGGER_RULE_COVERAGE_ONLY,
        "enable_chain_pool": False,
        "enable_gap_pool": True,
    },
    "After": {
        "trigger_rule": orchestrator.TRIGGER_RULE_EXPLICIT,
        "enable_chain_pool": True,
        "enable_gap_pool": True,
    },
}


@contextmanager
def fixed_plan(plan: dict):
    original = orchestrator.plan_question
    orchestrator.plan_question = lambda question, history=None: copy.deepcopy(plan)
    try:
        yield
    finally:
        orchestrator.plan_question = original


def run_case(
    question: dict,
    plan: dict,
    condition: str,
    *,
    metadata: dict,
    retrieval: run_e3.RetrievalController,
    cache: LLMResponseCache,
) -> dict:
    config = CONDITIONS[condition]
    run_key = f"{condition}::{question['id']}"
    retrieval.set_run(run_key)
    trace: dict = {}
    events = []
    error = None
    started = time.perf_counter()
    with fixed_plan(plan):
        with ReplayInstrumentation(cache, cache_stream=False) as instrumentation:
            try:
                for raw in orchestrator.run_enhanced(
                    question["question"],
                    "admin",
                    None,
                    trace,
                    trigger_rule=config["trigger_rule"],
                    enable_chain_pool=config["enable_chain_pool"],
                    enable_gap_pool=config["enable_gap_pool"],
                    allow_derived_arithmetic=False,
                    routing_policy=orchestrator.ROUTING_LEGACY_PARALLEL,
                ):
                    events.append(json.loads(raw))
            except Exception as exc:  # noqa: BLE001
                error = run_e3._safe_error(exc)
    wall_ms = (time.perf_counter() - started) * 1000
    calls = instrumentation.snapshot()
    answer = "".join(
        event.get("token", "") for event in events if "token" in event
    )
    done = next(
        (event for event in reversed(events) if event.get("done")), {}
    )
    item = {
        "id": question["id"],
        "question": question["question"],
        "domain": "e3-b-diagnostic",
        "type": question["type"],
        "difficulty": None,
        "needs_round2": question["requires_sequential_dependency"],
        "e3_label": question["requires_sequential_dependency"],
        "reference_answer": question["reference_answer"],
        "required_all": question["required_all"],
        "answer_must_contain": [],
    }
    record = run_e3._record_from_run(
        item=item,
        condition=condition,
        config=config,
        answer=answer,
        sources=done.get("sources") or [],
        events=events,
        trace=trace,
        calls=calls,
        retrieval_events=retrieval.events_for(run_key),
        wall_ms=wall_ms,
        error=error,
        attempt_history=[],
        metadata=metadata,
    )
    decision = trace.get("trigger_decision") or {}
    record.update(
        {
            "experiment": "E3-B",
            "question_type": question["type"],
            "requires_sequential_dependency": question[
                "requires_sequential_dependency"
            ],
            "expected_intermediate": question.get("expected_intermediate"),
            "source_file": question["source_file"],
            "target_document": question.get("target_document"),
            "plan_capture": plan,
            "plan_dependency_produced": any(
                item.get("depends_on")
                for item in plan.get("sub_questions") or []
            ),
            "chain_scheduled": sum(
                1
                for item in trace.get("sub_questions") or []
                if item.get("pool") == orchestrator.POOL_CHAIN
            ),
            "gap_scheduled": sum(
                1
                for item in trace.get("sub_questions") or []
                if item.get("pool") == orchestrator.POOL_GAP
            ),
            "network_llm_calls": sum(
                not call.get("cache_hit", False) for call in calls
            ),
            "replayed_json_calls": sum(
                bool(call.get("cache_hit")) for call in calls
            ),
            "synthesis_cache_allowed": False,
            "trigger_decision": decision,
            "usage": run_e3._sum_usage(calls),
        }
    )
    grade, reason = run_e3.grade_answer(answer, item, error=error)
    record.update(
        {
            "grade_auto": grade,
            "grade_reason_auto": reason,
            "grade": grade,
            "grade_reason": reason,
            "grade_source": "auto_rubric_v1",
            "reviewed": False,
        }
    )
    return record


def summarize(records: list[dict]) -> dict:
    out = {}
    for condition in ("Before", "After"):
        rows = [r for r in records if r["condition"] == condition]
        by = {}
        for kind in (
            "sequential_dependency",
            "multi_fact_parallel",
            "single_hop",
        ):
            sub = [r for r in rows if r["question_type"] == kind]
            by[kind] = {
                "n": len(sub),
                "triggered": sum(r["triggered_round2"] for r in sub),
                "chain": sum(r["chain_scheduled"] for r in sub),
                "gap": sum(r["gap_scheduled"] for r in sub),
                "grades": dict(sorted(Counter(r["grade"] for r in sub).items())),
                "avg_calls": sum(r["llm_calls"] for r in sub) / len(sub)
                if sub
                else 0,
                "avg_tokens": sum(r["usage"]["total_tokens"] for r in sub) / len(sub)
                if sub
                else 0,
            }
        out[condition] = {"by_type": by}
    return out


def main() -> None:
    if Path(Config.DATABASE_URL).resolve() != DIAG_ROOT / "app.db":
        raise RuntimeError("未指向诊断数据库")
    chroma_store.COLLECTION_NAME = "e3_b_bridge_diagnostic_v1"
    chroma_store.reset()
    freeze = load_json(FREEZE)
    for path, expected in (
        (QUESTIONS, freeze["questions"]["sha256"]),
        (CORPUS, freeze["corpus_documents_sha256"]),
    ):
        got = hashlib.sha256(path.read_bytes()).hexdigest()
        if got != expected:
            raise RuntimeError(f"冻结哈希不一致：{path.name} {got}")
    questions = load_json(QUESTIONS)["questions"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if (OUT_DIR / "results.jsonl").exists():
        raise RuntimeError("正式 E3-B 已运行；冻结集禁止重复跑")
    config_temp = Config.LLM_TEMPERATURE
    Config.LLM_TEMPERATURE = 0.0
    metadata = collect_metadata()
    metadata.update(
        {
            "experiment": "E3-B",
            "title": "受控桥接语料端到端实验",
            "diagnostic_only": True,
            "llm_called": True,
            "temperature": 0.0,
            "model_id": llm.get_active_provider().id,
            "model": llm.get_active_provider().model,
            "collection": "e3_b_bridge_diagnostic_v1",
            "freeze": freeze,
            "generated_at": datetime.now().astimezone().isoformat(),
            "protocol": (
                "每题正式捕获一次真实 plan；Before/After 在同一 plan 上配对。"
                "JSON 规划/子答案同提示词可回放以固定首轮覆盖；流式合成禁止缓存、分别真实调用。"
            ),
        }
    )
    cache = LLMResponseCache()
    records = []
    plans = {}
    with run_e3.RetrievalController(
        pace_seconds=0.8, max_retries=6, retry_backoff_seconds=10
    ) as retrieval:
        try:
            for index, question in enumerate(questions, start=1):
                plan_started = time.perf_counter()
                plan = orchestrator.plan_question(question["question"], None)
                plan_ms = int((time.perf_counter() - plan_started) * 1000)
                plans[question["id"]] = {
                    "plan": plan,
                    "plan_ms": plan_ms,
                    "plan_usage": plan.get("usage") or {},
                }
                order = (
                    ("Before", "After")
                    if index % 2
                    else ("After", "Before")
                )
                for condition in order:
                    record = run_case(
                        question,
                        plan,
                        condition,
                        metadata=metadata,
                        retrieval=retrieval,
                        cache=cache,
                    )
                    record["formal_plan_ms"] = plan_ms
                    record["formal_plan_usage"] = plan.get("usage") or {}
                    records.append(record)
                    print(
                        f"[E3-B] {index}/36 {question['id']} {condition}: "
                        f"type={question['type']} dep={record['plan_dependency_produced']} "
                        f"trigger={record['triggered_round2']} "
                        f"chain={record['chain_scheduled']} gap={record['gap_scheduled']} "
                        f"grade={record['grade']} calls={record['llm_calls']} "
                        f"tokens={record['usage']['total_tokens']} "
                        f"error={record.get('error') or '-'}",
                        flush=True,
                    )
        finally:
            Config.LLM_TEMPERATURE = config_temp
        metadata["retrieval_cache"] = retrieval.stats()
    order_q = {q["id"]: i for i, q in enumerate(questions)}
    records.sort(
        key=lambda r: (order_q[r["question_id"]], r["condition"] == "Before")
    )
    write_jsonl(OUT_DIR / "results.jsonl", records)
    metadata.update(
        {
            "formal_plans": plans,
            "llm_response_cache": cache.stats(),
            "summary": summarize(records),
            "rows": len(records),
        }
    )
    run_e3._write_json(OUT_DIR / "metadata.json", metadata)
    (OUT_DIR / "summary.json").write_text(
        json.dumps(metadata["summary"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"rows": len(records), "summary": metadata["summary"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
