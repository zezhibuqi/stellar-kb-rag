"""关键词席位策略：纯函数回放，不调用外部 API。"""

from __future__ import annotations

import re

import chroma_store
import keyword_index

SEAT_STRATEGIES = (
    "off",
    "legacy_early",
    "gated_early",
    "ungated_last",
    "gated_last",
    "extra_context",
)
DEFAULT_SEAT_STRATEGY = "off"
SEAT_GATE_VERSION = "seat-gate-v1"

# 在旧 75 题 dev 上校准：df<=8 保留 ESG/SC 系列等稀有标识，
# 同时排除 标称(df=10)、一体(df=9)、循环寿命(df=14) 等泛词。
MAX_IDF_TERM_DF = 8
BROAD_TERMS = {
    "2025",
    "2026",
    "电池",
    "标称",
    "一体",
    "公司",
    "产品",
    "年度",
    "多少",
}

_MODEL_RE = re.compile(r"SC-\d+", re.IGNORECASE)
_NUM_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*"
    r"(Wh/kg|Wh/L|GWh|MWh|kWh|kW|Ah|mm|kg|dB|ms|"
    r"个工作日|次|年|天|小时|分钟|%|℃|V)",
    re.IGNORECASE,
)
_QUOTE_RES = (
    re.compile(r'"([^"]+)"'),
    re.compile(r"“([^”]+)”"),
    re.compile(r"「([^」]+)」"),
    re.compile(r"『([^』]+)』"),
)


def resolve_strategy(
    seat_strategy: str | None, keyword_seat: bool = False
) -> str:
    """解析策略；保留 keyword_seat 兼容：True 等价于 legacy_early。"""
    if seat_strategy is None:
        return "legacy_early" if keyword_seat else DEFAULT_SEAT_STRATEGY
    if seat_strategy not in SEAT_STRATEGIES:
        raise ValueError(f"未知席位策略：{seat_strategy}")
    return seat_strategy


def evidence_key(row: dict) -> tuple:
    """与证据展开阶段一致的证据单元去重键。"""
    return chroma_store.evidence_unit_key(
        row.get("doc_id"),
        row.get("parent_start_line"),
        row.get("parent_end_line"),
        row.get("chunk_id"),
    )


def extract_protected_tokens(query: str) -> dict:
    """从查询中提取需要字面保护的目标。"""
    query = query or ""
    models = {
        match.group(0).upper() for match in _MODEL_RE.finditer(query)
    }
    numeric = {match.group(1) for match in _NUM_UNIT_RE.finditer(query)}
    quoted = []
    for pattern in _QUOTE_RES:
        quoted.extend(match.group(1) for match in pattern.finditer(query))
    return {
        "models": models,
        "numeric": numeric,
        "quoted": quoted,
        "full_terms": set(keyword_index.split_terms(query)),
    }


def term_eligibility(
    term: str,
    query_tokens: dict,
    term_df: int | None,
) -> tuple[bool, str]:
    """判断一个 matched_term 是否具有取得席位的资格。"""
    normalized = (term or "").strip()
    if not normalized or normalized.lower() in BROAD_TERMS:
        return False, "broad_or_empty"
    if normalized.upper() in query_tokens["models"] or _MODEL_RE.fullmatch(
        normalized
    ):
        return True, "model_code"
    if normalized in query_tokens["numeric"]:
        return True, "numeric_unit"
    if any(normalized in quoted for quoted in query_tokens["quoted"]):
        return True, "quoted_term"
    if (
        normalized in query_tokens["full_terms"]
        and len(normalized) >= 3
        and term_df is not None
        and term_df <= MAX_IDF_TERM_DF
    ):
        return True, "high_idf"
    return False, "not_protected"


def _brief(row: dict) -> dict:
    return {
        "doc_id": row.get("doc_id"),
        "chunk_id": row.get("chunk_id"),
        "start_line": row.get("start_line"),
        "filename": row.get("filename"),
        "matched_term": row.get("matched_term", ""),
        "pre_seat_rank": row.get("pre_seat_rank"),
        "rrf_score": row.get("rrf_score"),
        "evidence_unit_key": list(evidence_key(row)),
        "seat_reason": row.get("seat_reason"),
        "keyword_seat": bool(row.get("keyword_seat")),
    }


def _copy_as_seat(row: dict, order: int, term: str, reason: str) -> dict:
    selected = dict(row)
    selected["matched_term"] = term
    selected["keyword_seat"] = True
    selected["keyword_seat_order"] = order
    selected["seat_reason"] = reason
    return selected


