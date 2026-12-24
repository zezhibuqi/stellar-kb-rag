"""E1-S：一次重排捕获，离线回放 S0~S5 关键词席位策略。"""

from __future__ import annotations

import argparse
import json
import math
import shlex
import sys
import time
from collections import Counter
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402
import keyword_index  # noqa: E402
import rag  # noqa: E402
import seat_policy  # noqa: E402
from config import Config  # noqa: E402
from embeddings import EMBEDDING_MODEL  # noqa: E402
from experiments.metrics import (  # noqa: E402
    first_relevant_rank,
    summarize_records,
)
from experiments.report import build_e1_seat_report, write_report  # noqa: E402
from experiments.runner import (  # noqa: E402
    _rank_by_gold_chunk,
    _rank_by_source_file,
    _reciprocal,
    _serialize_item,
    collect_metadata,
    load_json,
    load_jsonl,
    write_jsonl,
)
from models import get_allowed_domains  # noqa: E402
from reranker import RERANKER_MODEL  # noqa: E402

TEST_DATASET = "docs/experiments/datasets/qa_v2_clean_e1.json"
DEV_DATASET = "docs/golden_set.json"
OUT_DIR = "docs/experiments/e1-seat"
REPORT_FILENAME = "实验报告.md"

STRATEGIES = (
    ("S0", "off", "关闭", "—"),
    ("S1", "legacy_early", "第 2、4 位", "无门槛"),
    ("S2", "gated_early", "第 2、4 位", "有门槛"),
    ("S3", "ungated_last", "第 5 位", "无门槛"),
    ("S4", "gated_last", "第 5 位", "有门槛"),
    ("S5", "extra_context", "第 6 条额外上下文", "有门槛"),
)
CONDITIONS = (("C4", "hybrid"), ("C3", "keyword"))


def calibrate_gate_on_dev() -> dict:
    """只在旧 75 题 dev 上记录门槛冻结依据，不读取 clean test。"""
    dev = load_json(DEV_DATASET)
    domains = get_allowed_domains("admin")
    all_terms = set()
    eligible_terms = set()
    reasons = Counter()
    for item in dev:
        query = item["question"]
        rows = keyword_index.search(query, domains=domains, limit=80)["rows"]
        terms = sorted(
            {row.get("matched_term", "") for row in rows if row.get("matched_term")}
        )
        stats = keyword_index.term_statistics(terms, domains)
        tokens = seat_policy.extract_protected_tokens(query)
        for term in terms:
            all_terms.add(term)
            ok, reason = seat_policy.term_eligibility(
                term, tokens, stats["document_frequency"].get(term)
            )
            reasons[reason] += 1
            if ok:
                eligible_terms.add(term)
    return {
        "dataset": DEV_DATASET,
        "questions": len(dev),
        "gate_version": seat_policy.SEAT_GATE_VERSION,
        "idf_df_max": seat_policy.MAX_IDF_TERM_DF,
        "broad_terms": sorted(seat_policy.BROAD_TERMS),
        "unique_keyword_terms": len(all_terms),
        "eligible_unique_terms": len(eligible_terms),
        "eligible_examples": sorted(eligible_terms)[:20],
        "reason_counts": dict(sorted(reasons.items())),
    }


def expand_row(row: dict) -> dict:
    text = chroma_store.expand_evidence_unit(
        row.get("doc_id"),
        row.get("parent_start_line"),
        row.get("parent_end_line"),
        row.get("start_line"),
        matched_text=row.get("matched_text"),
    )
    return {
        **row,
        "text": text or row.get("text", ""),
        "matched_text": row.get("matched_text") or row.get("text", ""),
    }


def capture_once(
    question: str,
    condition: str,
    *,
    pace_seconds: float,
    max_retries: int,
) -> tuple[dict, float]:
    attempt = 0
    while True:
        started = time.perf_counter()
        try:
            result = rag.hybrid_retrieve_with_permission(
                question,
                "admin",
                retrieval_mode=condition,
                rerank=True,
                seat_strategy="off",
                include_candidates=True,
                include_pre_seat=True,
            )
            return result, (time.perf_counter() - started) * 1000
        except Exception as exc:  # noqa: BLE001
            attempt += 1
            print(
                f"[E1S] capture retry {condition} attempt={attempt}: {exc}",
                flush=True,
            )
            if attempt > max_retries:
                raise
            time.sleep(min(90, 20 * attempt))
        finally:
            if pace_seconds:
                time.sleep(pace_seconds)


