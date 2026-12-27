"""hard-multihop-v1 的 dev 审计：首轮目标泄漏 + 规划依赖产出。

只读 backend/data/hard-multihop-v1；不修改主 Chroma。
"""

from __future__ import annotations

import json
import os
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
ROOT = (BACKEND_DIR / "data/hard-multihop-v1").resolve()
COLLECTION_NAME = "hard_multihop_v1"
QUESTIONS = PROJECT_ROOT / "docs/experiments/hard-multihop-v1/questions_enriched.json"
OUT_DIR = PROJECT_ROOT / "docs/experiments/hard-multihop-v1/dev"
REPEATS = 3

os.environ["DATABASE_URL"] = str(ROOT / "app.db")
os.environ["CHROMA_PERSIST_DIR"] = str(ROOT / "chroma")
os.environ["JWT_SECRET_KEY"] = "hard-multihop-only-not-production"
sys.path.insert(0, str(BACKEND_DIR))

import agent_tools  # noqa: E402
import chroma_store  # noqa: E402
import orchestrator  # noqa: E402
from config import Config  # noqa: E402


def norm(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").lower()
    for token in ("**", "`", " ", "\n", "\t", ","):
        value = value.replace(token, "")
    return value


def dependency(plan: dict) -> list[dict]:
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
    return found


def main() -> None:
    chroma_store.COLLECTION_NAME = COLLECTION_NAME
    chroma_store.reset()
    payload = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    questions = payload["questions"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    search = agent_tools.build_knowledge_search("admin", k=Config.AGENT_RETRIEVE_K, seat_strategy="off")

    audits = []
    plans = []
    for q in questions:
        if q["type"] != "sequential_dependency":
            continue
        result = search(q["first_hop_query"])
        items = result.get("items") or []
        text = "\n".join(f"{x.get('matched_text','')}\n{x.get('text','')}" for x in items)
        target_doc = q["target_document"]
        target_chunks = {c["chunk_id"] for c in q["gold_chunks"] if c["filename"] == target_doc}
        target_ranks = [
            rank
            for rank, item in enumerate(items, start=1)
            if item.get("filename") == target_doc and item.get("chunk_id") in target_chunks
        ]
        intermediate_visible = norm(q.get("expected_intermediate", "")) in norm(text)
        leak = bool(target_ranks) and all(norm(n) in norm(text) for n in q.get("required_all") or [])
        audits.append(
            {
                "question_id": q["id"],
                "first_hop_query": q["first_hop_query"],
                "expected_intermediate": q.get("expected_intermediate"),
                "intermediate_visible": intermediate_visible,
                "target_document": target_doc,
                "target_doc_ranks": target_ranks,
                "first_round_target_leak": leak,
                "top5": [
                    {
                        "rank": rank,
                        "filename": item.get("filename"),
                        "chunk_id": item.get("chunk_id"),
                    }
                    for rank, item in enumerate(items, start=1)
                ],
            }
        )
        for repeat in range(1, REPEATS + 1):
            plan = orchestrator.plan_question(q["question"], None)
            deps = dependency(plan)
            plans.append(
                {
                    "question_id": q["id"],
                    "repeat": repeat,
                    "timestamp": datetime.now().astimezone().isoformat(),
                    "plan": plan,
                    "dependencies": deps,
                    "produces_dependency": bool(deps) and all(d["has_placeholder"] for d in deps),
                }
            )
            print(
                f"[audit] {q['id']} r{repeat} intermediate={intermediate_visible} "
                f"target_ranks={target_ranks} leak={leak} "
                f"dep={plans[-1]['produces_dependency']}",
                flush=True,
            )

    (OUT_DIR / "leak_audit.jsonl").write_text(
        "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in audits), encoding="utf-8"
    )
    (OUT_DIR / "planning_runs.jsonl").write_text(
        "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in plans), encoding="utf-8"
    )
    by_question: dict[str, list[bool]] = {}
    for item in plans:
        by_question.setdefault(item["question_id"], []).append(item["produces_dependency"])
    stable = [qid for qid, values in by_question.items() if len(values) == REPEATS and all(values)]
    summary = {
        "version": "hard-multihop-v1-dev",
        "sequential": len(audits),
        "intermediate_visible": sum(a["intermediate_visible"] for a in audits),
        "first_round_leak": sum(a["first_round_target_leak"] for a in audits),
        "planning_runs": len(plans),
        "stable_dependency_count": len(stable),
        "stable_dependency_ids": stable,
        "questions": [a["question_id"] for a in audits],
    }
    (OUT_DIR / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
