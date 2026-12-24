"""E3-B dev 准入：逐题真实规划 3 次 + 第一轮目标泄漏实测。

只在独立 backend/data/e3-b-bridge-v1 上运行；不读取或修改主 Chroma。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
DIAG_ROOT = (BACKEND_DIR / "data/e3-b-bridge-v1").resolve()
DIAG_DB = DIAG_ROOT / "app.db"
DIAG_CHROMA = DIAG_ROOT / "chroma"
COLLECTION_NAME = "e3_b_bridge_diagnostic_v1"

# 必须在导入 config/models/chroma_store 前设置。
os.environ["DATABASE_URL"] = str(DIAG_DB)
os.environ["CHROMA_PERSIST_DIR"] = str(DIAG_CHROMA)
os.environ["JWT_SECRET_KEY"] = "e3-b-diagnostic-only-not-production"
sys.path.insert(0, str(BACKEND_DIR))

import agent_tools  # noqa: E402
import chroma_store  # noqa: E402
import models  # noqa: E402
import orchestrator  # noqa: E402
from config import Config  # noqa: E402

QUESTIONS_PATH = PROJECT_ROOT / "docs/experiments/e3-b-bridge/questions.json"
CORPUS_PATH = PROJECT_ROOT / "docs/experiments/e3-b-bridge/corpus_documents.json"
OUT_DIR = PROJECT_ROOT / "docs/experiments/e3-b-bridge/dev"
REPEATS = 3


def _norm(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").lower()
    value = value.replace("**", "").replace("`", "")
    value = value.replace(" ", "").replace("\n", "").replace("\t", "")
    value = value.replace(",", "")
    return value


def _dependency(plan: dict) -> tuple[bool, list[dict]]:
    found = []
    for item in plan.get("sub_questions") or []:
        dep = item.get("depends_on")
        if dep is not None:
            query = item.get("query") or ""
            found.append(
                {
                    "id": item.get("id"),
                    "depends_on": dep,
                    "query": query,
                    "has_placeholder": f"{{{dep}}}" in query,
                }
            )
    return bool(found) and all(x["has_placeholder"] for x in found), found


def _leak_audit(question: dict, plan: dict, filename_to_id: dict, search) -> dict:
    immediate = [
        item for item in plan.get("sub_questions") or []
        if item.get("depends_on") is None
    ]
    items = []
    for sub in immediate:
        result = search(sub["query"])
        for rank, item in enumerate(result.get("items") or [], start=1):
            items.append({"rank": rank, "sub_id": sub["id"], **item})
        if not result.get("items"):
            # 仍记录空结果，便于审计规划出的第一跳是否可执行。
            items.append({"rank": None, "sub_id": sub["id"], "query": sub["query"], "filename": None})
    text = "\n".join(
        f"{item.get('matched_text', '')}\n{item.get('text', '')}" for item in items
    )
    needles = question.get("required_all") or []
    target_id = filename_to_id.get(question.get("target_document"))
    target_text = "\n".join(
        f"{item.get('matched_text', '')}\n{item.get('text', '')}"
        for item in items
        if item.get("doc_id") == target_id and target_id is not None
    )
    leak = (
        bool(target_text)
        and bool(needles)
        and all(_norm(n) in _norm(target_text) for n in needles)
    )
    target_hits = [
        item.get("rank")
        for item in items
        if item.get("doc_id") == target_id and item.get("doc_id") is not None
    ]
    return {
        "question_id": question["id"],
        "immediate_queries": [item["query"] for item in immediate],
        "expected_intermediate": question.get("expected_intermediate"),
        "intermediate_visible": _norm(question.get("expected_intermediate", ""))
        in _norm(text),
        "target_document": question.get("target_document"),
        "target_doc_ranks": target_hits,
        "first_round_target_leak": leak,
        "top5": [
            {
                "rank": item.get("rank"),
                "sub_id": item.get("sub_id"),
                "doc_id": item.get("doc_id"),
                "chunk_id": item.get("chunk_id"),
                "filename": item.get("filename"),
            }
            for item in items[:5]
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="E3-B dev 准入审计")
    parser.add_argument("--reuse-plans", action="store_true")
    args = parser.parse_args()
    if Path(Config.DATABASE_URL).resolve() != DIAG_DB:
        raise RuntimeError("未指向 E3-B 诊断数据库")
    if Path(Config.CHROMA_PERSIST_DIR).resolve() != DIAG_CHROMA:
        raise RuntimeError("未指向 E3-B 诊断 Chroma")
    chroma_store.COLLECTION_NAME = COLLECTION_NAME
    chroma_store.reset()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))["questions"]
    if Counter(q["type"] for q in questions) != {
        "sequential_dependency": 14,
        "multi_fact_parallel": 12,
        "single_hop": 10,
    }:
        raise RuntimeError("E3-B 问题分布不是 14/12/10")

    planning_path = OUT_DIR / "planning_runs.jsonl"
    if args.reuse_plans and planning_path.exists():
        runs = [
            json.loads(line)
            for line in planning_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        print(f"[E3-B dev] reused {len(runs)} planning runs", flush=True)
    else:
        runs = []
        for q in questions:
            for repeat in range(1, REPEATS + 1):
                started = time.perf_counter()
                plan = orchestrator.plan_question(q["question"], None)
                elapsed = (time.perf_counter() - started) * 1000
                produces, dependencies = _dependency(plan)
                record = {
                    "question_id": q["id"],
                    "type": q["type"],
                    "repeat": repeat,
                    "timestamp": datetime.now().astimezone().isoformat(),
                    "elapsed_ms": round(elapsed, 1),
                    "plan": plan,
                    "produces_dependency": produces,
                    "dependencies": dependencies,
                }
                runs.append(record)
                print(
                    f"[E3-B dev] {q['id']} r{repeat}: "
                    f"decomp={plan.get('needs_decomposition')} dep={produces} "
                    f"subs={len(plan.get('sub_questions') or [])} "
                    f"fallback={plan.get('fallback')}",
                    flush=True,
                )
        planning_path.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in runs),
            encoding="utf-8",
        )

    # 用每题第一次真实 plan 的 immediate 查询做独立首轮 Top-5 泄漏审计。
    conn = models.get_connection()
    try:
        filename_to_id = {
            row["filename"]: row["id"]
            for row in conn.execute("SELECT id, filename FROM documents")
        }
    finally:
        models.close_connection()
    search_tool = agent_tools.build_knowledge_search(
        "admin", k=Config.AGENT_RETRIEVE_K, seat_strategy="off"
    )
    audits = []
    for q in questions:
        if q["type"] != "sequential_dependency":
            continue
        canonical = next(
            r for r in runs if r["question_id"] == q["id"] and r["repeat"] == 1
        )
        audit = _leak_audit(q, canonical["plan"], filename_to_id, search_tool)
        audits.append(audit)
        print(
            f"[E3-B leak] {q['id']}: leak={audit['first_round_target_leak']} "
            f"intermediate_visible={audit['intermediate_visible']} "
            f"target_ranks={audit['target_doc_ranks']}",
            flush=True,
        )
        time.sleep(0.8)
    (OUT_DIR / "leak_audit.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in audits),
        encoding="utf-8",
    )

    by_id = {q["id"]: q for q in questions}
    per_question = {}
    for qid, q in by_id.items():
        own = [r for r in runs if r["question_id"] == qid]
        if q["type"] == "sequential_dependency":
            per_question[qid] = {
                "type": q["type"],
                "dependency_runs": sum(r["produces_dependency"] for r in own),
                "stable_dependency": all(r["produces_dependency"] for r in own),
            }
        elif q["type"] == "multi_fact_parallel":
            per_question[qid] = {
                "type": q["type"],
                "dependency_runs": sum(r["produces_dependency"] for r in own),
                "misbuilt_dependency": any(r["produces_dependency"] for r in own),
            }
        else:
            per_question[qid] = {
                "type": q["type"],
                "single_hop_plan_runs": sum(
                    not r["plan"].get("needs_decomposition") for r in own
                ),
                "always_single_hop_plan": all(
                    not r["plan"].get("needs_decomposition") for r in own
                ),
            }
    stable_seq = [
        qid for qid, x in per_question.items()
        if x["type"] == "sequential_dependency" and x["stable_dependency"]
    ]
    misbuilt_parallel = [
        qid for qid, x in per_question.items()
        if x["type"] == "multi_fact_parallel" and x["misbuilt_dependency"]
    ]
    non_single = [
        qid for qid, x in per_question.items()
        if x["type"] == "single_hop" and not x["always_single_hop_plan"]
    ]
    leaked = [a["question_id"] for a in audits if a["first_round_target_leak"]]
    intermediate_missing = [
        a["question_id"] for a in audits if not a["intermediate_visible"]
    ]
    summary = {
        "version": "e3-b-bridge-dev-gate-v1",
        "questions": dict(Counter(q["type"] for q in questions)),
        "planning_runs": len(runs),
        "stable_sequential_dependency_ids": stable_seq,
        "stable_sequential_count": len(stable_seq),
        "misbuilt_parallel_ids": misbuilt_parallel,
        "misbuilt_parallel_count": len(misbuilt_parallel),
        "single_hop_non_shortcut_ids": non_single,
        "single_hop_non_shortcut_count": len(non_single),
        "first_round_leak_ids": leaked,
        "first_round_leak_count": len(leaked),
        "intermediate_missing_ids": intermediate_missing,
        "intermediate_missing_count": len(intermediate_missing),
        "per_question": per_question,
        "gates": {
            "sequential_at_least_10": len(stable_seq) >= 10,
            "parallel_misbuild_at_most_1": len(misbuilt_parallel) <= 1,
            "single_hop_all_direct": len(non_single) == 0,
            "target_leak_zero": len(leaked) == 0,
            "intermediate_visible_all": len(intermediate_missing) == 0,
        },
    }
    summary["passed"] = all(summary["gates"].values())
    (OUT_DIR / "dev_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