def _finalize_rows(ordered: list[dict], limit: int = 5) -> dict:
    selected: list[dict] = []
    seen: set = set()
    duplicate_skipped: list[dict] = []
    other_dedup_skipped: list[dict] = []
    for row in ordered:
        key = evidence_key(row)
        if key in seen:
            if row.get("keyword_seat"):
                duplicate_skipped.append(_brief(row))
            else:
                other_dedup_skipped.append(_brief(row))
            continue
        seen.add(key)
        selected.append(row)
        if len(selected) >= limit:
            break
    return {
        "selected": selected,
        "duplicate_skipped": duplicate_skipped,
        "other_dedup_skipped": other_dedup_skipped,
    }


def _term_df(row: dict, term_df_map: dict[str, int]) -> int | None:
    if row.get("term_df") is not None:
        return int(row["term_df"])
    return term_df_map.get(row.get("matched_term", ""))


def _select_legacy(
    keyword_rows: list[dict],
    query: str,
    term_df_map: dict[str, int],
    *,
    gated: bool,
    max_reserved: int,
) -> tuple[list[dict], list[dict]]:
    tokens = extract_protected_tokens(query)
    by_term: dict[str, list[dict]] = {}
    for row in keyword_rows:
        by_term.setdefault(row.get("matched_term", ""), []).append(row)
    rarest_first = sorted(
        by_term.items(), key=lambda item: (len(item[1]), item[0])
    )
    reserved: list[dict] = []
    audit: list[dict] = []
    for term, group in rarest_first:
        eligible, reason = (
            term_eligibility(term, tokens, _term_df(group[0], term_df_map))
            if gated
            else (True, "ungated")
        )
        audit.append(
            {
                "term": term,
                "group_size": len(group),
                "eligible": eligible,
                "reason": reason,
                "candidate": _brief(group[0]),
            }
        )
        if not eligible or len(reserved) >= max_reserved:
            continue
        reserved.append(
            _copy_as_seat(group[0], len(reserved) + 1, term, reason)
        )
    return reserved, audit


def _late_eligible(
    ranked_rows: list[dict],
    keyword_rows: list[dict],
    query: str,
    term_df_map: dict[str, int],
    natural_top5_keys: set,
) -> tuple[dict | None, list[dict]]:
    tokens = extract_protected_tokens(query)
    keywords_by_key: dict[tuple, list[dict]] = {}
    for row in keyword_rows:
        key = (row.get("doc_id"), row.get("start_line"))
        keywords_by_key.setdefault(key, []).append(row)

    audit: list[dict] = []
    best: dict | None = None
    for row in ranked_rows:
        if evidence_key(row) in natural_top5_keys:
            continue
        if int(row.get("pre_seat_rank") or 0) > 12:
            continue
        key = (row.get("doc_id"), row.get("start_line"))
        matched = keywords_by_key.get(key) or []
        eligible_term = None
        eligible_reason = None
        for kw_row in matched:
            term = kw_row.get("matched_term", "")
            eligible, reason = term_eligibility(
                term, tokens, _term_df(kw_row, term_df_map)
            )
            if eligible:
                eligible_term = term
                eligible_reason = reason
                break
        if not matched:
            continue
        audit.append(
            {
                "candidate": _brief(row),
                "eligible": eligible_term is not None,
                "reason": eligible_reason or "not_protected",
                "matched_term": eligible_term or matched[0].get("matched_term", ""),
            }
        )
        if eligible_term is not None and best is None:
            best = _copy_as_seat(
                row, 1, eligible_term, eligible_reason or "eligible"
            )
            best["pre_seat_rank"] = row.get("pre_seat_rank")
    return best, audit


