"""检索实验指标：Hit@k、MRR@k、Recall@k、分领域汇总与配对胜负。"""

from __future__ import annotations

import math
import statistics


def contains_any(text: str, needles: list[str]) -> bool:
    """与现有 eval.py 一致：任一金标准关键词出现即视为相关。"""
    return any(needle in (text or "") for needle in needles)


def first_relevant_rank(
    items: list[dict],
    needles: list[str],
    *,
    prefer_matched_text: bool = False,
) -> int | None:
    """返回第一个相关条目的 1-based 排名；没有命中返回 None。"""
    for rank, item in enumerate(items, start=1):
        if prefer_matched_text:
            text = item.get("matched_text") or item.get("text") or ""
        else:
            text = item.get("text") or item.get("matched_text") or ""
        if contains_any(str(text), needles):
            return rank
    return None


def percentile(values: list[float], ratio: float) -> float | None:
    """线性插值分位数；空列表返回 None。"""
    if not values:
        return None
    if len(values) == 1:
        return float(values[0])
    ordered = sorted(float(value) for value in values)
    position = (len(ordered) - 1) * ratio
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def summarize_records(
    records: list[dict], group_field: str = "condition"
) -> dict[str, dict]:
    """按条件分组汇总指标、分领域指标、候选数分布与耗时分位数。

    兼容旧版 E0/E1 记录（hit/reciprocal_rank/recall_at_30），同时为复核后的
    记录输出 gold_file、answer_text、answer_matched 三套显式口径。
    """
    by_condition: dict[str, list[dict]] = {}
    for record in records:
        by_condition.setdefault(record[group_field], []).append(record)

    summaries: dict[str, dict] = {}
    for condition, rows in by_condition.items():
        valid = [row for row in rows if not row.get("error")]
        errors = len(rows) - len(valid)
        latencies = [
            float(row.get("timings", {}).get("retrieval_ms") or 0.0)
            for row in valid
        ]
        per_domain: dict[str, list[dict]] = {}
        for row in valid:
            per_domain.setdefault(row.get("domain", "unknown"), []).append(row)

        candidate_counts = [
            int(row.get("fused_candidate_count") or 0) for row in valid
        ]
        summary = {
            "total": len(rows),
            "valid": len(valid),
            "errors": errors,
            "hit_rate": _rate(valid, "answer_text_hit", legacy="hit"),
            "mrr": _rr_mean(
                valid, "answer_text_rr", legacy="reciprocal_rank"
            ),
            "recall_at_30": _rate(
                valid,
                "answer_in_fused_candidates",
                legacy="recall_at_30",
            ),
            "gold_file_hit_rate": _rate(
                valid, "gold_file_hit", legacy="hit"
            ),
            "gold_file_mrr": _rr_mean(
                valid, "gold_file_rr", legacy="reciprocal_rank"
            ),
            "gold_chunk_hit_rate": _rate_optional(valid, "gold_chunk_hit"),
            "gold_chunk_mrr": _rr_mean_optional(valid, "gold_chunk_rr"),
            "gold_chunk_fused_candidate_rate": _rate_optional(
                valid, "gold_chunk_in_fused_candidates"
            ),
            "gold_chunk_raw_top30_rate": _rate_optional(
                valid, "gold_chunk_raw_top30_hit"
            ),
            "gold_chunk_raw_any_rate": _rate_optional(
                valid, "gold_chunk_raw_any_hit"
            ),
            "gold_chunk_context_rate": _rate_optional(
                valid, "gold_chunk_in_context"
            ),
            "injected_chars_avg": _mean_optional(valid, "injected_chars"),
            "extra_context_chars_avg": _mean_optional(
                valid, "extra_context_chars"
            ),
            "context_count_avg": _mean_optional(valid, "context_count"),
            "answer_text_hit_rate": _rate(
                valid, "answer_text_hit", legacy="hit"
            ),
            "answer_text_mrr": _rr_mean(
                valid, "answer_text_rr", legacy="reciprocal_rank"
            ),
            "answer_matched_hit_rate": _rate(
                valid, "answer_matched_hit", legacy="hit"
            ),
            "answer_matched_mrr": _rr_mean(
                valid, "answer_matched_rr", legacy="reciprocal_rank"
            ),
            "candidate_answer_rate": _rate(
                valid,
                "answer_in_fused_candidates",
                legacy="recall_at_30",
            ),
            "candidate_count_min": min(candidate_counts) if candidate_counts else None,
            "candidate_count_max": max(candidate_counts) if candidate_counts else None,
            "candidate_count_p50": percentile(
                [float(value) for value in candidate_counts], 0.50
            ),
            "candidate_count_lt_30": sum(
                1 for value in candidate_counts if value < 30
            ),
            "only_expand_count": sum(
                1 for row in valid if row.get("only_expand")
            ),
            "only_expand_rate": _rate(valid, "only_expand"),
            "returned_lt_5_count": sum(
                1 for row in valid if int(row.get("returned_count") or 0) < 5
            ),
            "seat_present_count": sum(
                1 for row in valid if row.get("seat_present")
            ),
            "retrieval_p50_ms": percentile(latencies, 0.50),
            "retrieval_p95_ms": percentile(latencies, 0.95),
            "per_domain": {
                domain: {
                    "total": len(domain_rows),
                    "hit_rate": _rate(
                        domain_rows, "answer_text_hit", legacy="hit"
                    ),
                    "mrr": _rr_mean(
                        domain_rows,
                        "answer_text_rr",
                        legacy="reciprocal_rank",
                    ),
                    "gold_file_hit_rate": _rate(
                        domain_rows, "gold_file_hit", legacy="hit"
                    ),
                    "gold_file_mrr": _rr_mean(
                        domain_rows,
                        "gold_file_rr",
                        legacy="reciprocal_rank",
                    ),
                    "gold_chunk_hit_rate": _rate_optional(
                        domain_rows, "gold_chunk_hit"
                    ),
                    "gold_chunk_mrr": _rr_mean_optional(
                        domain_rows, "gold_chunk_rr"
                    ),
                    "answer_text_hit_rate": _rate(
                        domain_rows, "answer_text_hit", legacy="hit"
                    ),
                    "answer_text_mrr": _rr_mean(
                        domain_rows,
                        "answer_text_rr",
                        legacy="reciprocal_rank",
                    ),
                    "answer_matched_hit_rate": _rate(
                        domain_rows, "answer_matched_hit", legacy="hit"
                    ),
                    "answer_matched_mrr": _rr_mean(
                        domain_rows,
                        "answer_matched_rr",
                        legacy="reciprocal_rank",
                    ),
                    "candidate_answer_rate": _rate(
                        domain_rows,
                        "answer_in_fused_candidates",
                        legacy="recall_at_30",
                    ),
                    "recall_at_30": _rate(
                        domain_rows,
                        "answer_in_fused_candidates",
                        legacy="recall_at_30",
                    ),
                }
                for domain, domain_rows in sorted(per_domain.items())
            },
        }
        summaries[condition] = summary
    return summaries


