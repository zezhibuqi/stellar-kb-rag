"""把 pilot 题的 gold_anchor 映射到独立 pilot collection 的 (doc_id, chunk_id)。"""

from __future__ import annotations

import json
import os
import sys
import unicodedata
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
PILOT_ROOT = (BACKEND_DIR / "data/e1-exact-pilot2-v1").resolve()
COLLECTION_NAME = "e1_exact_pilot2_v1"
QUESTIONS = PROJECT_ROOT / "docs/experiments/e1-exact-pilot2/questions.json"
OUT = PROJECT_ROOT / "docs/experiments/e1-exact-pilot2/questions_enriched.json"

os.environ["DATABASE_URL"] = str(PILOT_ROOT / "app.db")
os.environ["CHROMA_PERSIST_DIR"] = str(PILOT_ROOT / "chroma")
os.environ["JWT_SECRET_KEY"] = "e1-exact-pilot2-only-not-production"
sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402


def norm(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").lower()
    for token in ("**", "`", " ", "\n", "\t", ","):
        value = value.replace(token, "")
    return value


def main() -> None:
    if Path(os.environ["DATABASE_URL"]).resolve() != PILOT_ROOT / "app.db":
        raise RuntimeError("未指向 pilot 数据库")
    chroma_store.COLLECTION_NAME = COLLECTION_NAME
    collection = chroma_store.get_collection()
    data = collection.get(include=["documents", "metadatas"])
    rows = []
    for doc, meta in zip(data["documents"], data["metadatas"]):
        rows.append({"text": doc or "", "norm": norm(doc or ""), "meta": meta})

    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    if len(questions) != 26:
        raise RuntimeError(f"pilot 题数应为 26，实际 {len(questions)}")
    seen = set()
    for question in questions:
        anchor = question.get("gold_anchor")
        if not anchor:
            raise RuntimeError(f"{question['id']} 缺 gold_anchor")
        needle = norm(anchor)
        hits = [row for row in rows if needle and needle in row["norm"]]
        if not hits:
            raise RuntimeError(f"{question['id']} 的 gold_anchor 未命中任何 chunk：{anchor}")
        hits.sort(key=lambda row: len(row["text"]))
        hit = hits[0]
        key = (hit["meta"]["doc_id"], hit["meta"]["chunk_id"])
        if key in seen:
            # 同 chunk 多题是允许的；这里只记录，不报错。
            pass
        seen.add(key)
        question["gold_chunks"] = [{"doc_id": key[0], "chunk_id": key[1]}]
        question["source_file"] = hit["meta"]["filename"]
        question["gold_files"] = [hit["meta"]["filename"]]
        question["gold_anchor_chunk"] = {
            "filename": hit["meta"]["filename"],
            "start_line": hit["meta"].get("start_line"),
            "chunk_type": hit["meta"].get("chunk_type"),
            "candidates": len(hits),
        }
        print(f"[map] {question['id']} -> {hit['meta']['filename']} ({key[0]},{key[1]}) candidates={len(hits)}")

    OUT.write_text(json.dumps(questions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    exact = sum(1 for q in questions if q.get("subset") == "exact")
    semantic = sum(1 for q in questions if q.get("subset") == "semantic")
    print(json.dumps({"questions": len(questions), "exact": exact, "semantic": semantic, "out": str(OUT)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
