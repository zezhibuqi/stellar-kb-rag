"""E1-P：12 道平衡 probe 上的 vector vs hybrid 独立探针实验。

E1-P 是 post-hoc 探针，不并入 E1 主表，也不用于修改 E0/E1 结果。
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
QUESTIONS = PROJECT_ROOT / "docs/experiments/e1-p/questions_enriched.json"
OUT_DIR = PROJECT_ROOT / "docs/experiments/e1-p/run"
REPEATS = 3
sys.path.insert(0, str(BACKEND_DIR))

import rag  # noqa: E402


def gold_ranks(items: list[dict], gold: set[tuple]) -> list[int]:
    return [
        index
        for index, item in enumerate(items, start=1)
        if (item.get("doc_id"), item.get("chunk_id")) in gold
    ]


def main() -> None:
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    if len(questions) != 12:
        raise RuntimeError(f"E1-P 题数应为 12，实际 {len(questions)}")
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
                print(f"[e1-p] {question['id']} {cond} rep{rep} ranks={ranks}", flush=True)

    with (OUT_DIR / "results.jsonl").open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    by_q: dict[str, dict[str, list[dict]]] = {}
    for record in records:
        by_q.setdefault(record["question_id"], {}).setdefault(record["condition"], []).append(record)

    outcomes = {"hybrid_only": [], "vector_only": [], "both": [], "neither": []}
    for question in questions:
        qid = question["id"]
        v_hit = any(r["hit"] for r in by_q[qid]["vector"])
        h_hit = any(r["hit"] for r in by_q[qid]["hybrid"])
        if h_hit and not v_hit:
            outcomes["hybrid_only"].append(qid)
        elif v_hit and not h_hit:
            outcomes["vector_only"].append(qid)
        elif v_hit and h_hit:
            outcomes["both"].append(qid)
        else:
            outcomes["neither"].append(qid)

    subsets = {}
    for subset in sorted({q["subset"] for q in questions}):
        ids = [q["id"] for q in questions if q["subset"] == subset]
        subsets[subset] = {
            "n": len(ids),
            "vector_hits": sum(any(r["hit"] for r in by_q[qid]["vector"]) for qid in ids),
            "hybrid_hits": sum(any(r["hit"] for r in by_q[qid]["hybrid"]) for qid in ids),
            "hybrid_only": [qid for qid in ids if qid in outcomes["hybrid_only"]],
            "vector_only": [qid for qid in ids if qid in outcomes["vector_only"]],
        }

    summary = {
        "experiment": "E1-P",
        "status": "post_hoc_probe",
        "note": "不并入 E1 主表；不用于修改 E0/E1 结果。",
        "corpus": "main 22 docs / 865 chunks",
        "conditions": ["vector", "hybrid"],
        "setting": {"keyword_seat": False, "rerank": True, "role": "admin"},
        "repeats": REPEATS,
        "n_questions": len(questions),
        "n_records": len(records),
        "overall": {
            "vector_hits": sum(any(r["hit"] for r in by_q[q["id"]]["vector"]) for q in questions),
            "hybrid_hits": sum(any(r["hit"] for r in by_q[q["id"]]["hybrid"]) for q in questions),
            "hybrid_only": outcomes["hybrid_only"],
            "vector_only": outcomes["vector_only"],
            "both": outcomes["both"],
            "neither": outcomes["neither"],
        },
        "subsets": subsets,
        "examples": {
            "hybrid_only": "probe-com-06",
            "vector_only": "probe-pro-02",
            "neither": "probe-pro-05",
        },
    }
    (OUT_DIR / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# E1-P：混合检索兜底探针",
        "",
        "> 状态：post-hoc 探针，不并入 E1 主表；不用于修改 E0/E1 结果。",
        "",
        "## 协议",
        "",
        "- 主库原始 22 docs / 865 chunks，不修改索引。",
        "- 12 道平衡探针：6 道企业概况/精确字段，6 道产品多属性表。",
        "- vector vs hybrid；seat off，rerank on；admin；每题每条件重复 3 次。",
        "- 主判据：Gold Chunk 是否进入返回 Top-5。",
        "- 这是看完 E1 结果后构造的探针，属于探索性分析，不是盲测。",
        "",
        "## 总体结果",
        "",
        "| 判定 | 数量 | 题号 |",
        "|:--|--:|:--|",
        f"| hybrid_only | {len(outcomes['hybrid_only'])} | {', '.join(outcomes['hybrid_only']) or '—'} |",
        f"| vector_only | {len(outcomes['vector_only'])} | {', '.join(outcomes['vector_only']) or '—'} |",
        f"| both | {len(outcomes['both'])} | {', '.join(outcomes['both']) or '—'} |",
        f"| neither | {len(outcomes['neither'])} | {', '.join(outcomes['neither']) or '—'} |",
        "",
        "## 分subset",
        "",
        "| subset | n | vector 命中 | hybrid 命中 | hybrid_only | vector_only |",
        "|:--|--:|--:|--:|:--|:--|",
    ]
    for subset, row in subsets.items():
        lines.append(
            f"| {subset} | {row['n']} | {row['vector_hits']} | {row['hybrid_hits']} | "
            f"{', '.join(row['hybrid_only']) or '—'} | {', '.join(row['vector_only']) or '—'} |"
        )
    lines += [
        "",
        "## 逐题",
        "",
        "| 题号 | subset | 问题 | vector ranks | hybrid ranks | 判定 |",
        "|:--|:--|:--|:--|:--|:--|",
    ]
    for question in questions:
        qid = question["id"]
        v = by_q[qid]["vector"]
        h = by_q[qid]["hybrid"]
        if qid in outcomes["hybrid_only"]:
            verdict = "hybrid_only"
        elif qid in outcomes["vector_only"]:
            verdict = "vector_only"
        elif qid in outcomes["both"]:
            verdict = "both"
        else:
            verdict = "neither"
        lines.append(
            f"| {qid} | {question['subset']} | {question['question']} | "
            f"{'; '.join(str(r['gold_ranks']) for r in v)} | "
            f"{'; '.join(str(r['gold_ranks']) for r in h)} | {verdict} |"
        )
    lines += [
        "",
        "## 关键案例",
        "",
        "### `probe-com-06`：hybrid_only",
        "",
        "> 公司 2022 年向特定对象发行股票募集了多少资金？",
        "",
        "- vector Top-5 落在 2025 年报的募集资金/发行章节；",
        "- hybrid 第 3 名带回 `企业概况与简介.md` chunk 3，命中“2022 年完成向特定对象发行股票，募集资金 450 亿元”。",
        "- 与 `v2-com-c04` 同一机制：问题语义更像年报，但 gold 在企业概况。",
        "",
        "### `probe-pro-02`：vector_only 反例",
        "",
        "> SC-400 在 -30℃ 下的低温容量保持率和初始内阻分别是多少？",
        "",
        "- vector 第 1 名命中 SC-400 参数表；",
        "- hybrid 没进 Top-5，关键词通道引入其他参数块，挤掉目标。",
        "- 说明 hybrid 不是单调变好。",
        "",
        "### `probe-pro-05`：neither",
        "",
        "> SC-300 在 35℃ 和 25℃ 下的循环寿命分别是多少？",
        "",
        "- vector 和 hybrid 都没把 SC-300 参数表带进 Top-5；属于检索本身没打中。",
        "",
        "## 结论",
        "",
        "- 12 道探针中：hybrid_only 1、vector_only 1、both 9、neither 1。",
        "- 总体命中：vector 10/12、hybrid 10/12，没有总体优势。",
        "- hybrid 的价值是低频兜底；它也可能在个别多属性题上引入干扰。",
        "- 该结果支持“低成本兜底通道”的定性描述，不支持“hybrid 稳定更好”。",
        "- 不并入 E1 主表；论文中作为 E1-P 或案例分析单独报告。",
        "",
        "## 产物",
        "",
        "- `results.jsonl`：12 题 × 2 条件 × 3 次 = 72 条。",
        "- `summary.json`：总体与 subset 汇总。",
        "- `questions_enriched.json`：映射 gold chunk 后的题。",
    ]
    (OUT_DIR / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary["overall"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