def paired_outcomes(records_a: list[dict], records_b: list[dict]) -> dict:
    """按 question_id 配对比较 reciprocal rank：A 更好/更差/相同。"""
    map_a = {row["question_id"]: row for row in records_a if not row.get("error")}
    map_b = {row["question_id"]: row for row in records_b if not row.get("error")}
    common_ids = sorted(set(map_a) & set(map_b))
    wins = losses = ties = 0
    hit_pairs: list[tuple[bool, bool]] = []
    rr_diff: list[float] = []
    for qid in common_ids:
        rr_a = float(map_a[qid].get("reciprocal_rank") or 0.0)
        rr_b = float(map_b[qid].get("reciprocal_rank") or 0.0)
        hit_pairs.append((bool(map_a[qid].get("hit")), bool(map_b[qid].get("hit"))))
        rr_diff.append(rr_a - rr_b)
        if math.isclose(rr_a, rr_b, abs_tol=1e-12):
            ties += 1
        elif rr_a > rr_b:
            wins += 1
        else:
            losses += 1
    return {
        "paired": len(common_ids),
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "hit_pairs": hit_pairs,
        "rr_diff": rr_diff,
    }


def paired_binary_outcomes(
    records_a: list[dict],
    records_b: list[dict],
    *,
    hit_key: str = "answer_matched_hit",
    rr_key: str = "answer_matched_rr",
) -> dict:
    """按 question_id 配对比较二值 Hit，并用显式 MRR 字段计算差值。"""
    map_a = {row["question_id"]: row for row in records_a if not row.get("error")}
    map_b = {row["question_id"]: row for row in records_b if not row.get("error")}
    common_ids = sorted(set(map_a) & set(map_b))
    wins = losses = ties = 0
    hit_pairs: list[tuple[bool, bool]] = []
    rr_diff: list[float] = []
    for qid in common_ids:
        hit_a = bool(map_a[qid].get(hit_key, map_a[qid].get("hit")))
        hit_b = bool(map_b[qid].get(hit_key, map_b[qid].get("hit")))
        hit_pairs.append((hit_a, hit_b))
        rr_a = float(map_a[qid].get(rr_key, map_a[qid].get("reciprocal_rank")) or 0.0)
        rr_b = float(map_b[qid].get(rr_key, map_b[qid].get("reciprocal_rank")) or 0.0)
        rr_diff.append(rr_a - rr_b)
        if hit_a == hit_b:
            ties += 1
        elif hit_a:
            wins += 1
        else:
            losses += 1
    return {
        "paired": len(common_ids),
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "hit_pairs": hit_pairs,
        "rr_diff": rr_diff,
    }


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _rate(
    rows: list[dict],
    key: str,
    *,
    legacy: str | None = None,
) -> float | None:
    values = []
    for row in rows:
        value = row.get(key) if key in row else row.get(legacy)
        values.append(1.0 if value else 0.0)
    return _mean(values)


def _rr_mean(
    rows: list[dict],
    key: str,
    *,
    legacy: str | None = None,
) -> float | None:
    values = []
    for row in rows:
        value = row.get(key) if key in row else row.get(legacy)
        values.append(float(value or 0.0))
    return _mean(values)


def _rate_optional(rows: list[dict], key: str) -> float | None:
    if not rows or not any(key in row for row in rows):
        return None
    return _rate(rows, key)


def _rr_mean_optional(rows: list[dict], key: str) -> float | None:
    if not rows or not any(key in row for row in rows):
        return None
    return _rr_mean(rows, key)


def _mean_optional(rows: list[dict], key: str) -> float | None:
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return _mean(values)
