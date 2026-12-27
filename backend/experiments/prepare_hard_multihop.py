"""把 hard-multihop-v1 的 gold_anchors 映射到独立 collection 的 (doc_id, chunk_id)。"""

from __future__ import annotations

import json
import os
import sys
import unicodedata
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
ROOT = (BACKEND_DIR / "data/hard-multihop-v1").resolve()
COLLECTION_NAME = "hard_multihop_v1"
QUESTIONS = PROJECT_ROOT / "docs/experiments/hard-multihop-v1/questions.json"
OUT = PROJECT_ROOT / "docs/experiments/hard-multihop-v1/questions_enriched.json"

os.environ["DATABASE_URL"] = str(ROOT / "app.db")
os.environ["CHROMA_PERSIST_DIR"] = str(ROOT / "chroma")
os.environ["JWT_SECRET_KEY"] = "hard-multihop-only-not-production"
sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402


def norm(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").lower()
    for token in ("**", "`", " ", "\n", "\t", ","):
        value = value.replace(token, "")
    return value


def main() -> None:
    if Path(os.environ["DATABASE_URL"]).resolve() != ROOT / "app.db":
        raise RuntimeError("未指向 hard-multihop 数据库")
    chroma_store.COLLECTION_NAME = COLLECTION_NAME
    collection = chroma_store.get_collection()
    data = collection.get(include=["documents", "metadatas"])
    rows = [
        {"text": doc or "", "norm": norm(doc or ""), "meta": meta}
        for doc, meta in zip(data["documents"], data["metadatas"])
    ]

    payload = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    questions = payload["questions"]
    counts = Counter(q["type"] for q in questions)
    if counts != {"sequential_dependency": 8, "multi_fact_parallel": 7, "single_hop": 4}:
        raise RuntimeError(f"题型分布应为 8/7/4，实际 {dict(counts)}")

    for question in questions:
        anchors = question.get("gold_anchors") or []
        if not anchors:
            raise RuntimeError(f"{question['id']} 缺 gold_anchors")
        chunks = []
        seen = set()
        for anchor in anchors:
            needle = norm(anchor)
            hits = [row for row in rows if needle and needle in row["norm"]]
            if not hits:
                raise RuntimeError(f"{question['id']} gold_anchor 未命中：{anchor}")
            hits.sort(key=lambda row: len(row["text"]))
            hit = hits[0]
            key = (hit["meta"]["doc_id"], hit["meta"]["chunk_id"])
            if key in seen:
                continue
            seen.add(key)
            chunks.append(
                {
                    "doc_id": key[0],
                    "chunk_id": key[1],
                    "filename": hit["meta"]["filename"],
                    "start_line": hit["meta"].get("start_line"),
                    "anchor": anchor,
                }
            )
        question["gold_chunks"] = chunks
        question["gold_files"] = sorted({c["filename"] for c in chunks})
        print(f"[map] {question['id']} -> {[(c['filename'], c['chunk_id']) for c in chunks]}")

    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"questions": len(questions), "types": dict(counts), "out": str(OUT)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
