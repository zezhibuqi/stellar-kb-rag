"""E3-A：固定 plan 的第二轮链式机制实验。

首轮子答案与证据是冻结 fixture；不调用规划器、gap 池、算术修复或 LLM 响应缓存。
ChainOff/ChainOn 只改变显式依赖与 chain 池开关，第二跳子答案和最终合成均真实调用。
"""

from __future__ import annotations

import argparse
import copy
import json
import shlex
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402
import llm  # noqa: E402
import orchestrator  # noqa: E402
from config import Config  # noqa: E402
from experiments import run_e3  # noqa: E402
from experiments.runner import (  # noqa: E402
    collect_metadata,
    file_sha256,
    load_json,
    load_jsonl,
    write_jsonl,
)

PLANS_PATH = "docs/experiments/e3-a/fixed_plans.json"
OUT_DIR = "docs/experiments/e3-a"
REPEATS = 3
CONDITIONS = {
    "ChainOff": {
        "trigger_rule": orchestrator.TRIGGER_RULE_COVERAGE_ONLY,
        "enable_chain_pool": False,
        "enable_gap_pool": False,
    },
    "ChainOn": {
        "trigger_rule": orchestrator.TRIGGER_RULE_EXPLICIT,
        "enable_chain_pool": True,
        "enable_gap_pool": False,
    },
}
CONDITION_ORDER = ("ChainOff", "ChainOn")


def _norm_plan(plan: dict) -> dict:
    """转成 orchestrator 接受的标准 plan；固定字段单独留在 fixture 层。"""
    sub_questions = []
    for item in plan["sub_questions"]:
        sub_questions.append(
            {
                "id": item["id"],
                "query": item["query"],
                "source": item["source"],
                "filters": {},
                "aggregation": None,
                "depends_on": item.get("depends_on"),
            }
        )
    return {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": sub_questions,
        "truncated": 0,
        "fallback": False,
        "usage": {},
    }


