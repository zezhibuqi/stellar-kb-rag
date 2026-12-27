"""把 hybrid probe 题的 gold_anchor 映射到主库 (doc_id, chunk_id)。

只读主 collection，不修改索引。
"""

from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
QUESTIONS = PROJECT_ROOT / "docs/experiments/e1-hybrid-probe/questions.json"
OUT = PROJECT_ROOT / "docs/experiments/e1-hybrid-probe/questions_enriched.json"
sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402


def norm(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").lower()
    for token in ("**", "`", " ", "\n", "\t", ","):
        value = value.replace(token, "")
    return value


def main() -> None:
    collection = chroma_store.get_collection()
    data = collection.get(include=["documents", "metadatas"])
    rows = [
        {"text": doc or "", "norm": norm(doc or ""), "meta": meta}
        for doc, meta in zip(data["documents"], data["metadatas"])
    ]
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    if len(questions) != 12:
        raise RuntimeError(f"probe 题数应为 12，实际 {len(questions)}")
    for question in questions:
        needle = norm(question["gold_anchor"])
        hits = [row for row in rows if needle and needle in row["norm"]]
        if not hits:
            raise RuntimeError(f"{question['id']} gold_anchor 未命中：{question['gold_anchor']}")
        hits.sort(key=lambda row: len(row["text"]))
        hit = hits[0]
        key = (hit["meta"]["doc_id"], hit["meta"]["chunk_id"])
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
    print(json.dumps({"questions": len(questions), "out": str(OUT)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
