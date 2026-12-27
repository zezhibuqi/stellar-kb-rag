"""E1 hybrid probe：在主库上比较 vector vs hybrid 对新增类似题的兜底规律。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
QUESTIONS = PROJECT_ROOT / "docs/experiments/e1-hybrid-probe/questions_enriched.json"
OUT_DIR = PROJECT_ROOT / "docs/experiments/e1-hybrid-probe/run"
REPEATS = 3
sys.path.insert(0, str(BACKEND_DIR))

import rag  # noqa: E402


def gold_ranks(items: list[dict], gold: set[tuple]) -> list[int]:
    ranks = []
    for index, item in enumerate(items, start=1):
        if (item.get("doc_id"), item.get("chunk_id")) in gold:
            ranks.append(index)
    return ranks


def main() -> None:
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    if len(questions) != 12:
        raise RuntimeError(f"probe 题数应为 12，实际 {len(questions)}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    records = []
    for question in questions:
        gold = {(g["doc_id"], g["chunk_id"]) for g in question.get("gold_chunks") or []}
        for cond in ("vector", "hybrid"):
            for rep in range(1, REPEATS + 1):
                result = rag.hybrid_retrieve_with_permission(
                    question["question"],
                    "admin",
                    retrieval_mode=cond,
                    rerank=True,
                    keyword_seat=False,
                    include_candidates=True,
                )
                items = result.get("items") or []
                ranks = gold_ranks(items, gold)
                records.append(
                    {
                        "question_id": question["id"],
                        "subset": question["subset"],
                        "type": question["type"],
                        "question": question["question"],
                        "condition": cond,
                        "repeat": rep,
                        "gold_ranks": ranks,
                        "hit": bool(ranks),
                        "returned": [
                            {
                                "filename": item.get("filename"),
                                "chunk_id": item.get("chunk_id"),
                                "start_line": item.get("start_line"),
                            }
                            for item in items
                        ],
                    }
                )
                print(f"[probe] {question['id']} {cond} rep{rep} ranks={ranks}", flush=True)

    with (OUT_DIR / "results.jsonl").open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    by_q: dict[str, dict[str, list[dict]]] = {}
    for record in records:
        by_q.setdefault(record["question_id"], {}).setdefault(record["condition"], []).append(record)

    lines = [
        "# E1 hybrid probe：新增类似题",
        "",
        "## 协议",
        "",
        "- 主库 22 docs / 865 chunks；不修改索引。",
        "- 12 道新增探针题：6 道企业概况/精确字段，6 道产品多属性表。",
        "- vector vs hybrid；seat off，rerank on；每题每条件重复 3 次。",
        "- 主判据：Gold Chunk 是否进入返回 Top-5。",
        "",
        "## 结果",
        "",
        "| 题号 | 子集 | 问题 | vector ranks | hybrid ranks | 判定 |",
        "|:--|:--|:--|:--|:--|:--|",
    ]
    counts = {"hybrid_only": 0, "vector_only": 0, "both": 0, "neither": 0}
    for question in questions:
        qid = question["id"]
        v = by_q[qid]["vector"]
        h = by_q[qid]["hybrid"]
        v_hit = any(r["hit"] for r in v)
        h_hit = any(r["hit"] for r in h)
        if h_hit and not v_hit:
            verdict = "hybrid_only"
        elif v_hit and not h_hit:
            verdict = "vector_only"
        elif v_hit and h_hit:
            verdict = "both"
        else:
            verdict = "neither"
        counts[verdict] += 1
        v_ranks = "; ".join(str(r["gold_ranks"]) for r in v)
        h_ranks = "; ".join(str(r["gold_ranks"]) for r in h)
        lines.append(
            f"| {qid} | {question['subset']} | {question['question']} | {v_ranks} | {h_ranks} | {verdict} |"
        )
    lines += [
        "",
        "## 汇总",
        "",
        f"- hybrid_only：{counts['hybrid_only']}",
        f"- vector_only：{counts['vector_only']}",
        f"- both：{counts['both']}",
        f"- neither：{counts['neither']}",
        "",
        "## 判读",
        "",
        "- hybrid_only 才支持“向量漏、混合兜底”的规律；vector_only 是反例。",
        "- 这是新增探针，不是冻结 clean test；只用于解释机制，不进入 E1 主表。",
        "- 如果 hybrid_only 仍然很少，说明当前 bge-m3 + reranker 下兜底是低频事件。",
    ]
    (OUT_DIR / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
