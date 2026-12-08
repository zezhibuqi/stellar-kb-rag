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


def summarize_records(records: list[dict]) -> dict[str, dict]:
    """按 condition 汇总总体指标、分领域指标与耗时分位数。"""
    by_condition: dict[str, list[dict]] = {}
    for record in records:
        by_condition.setdefault(record["condition"], []).append(record)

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

        summaries[condition] = {
            "total": len(rows),
            "valid": len(valid),
            "errors": errors,
            "hit_rate": _mean([1.0 if row.get("hit") else 0.0 for row in valid]),
            "mrr": _mean(
                [float(row.get("reciprocal_rank") or 0.0) for row in valid]
            ),
            "recall_at_30": _mean(
                [1.0 if row.get("recall_at_30") else 0.0 for row in valid]
            ),
            "retrieval_p50_ms": percentile(latencies, 0.50),
            "retrieval_p95_ms": percentile(latencies, 0.95),
            "per_domain": {
                domain: {
                    "total": len(domain_rows),
                    "hit_rate": _mean(
                        [1.0 if row.get("hit") else 0.0 for row in domain_rows]
                    ),
                    "mrr": _mean(
                        [
                            float(row.get("reciprocal_rank") or 0.0)
                            for row in domain_rows
                        ]
                    ),
                    "recall_at_30": _mean(
                        [
                            1.0 if row.get("recall_at_30") else 0.0
                            for row in domain_rows
                        ]
                    ),
                }
                for domain, domain_rows in sorted(per_domain.items())
            },
        }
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


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None