def score_variant(
    item: dict,
    capture: dict,
    seat_result: dict,
    *,
    sid: str,
    position: str,
    gate: str,
    condition_label: str,
    retrieval_mode: str,
    metadata: dict,
    capture_ms: float,
    replay_ms: float,
    seat_gate_version: str | None,
) -> dict:
    selected_rows = seat_result["selected_rows"]
    extra_rows = seat_result["extra_rows"]
    items = [expand_row(row) for row in selected_rows]
    extra_context = [expand_row(row) for row in extra_rows]
    context_items = items + extra_context
    needles = item["answer_must_contain"]
    source_files = set(item.get("gold_files") or [])
    if not source_files and item.get("source_file"):
        source_files = {item["source_file"]}
    gold_chunk_ids = {
        (chunk["doc_id"], chunk["chunk_id"]) for chunk in item.get("gold_chunks") or []
    }
    candidates = capture.get("candidates") or []
    raw_channels = capture.get("raw_channels") or {}
    retrieval = capture.get("retrieval") or {}

    gold_rank = _rank_by_gold_chunk(items, gold_chunk_ids)
    context_gold_rank = _rank_by_gold_chunk(context_items, gold_chunk_ids)
    extra_gold_rank = _rank_by_gold_chunk(extra_context, gold_chunk_ids)
    gold_file_rank = _rank_by_source_file(items, item.get("source_file"))
    text_rank = first_relevant_rank(items, needles, prefer_matched_text=False)
    matched_rank = first_relevant_rank(items, needles, prefer_matched_text=True)
    answer_candidate_rank = first_relevant_rank(
        candidates, needles, prefer_matched_text=True
    )
    candidate_gold_rank = _rank_by_gold_chunk(candidates, gold_chunk_ids)
    raw_gold = {}
    for name, raw_rows in raw_channels.items():
        rank = _rank_by_gold_chunk(raw_rows, gold_chunk_ids)
        raw_gold[name] = {
            "rank": rank,
            "hit_all": rank is not None,
            "hit_top30": rank is not None and rank <= 30,
        }
    injected_chars = sum(len(row.get("text", "")) for row in context_items)
    extra_chars = sum(len(row.get("text", "")) for row in extra_context)
    audit = seat_result["audit"]
    seat_info = {
        **audit,
        "requested": sid != "S0",
        "effective": sid != "S0",
        "strategy": seat_result["strategy"],
        "strategy_id": sid,
        "position_policy": position,
        "gate_policy": gate,
        "configured_reserved": Config.AGENT_KEYWORD_RESERVED,
    }
    return {
        "experiment": "E1-S",
        "strategy_id": sid,
        "strategy": seat_result["strategy"],
        "position_policy": position,
        "gate_policy": gate,
        "condition": condition_label,
        "retrieval_mode": retrieval_mode,
        "matrix_setting": f"{sid}_{seat_result['strategy']}",
        "group_key": f"{condition_label}::{sid}",
        "question_id": item["id"],
        "question": item["question"],
        "domain": item["domain"],
        "type": item.get("type", "unknown"),
        "source_file": item.get("source_file"),
        "gold_chunk_ids": [
            {"doc_id": doc_id, "chunk_id": chunk_id}
            for doc_id, chunk_id in sorted(gold_chunk_ids)
        ],
        "returned": [_serialize_item(row) for row in items],
        "returned_count": len(items),
        "extra_context": [_serialize_item(row) for row in extra_context],
        "extra_context_count": len(extra_context),
        "context_count": len(context_items),
        "gold_chunk_hit": gold_rank is not None,
        "gold_chunk_rank": gold_rank,
        "gold_chunk_rr": _reciprocal(gold_rank),
        "gold_chunk_in_context": context_gold_rank is not None,
        "gold_chunk_context_rank": context_gold_rank,
        "gold_chunk_in_extra_context": extra_gold_rank is not None,
        "gold_file_hit": gold_file_rank is not None,
        "gold_file_rank": gold_file_rank,
        "gold_file_rr": _reciprocal(gold_file_rank),
        "answer_text_hit": text_rank is not None,
        "answer_text_rank": text_rank,
        "answer_text_rr": _reciprocal(text_rank),
        "answer_matched_hit": matched_rank is not None,
        "answer_matched_rank": matched_rank,
        "answer_matched_rr": _reciprocal(matched_rank),
        "only_expand": text_rank is not None and matched_rank is None,
        "gold_chunk_in_fused_candidates": candidate_gold_rank is not None,
        "candidate_gold_chunk_rank": candidate_gold_rank,
        "gold_chunk_in_raw_channels": raw_gold,
        "gold_chunk_raw_top30_hit": any(
            value["hit_top30"] for value in raw_gold.values()
        ),
        "gold_chunk_raw_any_hit": any(
            value["hit_all"] for value in raw_gold.values()
        ),
        "answer_in_fused_candidates": answer_candidate_rank is not None,
        "fused_candidate_count": len(candidates),
        "candidate_counts": retrieval,
        "injected_chars": injected_chars,
        "extra_context_chars": extra_chars,
        "seat_info": seat_info,
        "seat_present": any(row.get("keyword_seat") for row in items),
        "seat_gate_version": seat_gate_version,
        "timings": {
            "capture_retrieval_ms": capture_ms,
            "replay_ms": replay_ms,
        },
        "llm_called": False,
        "model": None,
        "configured_llm_model": metadata.get("configured_llm_model"),
        "embedding_model": EMBEDDING_MODEL,
        "reranker_model": RERANKER_MODEL,
        "temperature": None,
        "code_commit": metadata["code_commit"],
        "data_version": metadata["data_version"],
        "error": None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="E1-S 关键词席位策略消融")
    parser.add_argument("--test-dataset", default=TEST_DATASET)
    parser.add_argument("--out-dir", default=OUT_DIR)
    parser.add_argument("--pace-seconds", type=float, default=0.6)
    parser.add_argument("--max-retries", type=int, default=5)
    parser.add_argument("--limit", type=int, default=None, help="仅用于 dev 冒烟")
    parser.add_argument(
        "--reuse-capture",
        default=None,
        help="可选：复用一个 JSONL 捕获文件，避免重复调用 Reranker",
    )
    args = parser.parse_args()

    dev_calibration = calibrate_gate_on_dev()
    all_test_rows = load_json(args.test_dataset)
    test_rows = all_test_rows[: args.limit] if args.limit else all_test_rows
    metadata = collect_metadata()
    metadata.update(
        {
            "test_dataset": args.test_dataset,
            "dev_dataset": DEV_DATASET,
            "seat_gate_version": seat_policy.SEAT_GATE_VERSION,
            "gate_calibration_dev": dev_calibration,
            "strategies": [
                {
                    "id": sid,
                    "strategy": strategy,
                    "position": position,
                    "gate": gate,
                }
                for sid, strategy, position, gate in STRATEGIES
            ],
            "conditions": [
                {"label": label, "retrieval_mode": mode}
                for label, mode in CONDITIONS
            ],
            "protocol": "每个条件×90 题只调用一次 Reranker，S0~S5 离线回放。",
        }
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"
    all_results: list[dict] = []

    if args.reuse_capture:
        captures = load_jsonl(args.reuse_capture)
    else:
        captures = []
        for condition_label, retrieval_mode in CONDITIONS:
            for index, item in enumerate(test_rows, start=1):
                question_id = item.get("id") or f"item-{index:03d}"
                result, elapsed = capture_once(
                    item["question"],
                    retrieval_mode,
                    pace_seconds=args.pace_seconds,
                    max_retries=args.max_retries,
                )
                captures.append(
                    {
                        "condition": condition_label,
                        "retrieval_mode": retrieval_mode,
                        "question_id": question_id,
                        "result": result,
                        "capture_ms": elapsed,
                    }
                )
                if index % 10 == 0 or index == len(test_rows):
                    print(
                        f"[E1S] capture {condition_label}: {index}/{len(test_rows)}",
                        flush=True,
                    )

    capture_by_id = {
        (row["condition"], row["question_id"]): row for row in captures
    }
    for condition_label, retrieval_mode in CONDITIONS:
        for index, item in enumerate(test_rows, start=1):
            question_id = item.get("id") or f"item-{index:03d}"
            item = {**item, "id": question_id}
            capture_row = capture_by_id[(condition_label, question_id)]
            capture = capture_row["result"]
            pre_seat = capture.get("pre_seat_ranked") or []
            keyword_rows = capture.get("seat_keyword_rows") or []
            term_df_map = {
                row.get("matched_term", ""): row.get("term_df")
                for row in keyword_rows
            }
            for sid, strategy, position, gate in STRATEGIES:
                replay_started = time.perf_counter()
                seat_result = seat_policy.apply_seat_strategy(
                    pre_seat,
                    keyword_rows,
                    strategy,
                    item["question"],
                    limit=Config.AGENT_SEARCH_CANDIDATES,
                    max_reserved=Config.AGENT_KEYWORD_RESERVED,
                    term_df_map=term_df_map,
                )
                replay_ms = (time.perf_counter() - replay_started) * 1000
                gate_version = (
                    seat_policy.SEAT_GATE_VERSION
                    if "gated" in strategy or strategy == "extra_context"
                    else None
                )
                all_results.append(
                    score_variant(
                        item,
                        capture,
                        seat_result,
                        sid=sid,
                        position=position,
                        gate=gate,
                        condition_label=condition_label,
                        retrieval_mode=retrieval_mode,
                        metadata=metadata,
                        capture_ms=float(capture_row["capture_ms"]),
                        replay_ms=replay_ms,
                        seat_gate_version=gate_version,
                    )
                )
        write_jsonl(results_path, all_results)
        print(
            f"[E1S] replayed {condition_label}: {len(test_rows) * len(STRATEGIES)} rows",
            flush=True,
        )

    # 记录 S0/S1 与既有 E1 clean 结果的对照。
    metadata["reproduction"] = (
        _reproduction_checks(all_results)
        if Path(args.test_dataset).as_posix() == Path(TEST_DATASET).as_posix()
        and not args.limit
        else {}
    )
    (out_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e1_seat.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    report = build_e1_seat_report(
        all_results,
        metadata,
        test_dataset=args.test_dataset,
        output_path=results_path.as_posix(),
        command=command,
    )
    report_path = out_dir / REPORT_FILENAME
    write_report(report_path, report)
    print(
        json.dumps(
            {
                "rows": len(all_results),
                "capture_calls": len(captures),
                "gate_version": seat_policy.SEAT_GATE_VERSION,
                "report": report_path.as_posix(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )


def _reproduction_checks(records: list[dict]) -> dict:
    reference_path = Path("docs/experiments/e1/results.jsonl")
    if not reference_path.exists():
        return {}
    reference = load_jsonl(reference_path)
    checks = {}
    for condition_label, mode in CONDITIONS:
        for sid, setting in (("S0", "seat_off_rerank_on"), ("S1", "seat_on_rerank_on")):
            current = [
                row
                for row in records
                if row["condition"] == condition_label and row["strategy_id"] == sid
            ]
            baseline = [
                row
                for row in reference
                if row["condition"] == mode and row["matrix_setting"] == setting
            ]
            if not current or not baseline:
                continue
            current_summary = summarize_records(
                [{**row, "group_key": "x"} for row in current],
                group_field="group_key",
            )["x"]
            baseline_summary = summarize_records(
                [{**row, "group_key": "x"} for row in baseline],
                group_field="group_key",
            )["x"]
            checks[f"{condition_label}_{sid}"] = {
                "current_hit": current_summary["gold_chunk_hit_rate"],
                "current_mrr": current_summary["gold_chunk_mrr"],
                "reference_hit": baseline_summary["gold_chunk_hit_rate"],
                "reference_mrr": baseline_summary["gold_chunk_mrr"],
            }
    return checks


if __name__ == "__main__":
    main()