def _chunk_row(doc_id: int, chunk_id: int) -> dict:
    conn = sqlite3.connect(Config.DATABASE_URL)
    try:
        row = conn.execute(
            "SELECT content, doc_id, chunk_id, domain, filename, start_line, "
            "parent_type, parent_start_line, parent_end_line "
            "FROM chunk_index WHERE doc_id=? AND chunk_id=?",
            (doc_id, chunk_id),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise KeyError(f"缺少 Gold 证据 ({doc_id}, {chunk_id})")
    return {
        "content": row[0],
        "doc_id": row[1],
        "chunk_id": row[2],
        "domain": row[3],
        "filename": row[4],
        "start_line": row[5],
        "parent_type": row[6],
        "parent_start_line": row[7],
        "parent_end_line": row[8],
    }


def _evidence(ref: dict) -> dict:
    row = _chunk_row(ref["doc_id"], ref["chunk_id"])
    text = chroma_store.expand_evidence_unit(
        row["doc_id"],
        row["parent_start_line"],
        row["parent_end_line"],
        row["start_line"],
        matched_text=row["content"],
    )
    return {
        **row,
        "chunk_type": (
            "table"
            if row["parent_type"] == "table"
            or row["content"].lstrip().startswith("|")
            else "text"
        ),
        "text": text or row["content"],
        "matched_text": row["content"],
    }


def _fixture_results(plan: dict) -> list[dict]:
    """冻结首轮结果：金标中间实体/并行答案 + Gold 证据，不发 LLM 请求。"""
    results = []
    for sub in plan["sub_questions"]:
        if sub.get("depends_on"):
            continue
        result = orchestrator._base_result(sub)
        evidence = [_evidence(ref) for ref in sub["gold_evidence"]]
        result.update(
            {
                "answer": sub["fixed_answer"],
                "coverage": sub["fixed_coverage"],
                "evidence_ids": list(range(1, len(evidence) + 1)),
                "key_entities": list(sub["fixed_key_entities"]),
                "evidence": evidence,
                "retrieval": [{"kind": "fixed_fixture"}],
                "elapsed_ms": 0,
                "usage": {},
            }
        )
        results.append(result)
    return results


def _mark_first_round_seen(state: dict | None, results: list[dict]) -> None:
    if state is None:
        return
    added = 0
    for result in results:
        for evidence in result.get("evidence") or []:
            key = chroma_store.evidence_unit_key(
                evidence.get("doc_id"),
                evidence.get("parent_start_line"),
                evidence.get("parent_end_line"),
                evidence.get("chunk_id"),
            )
            if key not in state["seen"]:
                state["seen"].add(key)
                added += 1
    state["round1"] = state.get("round1", 0) + added


@contextmanager
def _fixed_plan_context(plan: dict, fixtures: list[dict]):
    original_plan = orchestrator.plan_question
    original_answer = orchestrator.answer_sub_questions
    normalized = _norm_plan(plan)

    def fixed_answer(
        sub_plan,
        question,
        search_tool,
        order_tool,
        history=None,
        state=None,
        timeout=None,
        provider=None,
        validate_entities=True,
        audit_coverage=True,
    ):
        items = sub_plan.get("sub_questions") or []
        first_round = all(
            item.get("pool") not in (orchestrator.POOL_CHAIN, orchestrator.POOL_GAP)
            for item in items
        )
        if first_round:
            _mark_first_round_seen(state, fixtures)
            return copy.deepcopy(fixtures)
        return original_answer(
            sub_plan,
            question,
            search_tool,
            order_tool,
            history,
            state,
            timeout,
            provider=provider,
            validate_entities=validate_entities,
            audit_coverage=audit_coverage,
        )

    orchestrator.plan_question = lambda question, history=None: copy.deepcopy(normalized)
    orchestrator.answer_sub_questions = fixed_answer
    try:
        yield
    finally:
        orchestrator.plan_question = original_plan
        orchestrator.answer_sub_questions = original_answer


def _mechanism_fields(plan: dict, trace: dict) -> dict:
    round_two = [
        item
        for item in trace.get("sub_questions") or []
        if item.get("pool") == orchestrator.POOL_CHAIN
    ]
    expected = [
        item
        for item in plan["sub_questions"]
        if item.get("depends_on")
    ]
    expected_queries = [item["filled_query"] for item in expected]
    actual_queries = [item.get("query", "") for item in round_two]
    placeholder_filled = bool(expected) and (
        actual_queries == expected_queries
        and all("{" not in query and "}" not in query for query in actual_queries)
    )
    evidence_keys = {
        (ev.get("doc_id"), ev.get("chunk_id"))
        for item in round_two
        for ev in item.get("evidence") or []
    }
    target_keys = {
        (ref["doc_id"], ref["chunk_id"])
        for item in expected
        for ref in item["gold_evidence"]
    }
    target_hit = bool(target_keys & evidence_keys)
    return {
        "chain_scheduled": len(round_two),
        "placeholder_filled": placeholder_filled,
        "target_evidence_hit": target_hit,
        "round_two_queries": actual_queries,
        "round_two_evidence": sorted(evidence_keys),
        "target_evidence": sorted(target_keys),
    }


def run_case(
    plan: dict,
    condition: str,
    repeat: int,
    *,
    fixtures: list[dict],
    metadata: dict,
    retrieval: run_e3.RetrievalController,
) -> dict:
    config = CONDITIONS[condition]
    run_key = f"{condition}::{plan['id']}::r{repeat}"
    retrieval.set_run(run_key)
    trace: dict = {}
    events: list[dict] = []
    error = None
    started = time.perf_counter()
    with _fixed_plan_context(plan, fixtures):
        with run_e3.LLMInstrumentation() as instrumentation:
            try:
                for raw in orchestrator.run_enhanced(
                    plan["question"],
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
        "id": plan["id"],
        "question": plan["question"],
        "domain": "e3-a-fixed",
        "type": plan["kind"],
        "difficulty": None,
        "needs_round2": plan["kind"] == "sequential_dependency",
        "e3_label": plan["kind"] == "sequential_dependency",
        "reference_answer": plan["reference_answer"],
        "required_all": plan["required_all"],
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
    record.update(
        {
            "experiment": "E3-A",
            "plan_id": plan["id"],
            "plan_kind": plan["kind"],
            "repeat": repeat,
            "fixed_intermediate_entity": plan.get("intermediate_entity"),
            "fixed_first_round_results": fixtures,
            "mechanism": _mechanism_fields(plan, trace),
            "network_llm_calls": len(calls),
            "replayed_llm_calls": 0,
            "allow_derived_arithmetic": False,
            "first_round_llm_called": False,
            "planning_llm_called": False,
        }
    )
    record["grade_auto"] = run_e3.grade_answer(answer, item, error=error)[0]
    record["grade_reason_auto"] = run_e3.grade_answer(answer, item, error=error)[1]
    record["grade"] = record["grade_auto"]
    record["grade_reason"] = record["grade_reason_auto"]
    return record


def summarize(records: list[dict]) -> dict:
    summary = {}
    for condition in CONDITION_ORDER:
        rows = [r for r in records if r["condition"] == condition]
        if not rows:
            continue
        kinds = {}
        for kind in ("sequential_dependency", "multi_fact_parallel"):
            subset = [r for r in rows if r["plan_kind"] == kind]
            kinds[kind] = {
                "n": len(subset),
                "chain_scheduled": sum(r["mechanism"]["chain_scheduled"] for r in subset),
                "placeholder_filled": sum(r["mechanism"]["placeholder_filled"] for r in subset),
                "target_evidence_hit": sum(r["mechanism"]["target_evidence_hit"] for r in subset),
                "grade_counts": dict(sorted(Counter(r["grade"] for r in subset).items())),
            }
        summary[condition] = {
            "n": len(rows),
            "errors": sum(bool(r.get("error")) for r in rows),
            "kinds": kinds,
            "avg_llm_calls": sum(r["llm_calls"] for r in rows) / len(rows),
            "avg_extra_llm_calls": sum(r["extra_llm_calls"] for r in rows) / len(rows),
            "avg_tokens": sum(r["usage"]["total_tokens"] for r in rows) / len(rows),
            "avg_extra_tokens": sum(r["extra_usage"]["total_tokens"] for r in rows) / len(rows),
            "avg_wall_ms": sum(r["timings"]["wall_ms"] for r in rows) / len(rows),
            "grade_counts": dict(sorted(Counter(r["grade"] for r in rows).items())),
        }
    return summary


def _plan_mechanism_pass(records: list[dict], plan_id: str, condition: str) -> bool:
    rows = [
        r for r in records
        if r["plan_id"] == plan_id and r["condition"] == condition
    ]
    return bool(rows) and all(
        r["mechanism"]["placeholder_filled"]
        and r["mechanism"]["target_evidence_hit"]
        for r in rows
    )


def build_report(records: list[dict], metadata: dict, command: str) -> str:
    summary = summarize(records)
    off = summary["ChainOff"]
    on = summary["ChainOn"]
    dependency_ids = sorted(
        {r["plan_id"] for r in records if r["plan_kind"] == "sequential_dependency"}
    )
    parallel_ids = sorted(
        {r["plan_id"] for r in records if r["plan_kind"] == "multi_fact_parallel"}
    )
    dep_pass = sum(_plan_mechanism_pass(records, pid, "ChainOn") for pid in dependency_ids)
    dep_off = sum(_plan_mechanism_pass(records, pid, "ChainOff") for pid in dependency_ids)
    parallel_chain_on = sum(
        any(r["condition"] == "ChainOn" and r["mechanism"]["chain_scheduled"] > 0
            for r in records if r["plan_id"] == pid)
        for pid in parallel_ids
    )
    passed = dep_pass >= 7 and dep_off == 0 and parallel_chain_on == 0
    lines = [
        "# E3-A 固定 plan 机制实验报告",
        "",
        "## 目的与协议",
        "",
        "绕过 LLM 规划，只验证 `depends_on → 占位符填实 → chain pool → 新证据 → 答案`。",
        "",
        "- 8 条真顺序依赖 + 4 条多事实并行；每题 ChainOff/ChainOn × 3 次，共 72 条。",
        "- 首轮子答案与证据是冻结 fixture；首轮不调用 LLM，不启用 gap、算术修复或响应缓存。",
        "- ChainOff：coverage_only + chain off + gap off；ChainOn：explicit + chain on + gap off。",
        "- 第二跳子答案与最终合成都真实调用；相同第二跳检索可复用检索缓存，但 LLM 不缓存。",
        "",
        f"- 代码提交：`{metadata['code_commit']}`；分支：`{metadata['branch']}`。",
        f"- 模型：`{metadata['model_id']}`；温度：`{metadata['temperature']}`。",
        f"- 计划集：`{metadata['plans_path']}`；SHA-256 `{metadata['plans_sha256']}`。",
        f"- 运行命令：`{command}`。",
        "",
        "## 机制结果",
        "",
        "| 条件 | 类型 | 记录数 | chain 触发/子题 | 占位符填实 | 第二跳证据命中 | 答案档分布 |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for condition in CONDITION_ORDER:
        for kind in ("sequential_dependency", "multi_fact_parallel"):
            block = summary[condition]["kinds"][kind]
            grades = ", ".join(f"{k}×{v}" for k, v in block["grade_counts"].items())
            lines.append(
                f"| {condition} | {kind} | {block['n']} | {block['chain_scheduled']} | "
                f"{block['placeholder_filled']} | {block['target_evidence_hit']} | {grades} |"
            )
    lines += [
        "",
        "## 机制门槛",
        "",
        f"- 8 条依赖 plan 中，ChainOn 填实并命中第二跳证据：{dep_pass}/8（要求 ≥7）。",
        f"- ChainOff 满足填实并命中：{dep_off}/8（要求 0）。",
        f"- 4 条并行 plan 中，ChainOn 进入 chain：{parallel_chain_on}/4（要求 0）。",
        f"- 总判定：**{'PASS' if passed else 'FAIL'}**。",
        "",
        "## 成本",
        "",
        "| 条件 | 平均 LLM 调用 | 其中二轮子答案调用 | 平均 tokens | 其中二轮 tokens | 平均墙钟 ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition in CONDITION_ORDER:
        s = summary[condition]
        lines.append(
            f"| {condition} | {s['avg_llm_calls']:.2f} | {s['avg_extra_llm_calls']:.2f} | "
            f"{s['avg_tokens']:.0f} | {s['avg_extra_tokens']:.0f} | {s['avg_wall_ms']:.0f} |"
        )
    lines += [
        "",
        "> 首轮 fixture 不计 LLM/token/延迟；墙钟只含条件特定的第二跳与合成调用，"
        "不包含固定首轮构造成本，不能直接外推生产端到端延迟。",
        "",
        "## 逐 plan 审计",
        "",
        "| Plan | 类型 | ChainOff 档位 | ChainOn 档位 | Off chain | On chain/填实/证据 |",
        "| --- | --- | --- | --- | ---: | --- |",
    ]
    for plan in metadata["plans"]:
        pid = plan["id"]
        off_rows = [r for r in records if r["plan_id"] == pid and r["condition"] == "ChainOff"]
        on_rows = [r for r in records if r["plan_id"] == pid and r["condition"] == "ChainOn"]
        lines.append(
            f"| {pid} | {plan['kind']} | "
            f"{'/'.join(str(r['grade']) for r in off_rows)} | "
            f"{'/'.join(str(r['grade']) for r in on_rows)} | "
            f"{sum(r['mechanism']['chain_scheduled'] for r in off_rows)} | "
            f"{sum(r['mechanism']['chain_scheduled'] for r in on_rows)}/"
            f"{sum(r['mechanism']['placeholder_filled'] for r in on_rows)}/"
            f"{sum(r['mechanism']['target_evidence_hit'] for r in on_rows)} |"
        )
    lines += [
        "",
        "## 解释边界",
        "",
        "- 本实验只回答固定 plan 下 chain 机制是否工作，不回答规划器能否稳定产出依赖。",
        "- 首轮答案由 Gold fixture 固定，排除了 coverage/实体抽取波动；不能写成真实规划准确率。",
        "- 合成分别真实调用但不使用响应缓存；3 次重复只描述答案与延迟稳定性。",
        "- 与 E3-B 使用不同事实和题目；不修改冻结 clean 数据与主索引。",
        "",
        "## 产物",
        "",
        "- `results.jsonl`、`metadata.json`、`judgments.json`、`manual_review.json`。",
    ]
    return "\n".join(lines) + "\n"


def _write_outputs(
    out_dir: Path,
    records: list[dict],
    metadata: dict,
    command: str,
) -> tuple[list[dict], dict]:
    results_path = out_dir / "results.jsonl"
    judgments_path = out_dir / "judgments.json"
    review_path = out_dir / "manual_review.json"
    write_jsonl(results_path, records)
    records = run_e3.apply_judgments(records, judgments_path, review_path)
    write_jsonl(results_path, records)
    judgments = run_e3.write_judgments(records, judgments_path)
    metadata["grading_review"] = {
        "reviewed": sum(bool(x.get("reviewed")) for x in judgments["items"]),
        "total": len(judgments["items"]),
        "status": judgments["review_status"],
    }
    metadata["analysis_generated_at"] = datetime.now().astimezone().isoformat()
    metadata["summary"] = summarize(records)
    run_e3._write_json(out_dir / "metadata.json", metadata)
    (out_dir / "report.md").write_text(
        build_report(records, metadata, metadata.get("run_command") or command),
        encoding="utf-8",
    )
    return records, judgments


def main() -> None:
    parser = argparse.ArgumentParser(description="E3-A 固定 plan 机制实验")
    parser.add_argument("--plans", default=PLANS_PATH)
    parser.add_argument("--out-dir", default=OUT_DIR)
    parser.add_argument("--pace-seconds", type=float, default=0.8)
    parser.add_argument("--max-retries", type=int, default=6)
    parser.add_argument("--retry-backoff-seconds", type=float, default=10.0)
    parser.add_argument("--reuse-results", action="store_true")
    args = parser.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e3a.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    payload = load_json(args.plans)
    plans = payload["plans"]
    if len(plans) != 12 or Counter(p["kind"] for p in plans) != {
        "sequential_dependency": 8,
        "multi_fact_parallel": 4,
    }:
        raise RuntimeError("E3-A 固定计划必须为 8 依赖 + 4 并行")
    if args.reuse_results:
        records = load_jsonl(out_dir / "results.jsonl")
        metadata = load_json(out_dir / "metadata.json")
        records, _ = _write_outputs(out_dir, records, metadata, command)
        print(json.dumps({"rows": len(records), "summary": summarize(records)}, ensure_ascii=False, indent=2))
        return

    provider = llm.get_active_provider()
    if not provider.configured or not provider.agent_capable:
        raise RuntimeError("当前模型未配置或不是 agent_capable")
    metadata = collect_metadata()
    metadata.update(
        {
            "experiment": "E3-A",
            "title": "固定 plan 的链式池机制实验",
            "llm_called": True,
            "model_id": provider.id,
            "model": provider.model,
            "temperature": run_e3.EXPERIMENT_TEMPERATURE,
            "plans_path": args.plans,
            "plans_sha256": file_sha256(args.plans),
            "plans_version": payload["version"],
            "plans": plans,
            "repeats": REPEATS,
            "conditions": [
                {"name": name, **CONDITIONS[name]} for name in CONDITION_ORDER
            ],
            "protocol": (
                "固定首轮 fixture；无规划/首轮 LLM；无 gap、算术修复、响应缓存；"
                "第二跳子答案和合成真实调用，每 plan 每条件重复3次。"
            ),
            "run_command": command,
            "generated_at": datetime.now().astimezone().isoformat(),
        }
    )
    previous_temperature = Config.LLM_TEMPERATURE
    Config.LLM_TEMPERATURE = run_e3.EXPERIMENT_TEMPERATURE
    records: list[dict] = []
    try:
        with run_e3.RetrievalController(
            pace_seconds=args.pace_seconds,
            max_retries=args.max_retries,
            retry_backoff_seconds=args.retry_backoff_seconds,
        ) as retrieval:
            for plan in plans:
                fixtures = _fixture_results(plan)
                for repeat in range(1, REPEATS + 1):
                    order = (
                        CONDITION_ORDER
                        if repeat % 2
                        else tuple(reversed(CONDITION_ORDER))
                    )
                    for condition in order:
                        record = run_case(
                            plan,
                            condition,
                            repeat,
                            fixtures=fixtures,
                            metadata=metadata,
                            retrieval=retrieval,
                        )
                        records.append(record)
                        print(
                            f"[E3-A] {plan['id']} r{repeat} {condition}: "
                            f"chain={record['mechanism']['chain_scheduled']} "
                            f"fill={record['mechanism']['placeholder_filled']} "
                            f"evidence={record['mechanism']['target_evidence_hit']} "
                            f"grade={record['grade']} calls={record['llm_calls']} "
                            f"tokens={record['usage']['total_tokens']} "
                            f"error={record.get('error') or '-'}",
                            flush=True,
                        )
            metadata["retrieval_cache"] = retrieval.stats()
    finally:
        Config.LLM_TEMPERATURE = previous_temperature
    records.sort(
        key=lambda r: (
            [p["id"] for p in plans].index(r["plan_id"]),
            r["repeat"],
            CONDITION_ORDER.index(r["condition"]),
        )
    )
    records, _ = _write_outputs(out_dir, records, metadata, command)
    print(json.dumps({"rows": len(records), "summary": summarize(records)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
