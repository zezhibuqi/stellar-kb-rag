"""E1 精确匹配 pilot：只跑 C1/C2/C3/C4，seat off + rerank on。

独立 pilot collection；不读主 enterprise_knowledge，不写主库。
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
PILOT_ROOT = (BACKEND_DIR / "data/e1-exact-pilot2-v1").resolve()
COLLECTION_NAME = "e1_exact_pilot2_v1"
QUESTIONS = PROJECT_ROOT / "docs/experiments/e1-exact-pilot2/questions_enriched.json"
OUT_DIR = PROJECT_ROOT / "docs/experiments/e1-exact-pilot2/run"
CONDITIONS = ("vector", "bm25", "keyword", "hybrid")

os.environ["DATABASE_URL"] = str(PILOT_ROOT / "app.db")
os.environ["CHROMA_PERSIST_DIR"] = str(PILOT_ROOT / "chroma")
os.environ["JWT_SECRET_KEY"] = "e1-exact-pilot2-only-not-production"
sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402
from experiments.runner import collect_metadata, run_condition, write_jsonl  # noqa: E402


def _hit(record: dict) -> bool:
    return bool(record.get("gold_chunk_hit"))


def _rr(record: dict) -> float:
    return float(record.get("gold_chunk_rr") or 0.0)


def _summary(records: list[dict]) -> dict:
    return {
        "n": len(records),
        "hit": sum(_hit(r) for r in records),
        "hit_rate": round(sum(_hit(r) for r in records) / len(records), 6) if records else 0.0,
        "mrr": round(sum(_rr(r) for r in records) / len(records), 6) if records else 0.0,
        "raw_top30": sum(bool(r.get("gold_chunk_raw_top30_hit")) for r in records),
        "raw_rate": round(sum(bool(r.get("gold_chunk_raw_top30_hit")) for r in records) / len(records), 6) if records else 0.0,
        "fused": sum(bool(r.get("gold_chunk_in_fused_candidates")) for r in records),
        "fused_rate": round(sum(bool(r.get("gold_chunk_in_fused_candidates")) for r in records) / len(records), 6) if records else 0.0,
    }


def _by_subset(records: list[dict], subset: str) -> list[dict]:
    return [r for r in records if r.get("subset") == subset]


def _pair(records: list[dict], left: str, right: str) -> dict:
    by_q: dict[str, dict[str, dict]] = {}
    for record in records:
        by_q.setdefault(record["question_id"], {})[record["condition"]] = record
    wins = losses = ties = 0
    rows = []
    for qid, group in sorted(by_q.items()):
        if left not in group or right not in group:
            continue
        a, b = _hit(group[left]), _hit(group[right])
        if a and not b:
            wins += 1
            diff = "left_only"
        elif b and not a:
            losses += 1
            diff = "right_only"
        else:
            ties += 1
            diff = "tie"
        rows.append(
            {
                "question_id": qid,
                "subset": group[left].get("subset"),
                "left": left,
                "right": right,
                "left_hit": a,
                "right_hit": b,
                "left_rank": group[left].get("gold_chunk_rank"),
                "right_rank": group[right].get("gold_chunk_rank"),
                "diff": diff,
            }
        )
    return {"wins": wins, "losses": losses, "ties": ties, "rows": rows}


def main() -> None:
    if Path(os.environ["DATABASE_URL"]).resolve() != PILOT_ROOT / "app.db":
        raise RuntimeError("未指向 pilot 数据库")
    chroma_store.COLLECTION_NAME = COLLECTION_NAME
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    if len(questions) != 26:
        raise RuntimeError(f"pilot 题数应为 26，实际 {len(questions)}")
    metadata = collect_metadata()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    for condition in CONDITIONS:
        print(f"[E1-EXACT] {condition}", flush=True)
        batch = run_condition(
            questions,
            experiment="E1-EXACT-PILOT",
            condition=condition,
            rerank=True,
            keyword_seat=False,
            metadata=metadata,
        )
        for record in batch:
            record["subset"] = next(
                (q.get("subset") for q in questions if q["id"] == record["question_id"]),
                None,
            )
        records.extend(batch)
        write_jsonl(OUT_DIR / "results.jsonl", records)
        print(
            f"[E1-EXACT] {condition}: "
            f"hit={sum(_hit(r) for r in batch)}/{len(batch)} "
            f"raw={sum(bool(r.get('gold_chunk_raw_top30_hit')) for r in batch)}/{len(batch)}",
            flush=True,
        )

    (OUT_DIR / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    summary = {
        condition: {
            "overall": _summary([r for r in records if r["condition"] == condition]),
            "exact": _summary([r for r in records if r["condition"] == condition and r.get("subset") == "exact"]),
            "semantic": _summary([r for r in records if r["condition"] == condition and r.get("subset") == "semantic"]),
        }
        for condition in CONDITIONS
    }
    pairs = {
        "C4_vs_C1": _pair(records, "hybrid", "vector"),
        "C4_vs_C3": _pair(records, "hybrid", "keyword"),
        "C3_vs_C1": _pair(records, "keyword", "vector"),
    }
    (OUT_DIR / "summary.json").write_text(
        json.dumps({"summary": summary, "pairs": pairs}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# E1 精确匹配 pilot 结果",
        "",
        "## 协议",
        "",
        "- 独立 pilot collection `e1_exact_pilot_v1`；5 篇文档 / 30 chunks；不写主库。",
        "- 26 题：18 道 exact（12 code/ID + 6 numeric），8 道 semantic。",
        "- C1 vector / C2 FTS5 trigram BM25 / C3 project keyword / C4 hybrid；seat off，rerank on。",
        "- 主判据：Gold Chunk Hit@5；辅助：Raw Top-30、Fused Coverage、MRR。",
        "",
        "## 总体与子集",
        "",
        "| 条件 | 子集 | N | Hit@5 | MRR | Raw Top-30 | Fused Coverage |",
        "|:--|:--|--:|--:|--:|--:|--:|",
    ]
    for condition in CONDITIONS:
        for subset in ("overall", "exact", "semantic"):
            s = summary[condition][subset]
            lines.append(
                f"| {condition} | {subset} | {s['n']} | {s['hit_rate']:.2%} | {s['mrr']:.4f} | "
                f"{s['raw_rate']:.2%} | {s['fused_rate']:.2%} |"
            )
    lines += [
        "",
        "## 配对差异（Gold Chunk Hit@5）",
        "",
        "| 比较 | 左胜 | 右胜 | 平 |",
        "|:--|--:|--:|--:|",
    ]
    for name, pair in pairs.items():
        lines.append(f"| {name} | {pair['wins']} | {pair['losses']} | {pair['ties']} |")
    exact_pair = [r for r in pairs["C4_vs_C1"]["rows"] if r.get("subset") == "exact"]
    semantic_pair = [r for r in pairs["C4_vs_C1"]["rows"] if r.get("subset") == "semantic"]
    lines += [
        "",
        "### C4 vs C1 逐题差异（exact）",
        "",
        "| 题号 | C4 | C1 | C4 rank | C1 rank | 差异 |",
        "|:--|:--|:--|--:|--:|:--|",
    ]
    for row in exact_pair:
        lines.append(
            f"| {row['question_id']} | {'✓' if row['left_hit'] else '×'} | {'✓' if row['right_hit'] else '×'} | "
            f"{row['left_rank'] if row['left_rank'] is not None else '—'} | "
            f"{row['right_rank'] if row['right_rank'] is not None else '—'} | {row['diff']} |"
        )
    lines += [
        "",
        "### C4 vs C1 逐题差异（semantic）",
        "",
        "| 题号 | C4 | C1 | C4 rank | C1 rank | 差异 |",
        "|:--|:--|:--|--:|--:|:--|",
    ]
    for row in semantic_pair:
        lines.append(
            f"| {row['question_id']} | {'✓' if row['left_hit'] else '×'} | {'✓' if row['right_hit'] else '×'} | "
            f"{row['left_rank'] if row['left_rank'] is not None else '—'} | "
            f"{row['right_rank'] if row['right_rank'] is not None else '—'} | {row['diff']} |"
        )
    lines += [
        "",
        "## 判读",
        "",
        "- 这是 26 题 pilot，只用于判断“精确匹配子集是否有 hybrid 信号”，不做显著性/生产泛化结论。",
        "- 如果 C4 在 exact 子集上比 C1 多命中 ≥3 题、且 semantic 不下降，才值得扩到 v2。",
        "- 如果 C4 exact 优势 <2 题，或 semantic 明显下降，不进入 v2，改用条件路由/案例研究。",
        "",
        "## 产物",
        "",
        "- `results.jsonl`：104 条逐题记录。",
        "- `summary.json`：总体/子集/配对汇总。",
        "- `metadata.json`：环境与索引版本。",
    ]
    (OUT_DIR / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[E1-EXACT] done: {OUT_DIR / 'report.md'}", flush=True)


if __name__ == "__main__":
    main()
