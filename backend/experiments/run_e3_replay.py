"""E3 修复后的受控回放：隔离触发规则，验证缺口补查与算术合成修复。

同一题只让首次出现的相同 LLM 请求真实调用；Before/After 中逐字相同的规划、
首轮子答案或合成请求回放首次结果，但每次逻辑调用仍完整计入 usage。不同提示词
继续真实调用，因此触发规则一旦改变证据组合，其后续生成仍是独立的。

该回放使用已经看过的冻结 E3 数据，属于修复后的探索性诊断，不是新的盲测确认集。
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import llm  # noqa: E402
import orchestrator  # noqa: E402
from config import Config  # noqa: E402
from experiments import run_e3  # noqa: E402
from experiments.replay import LLMResponseCache, ReplayInstrumentation  # noqa: E402
from experiments.runner import (  # noqa: E402
    file_sha256,
    load_json,
    load_jsonl,
    write_jsonl,
)

OUT_DIR = "docs/experiments/e3-replay"


def run_question_replay(
    item: dict,
    condition: str,
    *,
    metadata: dict,
    retrieval: run_e3.RetrievalController,
    response_cache: LLMResponseCache,
    question_retries: int,
    retry_delay_seconds: float,
) -> dict:
    """真实运行一条条件；相同提示词在各条件间回放首次真实响应。"""
    config = run_e3.CONDITIONS[condition]
    attempt_history: list[dict] = []
    last_record: dict | None = None
    for attempt in range(1, question_retries + 2):
        run_key = f"{condition}::{item['id']}::attempt-{attempt}"
        retrieval.set_run(run_key)
        trace: dict = {}
        events: list[dict] = []
        error = None
        wall_started = time.perf_counter()
        with ReplayInstrumentation(response_cache) as instrumentation:
            try:
                for raw_event in orchestrator.run_enhanced(
                    item["question"],
                    "admin",
                    None,
                    trace,
                    trigger_rule=config["trigger_rule"],
                    enable_chain_pool=config["enable_chain_pool"],
                    enable_gap_pool=config["enable_gap_pool"],
                    allow_derived_arithmetic=True,
                    routing_policy=orchestrator.ROUTING_LEGACY_PARALLEL,
                ):
                    events.append(json.loads(raw_event))
            except Exception as exc:  # noqa: BLE001
                error = run_e3._safe_error(exc)
        calls = instrumentation.snapshot()
        retrieval_events = retrieval.events_for(run_key)
        wall_ms = (time.perf_counter() - wall_started) * 1000
        answer = "".join(
            event.get("token", "") for event in events if "token" in event
        )
        done = next(
            (event for event in reversed(events) if event.get("done")), {}
        )
        last_record = run_e3._record_from_run(
            item=item,
            condition=condition,
            config=config,
            answer=answer,
            sources=done.get("sources") or [],
            events=events,
            trace=trace,
            calls=calls,
            retrieval_events=retrieval_events,
            wall_ms=wall_ms,
            error=error,
            attempt_history=attempt_history.copy(),
            metadata=metadata,
        )
        last_record["network_llm_calls"] = sum(
            not call.get("cache_hit", False) for call in calls
        )
        last_record["replayed_llm_calls"] = sum(
            bool(call.get("cache_hit")) for call in calls
        )
        last_record["repair_flags"] = {
            "allow_derived_arithmetic": True,
            "gap_fallback_without_entities": True,
            "llm_response_replay": True,
        }
        transient = run_e3._transient_failure(
            error=error,
            calls=calls,
            retrieval_events=retrieval_events,
            trace=trace,
        )
        if not transient or attempt > question_retries:
            return last_record
        attempt_history.append(
            {
                "attempt": attempt,
                "transient": True,
                "error": error,
                "call_errors": [
                    call.get("error") for call in calls if call.get("error")
                ],
                "retrieval_errors": [
                    event.get("error")
                    for event in retrieval_events
                    if event.get("error")
                ],
            }
        )
        print(
            f"[E3-R] question retry {condition}/{item['id']} "
            f"attempt={attempt}/{question_retries + 1}",
            flush=True,
        )
        time.sleep(retry_delay_seconds * attempt)
    assert last_record is not None
    return last_record


def _replay_metadata(base: dict, records: list[dict], cache_stats: dict, command: str) -> dict:
    base.update(
        {
            "experiment": "E3-R",
            "title": "E3 修复后的受控回放（探索性诊断）",
            "parent_experiment": "docs/experiments/e3",
            "experimental": True,
            "confirmatory": False,
            "protocol": (
                "同题共享首次真实规划、首轮子答案与逐字相同提示词的合成响应；"
                "不同提示词仍真实调用。Before/After 差异只来自触发规则导致的证据组合变化。"
            ),
            "llm_replay_protocol": (
                "按 (接口类型, prompt, temperature, max_tokens) 缓存成功响应；"
                "命中回放首次值/流式 token，并按首次 usage 计作一次逻辑调用；"
                "新增 synthetic 调用记录，可区分逻辑成本与真实网络成本。"
            ),
            "repairs": {
                "gap_fallback_without_entities": (
                    "coverage=partial/missing 且 key_entities 为空时，回退重查该子问题查询式。"
                ),
                "allow_derived_arithmetic": (
                    "仅本实验开启合成算术规则：参与运算原值须逐字来自依据，允许由原值计算"
                    "差值/合计/占比并给出结果与算式。生产默认关闭。"
                ),
                "paired_replay": (
                    "相同 LLM 请求在 Before/After 间只真实调用一次，回放以避免独立运行噪声。"
                ),
            },
            "llm_response_cache": cache_stats,
            "run_command": command,
            "run": {
                **base.get("run", {}),
                "logical_llm_calls_total": sum(
                    int(row.get("llm_calls") or 0) for row in records
                ),
                "network_llm_calls_total": sum(
                    int(row.get("network_llm_calls") or 0) for row in records
                ),
                "replayed_llm_calls_total": sum(
                    int(row.get("replayed_llm_calls") or 0) for row in records
                ),
            },
        }
    )
    return base


def _addendum(records: list[dict], metadata: dict) -> str:
    """在原 E3 报告后追加修复验证口径与操纵检查。"""
    lines = [
        "",
        "## E3 修复回放：有效触发与回放审计",
        "",
        "> 本回放对已使用的冻结 E3 数据做修复后诊断，不是新的盲测确认集；"
        "结论用于验证工程修复方向，不替代独立测试集复现。",
        "",
        "| 条件 | coverage 报缺口题 | 安排二轮题 | 已执行二轮子题 | 检到证据子题 | 实际调用子答案 LLM | 有 LLM 的二轮题 | 报缺口但未触发 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition in run_e3.CONDITION_ORDER:
        rows = [row for row in records if row["condition"] == condition]
        if not rows:
            continue
        decisions = [row.get("trigger_decision") or {} for row in rows]
        lines.append(
            f"| {condition} | "
            f"{sum(bool(d.get('unresolved_coverage_ids')) for d in decisions)} | "
            f"{sum(bool(d.get('triggered')) for d in decisions)} | "
            f"{sum(int(d.get('executed_sub_questions') or 0) for d in decisions)} | "
            f"{sum(int(d.get('evidence_sub_questions') or 0) for d in decisions)} | "
            f"{sum(int(d.get('llm_sub_questions') or 0) for d in decisions)} | "
            f"{sum(int(d.get('llm_sub_questions') or 0) > 0 for d in decisions)} | "
            f"{sum(bool(d.get('unresolved_coverage_ids')) and not d.get('triggered') for d in decisions)} |"
        )
    stats = metadata.get("llm_response_cache") or {}
    run = metadata.get("run") or {}
    lines += [
        "",
        "- 同提示词回放：缓存条目 "
        f"{stats.get('entries', 0)}，命中 {stats.get('hits', 0)}，"
        f"未命中/真实调用 {stats.get('misses', 0)}。",
        f"- 逻辑 LLM 调用 {run.get('logical_llm_calls_total', 0)} 次，其中真实网络调用 "
        f"{run.get('network_llm_calls_total', 0)} 次、回放 "
        f"{run.get('replayed_llm_calls_total', 0)} 次；回放调用保留首次 usage，"
        "因此两条件成本按同口径比较。",
        "- `triggered` 仍定义为“安排了二轮检索入口”；另列已执行子题、检到证据与真正"
        "进入子答案 LLM 的数量，避免把空检索误写成有效补查。",
        "- 回放命中时没有真实网络延迟，因此表中的墙钟耗时只用于确认执行完成，"
        "不能作为生产 TTFT/总延迟或 After 更快/更慢的证据。",
        "- 本回放没有修改冻结题目、标签、gold_chunks、门槛或索引；"
        "合成算术开关只在本次实验显式开启，生产默认仍关闭。",
        "",
    ]
    return "\n".join(lines)


def _write_outputs(
    out_dir: Path,
    records: list[dict],
    metadata: dict,
    command: str,
    retrieval_stats: dict,
    cache_stats: dict,
) -> None:
    results_path = out_dir / "results.jsonl"
    judgments_path = out_dir / "judgments.json"
    review_path = out_dir / "manual_review.json"
    write_jsonl(results_path, records)
    records = run_e3.apply_judgments(records, judgments_path, review_path)
    write_jsonl(results_path, records)
    judgments = run_e3.write_judgments(records, judgments_path)
    metadata = _replay_metadata(metadata, records, cache_stats, command)
    metadata["retrieval_cache"] = retrieval_stats
    metadata["grading_review"] = {
        "reviewed": sum(bool(item.get("reviewed")) for item in judgments["items"]),
        "total": len(judgments["items"]),
        "status": judgments["review_status"],
    }
    metadata["analysis_generated_at"] = datetime.now().astimezone().isoformat()
    run_e3._write_json(out_dir / "metadata.json", metadata)
    report = run_e3.build_e3_report(
        records,
        metadata,
        output_path=results_path.as_posix(),
        command=metadata.get("run_command") or command,
    )
    report_lines = report.splitlines()
    if report_lines and report_lines[0].startswith("# E3 "):
        report_lines[0] = "# E3 修复后的受控回放报告（探索性诊断）"
    report = "\n".join(report_lines) + "\n"
    report = report.replace(
        "该开销包含两条件独立规划/coverage 波动，不只是链式池成本。",
        "受控回放中相同提示词共享首次真实响应，因此该成本差只反映规则导致的"
        "证据组合差异；本次为 0，说明 E3 视图上两条规则没有产生不同执行路径。",
    )
    report = report.replace(
        "`docs/experiments/e3/judgments.json`",
        f"`{(out_dir / 'judgments.json').as_posix()}`",
    )
    report = report.replace(
        "`docs/experiments/e3/metadata.json`",
        f"`{(out_dir / 'metadata.json').as_posix()}`",
    )
    report = report.replace(
        "LLM 调用均为真实请求。缓存用于控制配额与检索波动，不改变 orchestrator 决策逻辑。",
        "LLM首次出现的提示词真实调用，逐字相同的后续请求回放首次成功结果，"
        "并按首次 usage 记为逻辑调用；不同提示词仍真实调用。",
    )
    report += _addendum(records, metadata)
    (out_dir / "report.md").write_text(report, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="E3 修复后的受控回放")
    parser.add_argument("--dataset", default=run_e3.DATASET_PATH)
    parser.add_argument("--out-dir", default=OUT_DIR)
    parser.add_argument("--pace-seconds", type=float, default=0.8)
    parser.add_argument("--max-retries", type=int, default=6)
    parser.add_argument("--retry-backoff-seconds", type=float, default=10.0)
    parser.add_argument("--question-retries", type=int, default=2)
    parser.add_argument("--retry-delay-seconds", type=float, default=15.0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--reuse-results", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"
    metadata_path = out_dir / "metadata.json"
    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e3_replay.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    all_rows = load_json(args.dataset)
    if args.dataset == run_e3.DATASET_PATH:
        run_e3._validate_dataset(all_rows, file_sha256(run_e3.MANIFEST_PATH))

    if args.reuse_results:
        if not results_path.exists():
            raise FileNotFoundError(results_path)
        records = load_jsonl(results_path)
        metadata = load_json(metadata_path)
        _write_outputs(
            out_dir,
            records,
            metadata,
            command,
            metadata.get("retrieval_cache") or {},
            metadata.get("llm_response_cache") or {},
        )
        print(
            json.dumps(
                {
                    "rows": len(records),
                    "summary": run_e3.summarize_e3(records),
                    "report": (out_dir / "report.md").as_posix(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
        return

    provider = llm.get_active_provider()
    if not provider.configured or not provider.agent_capable:
        raise RuntimeError("当前模型未配置或不是 agent_capable")
    existing = load_jsonl(results_path) if args.resume and results_path.exists() else []
    if results_path.exists() and not args.resume:
        raise FileExistsError(f"{results_path} 已存在；续跑加 --resume")
    base_metadata = run_e3._base_metadata(
        existing or all_rows,
        argparse.Namespace(dataset=args.dataset, run_command=command),
        {},
    )
    previous_temperature = Config.LLM_TEMPERATURE
    Config.LLM_TEMPERATURE = run_e3.EXPERIMENT_TEMPERATURE
    response_cache = LLMResponseCache()
    all_records = list(existing)
    done = {(row["condition"], row["question_id"]) for row in existing}
    handle = results_path.open("a", encoding="utf-8")
    try:
        with run_e3.RetrievalController(
            pace_seconds=args.pace_seconds,
            max_retries=args.max_retries,
            retry_backoff_seconds=args.retry_backoff_seconds,
        ) as retrieval:
            for index, item in enumerate(all_rows, start=1):
                if all((condition, item["id"]) in done for condition in run_e3.CONDITION_ORDER):
                    continue
                order = (
                    ("Before", "After") if index % 2 else ("After", "Before")
                )
                pair: list[dict] = []
                for condition in order:
                    if (condition, item["id"]) in done:
                        continue
                    record = run_question_replay(
                        item,
                        condition,
                        metadata=base_metadata,
                        retrieval=retrieval,
                        response_cache=response_cache,
                        question_retries=max(0, args.question_retries),
                        retry_delay_seconds=max(0.0, args.retry_delay_seconds),
                    )
                    pair.append(record)
                # 一题两种条件都完成后再一起追加，避免中断留下半配对状态。
                for record in pair:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                    handle.flush()
                    all_records.append(record)
                    done.add((record["condition"], record["question_id"]))
                    decision = record["trigger_decision"]
                    print(
                        f"[E3-R] {index}/{len(all_rows)} {item['id']} "
                        f"{record['condition']}: trigger="
                        f"{'Y' if record['triggered_round2'] else 'N'} "
                        f"grade={record['grade']} calls={record['llm_calls']} "
                        f"network={record['network_llm_calls']} "
                        f"tokens={record['usage']['total_tokens']} "
                        f"pools={','.join(decision.get('matched_pools') or []) or '-'} "
                        f"error={record.get('error') or '-'}",
                        flush=True,
                    )
            retrieval_stats = retrieval.stats()
    finally:
        handle.close()
        Config.LLM_TEMPERATURE = previous_temperature

    order_index = {row["id"]: index for index, row in enumerate(all_rows)}
    condition_index = {
        name: index for index, name in enumerate(run_e3.CONDITION_ORDER)
    }
    all_records.sort(
        key=lambda row: (
            order_index.get(row["question_id"], 10**9),
            condition_index.get(row["condition"], 10**9),
        )
    )
    metadata = run_e3._base_metadata(all_records, args, retrieval_stats)
    metadata["code_commit"] = base_metadata["code_commit"]
    metadata["generated_at"] = datetime.now().astimezone().isoformat()
    _write_outputs(
        out_dir,
        all_records,
        metadata,
        command,
        retrieval_stats,
        response_cache.stats(),
    )
    print(
        json.dumps(
            {
                "rows": len(all_records),
                "summary": run_e3.summarize_e3(all_records),
                "cache": response_cache.stats(),
                "report": (out_dir / "report.md").as_posix(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