def apply_seat_strategy(
    ranked_rows: list[dict],
    keyword_rows: list[dict],
    strategy: str,
    query: str,
    *,
    limit: int = 5,
    max_reserved: int = 2,
    term_df_map: dict[str, int] | None = None,
) -> dict:
    """对一次重排结果离线应用 S0~S5；返回最终行与完整席位审计。"""
    strategy = resolve_strategy(strategy, False)
    term_df_map = term_df_map or {}
    ranked = []
    for index, row in enumerate(ranked_rows, start=1):
        copied = dict(row)
        copied.setdefault("pre_seat_rank", index)
        ranked.append(copied)

    natural_result = _finalize_rows(ranked, limit)
    natural_top5 = natural_result["selected"]
    natural_top5_keys = {evidence_key(row) for row in natural_top5}
    natural_unique = _finalize_rows(ranked, max(len(ranked), limit))["selected"]

    audit = {
        "strategy": strategy,
        "gate_version": SEAT_GATE_VERSION if "gated" in strategy else None,
        "original_top5": [_brief(row) for row in natural_top5],
        "eligible_candidates": [],
        "attempted": [],
        "inserted": [],
        "duplicate_skipped": [],
        "replaced_items": [],
        "extra_context": [],
    }
    selected = natural_top5
    extra_rows: list[dict] = []

    if strategy in ("legacy_early", "gated_early"):
        reserved, eligible_audit = _select_legacy(
            keyword_rows,
            query,
            term_df_map,
            gated=strategy == "gated_early",
            max_reserved=max_reserved,
        )
        ordered = [dict(row) for row in ranked]
        for position, row in enumerate(reserved):
            insert_at = min(len(ordered), position * 2 + 1)
            ordered.insert(insert_at, row)
            audit["attempted"].append(
                {**_brief(row), "position": insert_at + 1}
            )
        finalized = _finalize_rows(ordered, limit)
        selected = finalized["selected"]
        audit["duplicate_skipped"] = finalized["duplicate_skipped"]
        audit["eligible_candidates"] = eligible_audit
        audit["inserted"] = [
            {**_brief(row), "position": index}
            for index, row in enumerate(selected, start=1)
            if row.get("keyword_seat")
        ]

    elif strategy == "ungated_last":
        reserved, eligible_audit = _select_legacy(
            keyword_rows,
            query,
            term_df_map,
            gated=False,
            max_reserved=1,
        )
        ordered = [dict(row) for row in ranked]
        if reserved:
            insert_at = min(len(ordered), limit - 1)
            ordered.insert(insert_at, reserved[0])
            audit["attempted"].append(
                {**_brief(reserved[0]), "position": insert_at + 1}
            )
        finalized = _finalize_rows(ordered, limit)
        selected = finalized["selected"]
        audit["duplicate_skipped"] = finalized["duplicate_skipped"]
        audit["eligible_candidates"] = eligible_audit
        audit["inserted"] = [
            {**_brief(row), "position": index}
            for index, row in enumerate(selected, start=1)
            if row.get("keyword_seat")
        ]

    elif strategy in ("gated_last", "extra_context"):
        best, eligible_audit = _late_eligible(
            ranked,
            keyword_rows,
            query,
            term_df_map,
            natural_top5_keys,
        )
        audit["eligible_candidates"] = eligible_audit
        if best is not None:
            if strategy == "gated_last":
                remaining = [
                    row
                    for row in natural_unique
                    if evidence_key(row) != evidence_key(best)
                ]
                ordered = remaining[: limit - 1] + [best] + remaining[
                    limit - 1 :
                ]
                finalized = _finalize_rows(ordered, limit)
                selected = finalized["selected"]
                audit["duplicate_skipped"] = finalized["duplicate_skipped"]
                audit["attempted"].append(
                    {**_brief(best), "position": limit}
                )
                audit["inserted"] = [
                    {**_brief(row), "position": index}
                    for index, row in enumerate(selected, start=1)
                    if row.get("keyword_seat")
                ]
            else:
                extra_rows = [best]
                audit["extra_context"] = [_brief(best)]

    elif strategy != "off":
        raise ValueError(f"未知席位策略：{strategy}")

    final_keys = {evidence_key(row) for row in selected}
    audit["replaced_items"] = [
        _brief(row)
        for row in natural_top5
        if evidence_key(row) not in final_keys
    ]
    audit["final_top5"] = [
        {
            **_brief(row),
            "position": index,
        }
        for index, row in enumerate(selected, start=1)
    ]
    audit["inserted_count"] = len(audit["inserted"])
    audit["retained_count"] = len(audit["inserted"])
    audit["duplicate_skipped_count"] = len(audit["duplicate_skipped"])
    audit["inserted"] = [
        {
            "position": item["position"],
            "seat_order": index,
            "matched_term": item.get("matched_term", ""),
            "doc_id": item.get("doc_id"),
            "chunk_id": item.get("chunk_id"),
            "start_line": item.get("start_line"),
            "pre_seat_rank": item.get("pre_seat_rank"),
            "rrf_score": item.get("rrf_score"),
            "seat_reason": item.get("seat_reason"),
        }
        for index, item in enumerate(audit["inserted"], start=1)
    ]
    return {
        "strategy": strategy,
        "selected_rows": selected,
        "extra_rows": extra_rows,
        "audit": audit,
    }
