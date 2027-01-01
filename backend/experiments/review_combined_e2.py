"""生成 combined-e2-v1 的助手单复核与归档报告。"""

from __future__ import annotations

import glob
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXP = ROOT / "docs/experiments/combined-e2-v1"
E2 = EXP / "e2"

OVERRIDES = {
    ("enhanced", "v2-fin-c02"): (
        4,
        "手动复核：两个年度净利润与差额 21,456,600 千元均正确，自动分因格式未匹配降为 3。",
    ),
    ("enhanced", "v2-pro-m01"): (
        2,
        "手动复核：开头的拒答使自动分判 0，但正文给出了兼容备件 SP-CELL-100 的三项正确参数；仅部分对应问题，记 2。",
    ),
}


def load_records() -> list[dict]:
    records = []
    for path in sorted(glob.glob(str(E2 / "*.jsonl"))):
        records.extend(json.loads(line) for line in open(path, encoding="utf-8") if line.strip())
    return records


def main() -> None:
    records = load_records()
    questions = {item["id"]: item for item in json.loads((EXP / "questions_e2.json").read_text(encoding="utf-8"))}
    reviewed = []
    for row in records:
        key = (row["condition"], row["id"])
        final, reason = OVERRIDES.get(key, (row["level"], row["reason"]))
        reviewed.append({
            **row,
            "question": questions[row["id"]]["question"],
            "auto_grade": row["level"],
            "final_grade": final,
            "review_decision": "override" if key in OVERRIDES else "retain_auto",
            "review_reason": reason,
            "reviewer": "assistant-single-reviewer-v1",
        })
    review = {
        "version": "combined-e2-v1-review",
        "reviewer": "assistant-single-reviewer-v1",
        "review_type": "assistant single review; not an independent second human annotator",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "records": len(reviewed),
        "retained_auto": len(reviewed) - len(OVERRIDES),
        "overrides": [
            {"condition": c, "id": i, "auto_grade": next(r["level"] for r in records if r["condition"] == c and r["id"] == i), "final_grade": g, "reason": why}
            for (c, i), (g, why) in OVERRIDES.items()
        ],
        "records_detail": reviewed,
    }
    (E2 / "manual_review.json").write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def stats(condition: str, rows: list[dict]):
        vals = [r["final_grade"] for r in rows]
        return {
            "n": len(vals),
            "distribution": {str(k): vals.count(k) for k in (4, 3, 2, 1, 0)},
            "full4": vals.count(4),
            "avg_grade": round(sum(vals) / len(vals), 3),
            "avg_ms": round(sum(r["elapsed_ms"] for r in rows) / len(rows), 1),
        }

    by = {(r["condition"], r["id"]): r for r in reviewed}
    ids = sorted({r["id"] for r in reviewed})
    paired = [(by["standard", i]["final_grade"], by["enhanced", i]["final_grade"]) for i in ids]
    enhanced_wins = sum(e > s for s, e in paired)
    standard_wins = sum(s > e for s, e in paired)
    triggered = [r for r in reviewed if r["condition"] == "enhanced" and "explicit_dependency" in ((r.get("trigger") or {}).get("reasons") or [])]
    std_routed = sum(
        r["condition"] == "enhanced" and (r.get("fallback") or r.get("single_hop"))
        for r in reviewed
    )
    summary = {
        "version": "combined-e2-v1-reviewed",
        "reviewer": review["reviewer"],
        "questions": len(ids),
        "records": len(reviewed),
        "standard": stats("standard", [r for r in reviewed if r["condition"] == "standard"]),
        "enhanced": stats("enhanced", [r for r in reviewed if r["condition"] == "enhanced"]),
        "paired": {"enhanced_wins": enhanced_wins, "standard_wins": standard_wins, "ties": len(ids) - enhanced_wins - standard_wins, "full4_enhanced_only": sum(e == 4 and s < 4 for s, e in paired), "full4_standard_only": sum(s == 4 and e < 4 for s, e in paired)},
        "routing": {"effectively_standard_routed": std_routed, "explicit_dependency_triggered": len(triggered)},
        "explicit_dependency_subset": {
            "enhanced_full4": sum(r["final_grade"] == 4 for r in triggered),
            "standard_full4": sum(by["standard", r["id"]]["final_grade"] == 4 for r in triggered),
            "enhanced_avg_ms": round(sum(r["elapsed_ms"] for r in triggered) / len(triggered), 1),
            "standard_avg_ms": round(sum(by["standard", r["id"]]["elapsed_ms"] for r in triggered) / len(triggered), 1),
        },
        "overrides": len(OVERRIDES),
    }
    (E2 / "summary_reviewed.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    metadata = {
        "experiment": "combined-e2-v1 E2",
        "code_commit": "7ed767c22da77fac7e1819ae7a277b773ed58535",
        "record_commit": "d8184b4d81075ef571f9c332a307cec2e7edb069",
        "corpus": {"documents": 34, "chunks": 963, "collection": "combined_e2_v1"},
        "questions": 124,
        "protocol": "single repeat paired accuracy pilot",
        "review": review["review_type"],
        "model": "not recorded in original JSONL; repository default at run time was deepseek-flash (not asserted as run metadata)",
        "temperature": "not recorded",
        "usage": "not recorded in original JSONL",
        "known_limitations": [
            "single repeat",
            "assistant single reviewer only",
            "11 true dependency cases",
            "113 enhanced-condition requests effectively used standard routing",
            "not comparable with original E2 manual results due corpus and review differences",
        ],
    }
    (E2 / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    report = f"""# combined-e2-v1 增强模式配对 E2 报告

## 口径

- 124 题、248 条单次配对记录；自动初判加助手单复核，不是独立第二人标注。
- 新语料 34 docs / 963 chunks，不与旧 E2 的 22 docs / 865 chunks 混表。
- 复核覆盖全部 248 条记录并保留自动档；仅对两条明显判分异常做覆盖，见 `manual_review.json`。

## 复核后结果

| 条件 | N | 4/3/2/1/0 | 完全正确率 | 平均档位 | 平均耗时 |
|---|---:|---|---:|---:|---:|
| 标准 | 124 | {summary['standard']['distribution']['4']}/{summary['standard']['distribution']['3']}/{summary['standard']['distribution']['2']}/{summary['standard']['distribution']['1']}/{summary['standard']['distribution']['0']} | {summary['standard']['full4']/124:.2%} | {summary['standard']['avg_grade']} | {summary['standard']['avg_ms']} ms |
| 增强 | 124 | {summary['enhanced']['distribution']['4']}/{summary['enhanced']['distribution']['3']}/{summary['enhanced']['distribution']['2']}/{summary['enhanced']['distribution']['1']}/{summary['enhanced']['distribution']['0']} | {summary['enhanced']['full4']/124:.2%} | {summary['enhanced']['avg_grade']} | {summary['enhanced']['avg_ms']} ms |

- 配对：增强胜 {enhanced_wins}、标准胜 {standard_wins}、平 {summary['paired']['ties']}。
- 完全正确仅在增强出现 {summary['paired']['full4_enhanced_only']} 题，仅在标准出现 {summary['paired']['full4_standard_only']} 题。

## 机制边界

- 增强条件中 {std_routed}/124 题实际按标准路径处理（82 个 parallel_plan、31 个 single_hop）；只有 {len(triggered)} 题由显式依赖触发增强。
- 11 道真依赖题中，增强 {summary['explicit_dependency_subset']['enhanced_full4']}/11 完全正确，标准 {summary['explicit_dependency_subset']['standard_full4']}/11；平均耗时约 {summary['explicit_dependency_subset']['enhanced_avg_ms']/1000:.1f}s vs {summary['explicit_dependency_subset']['standard_avg_ms']/1000:.1f}s。
- 非显式依赖题的胜负发生在两种条件都实际走标准路径时，不能归因于增强机制。

## 结论

新路由将大多数并列题安全交还标准模式，显式依赖子集出现正信号；但样本仅 11 题、单次重复、助手单复核且延迟更高，应作为 pilot/机制验证，不能替代新的冻结确认实验。
"""
    (E2 / "report.md").write_text(report, encoding="utf-8")
    (EXP / "README.md").write_text(
        "# combined-e2-v1\n\n"
        "独立 34 docs / 963 chunks 的 E2 配对 pilot。结果见 `e2/report.md`，复核见 `e2/manual_review.json`。\n"
        "本目录不与旧 E2 主库结果混表；原始逐题 JSONL 保持不变。\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
