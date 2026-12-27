"""构建 combined-e2-v1 独立语料库：主库 22 篇 + 归一化扩展 12 篇。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
BACKEND_DATA = (BACKEND_DIR / "data").resolve()
ROOT = (BACKEND_DATA / "combined-e2-v1").resolve()
COLLECTION = "combined_e2_v1"
EXTRA_DIR = PROJECT_ROOT / "docs/experiments/combined-e2-v1/corpus"
OUT = PROJECT_ROOT / "docs/experiments/combined-e2-v1"
DOMAIN_BY_PREFIX = {
    "01": "product", "02": "aftersale", "03": "common", "05": "common",
    "06": "product", "07": "aftersale", "08": "common", "10": "common",
    "11": "common", "12": "finance",
}


def _prepare_environment() -> None:
    if ROOT.parent != BACKEND_DATA or ROOT.name != "combined-e2-v1":
        raise RuntimeError("combined-e2 根目录解析异常")
    ROOT.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_URL"] = str(ROOT / "app.db")
    os.environ["CHROMA_PERSIST_DIR"] = str(ROOT / "chroma")
    os.environ["JWT_SECRET_KEY"] = "combined-e2-only-not-production"


def main() -> None:
    parser = argparse.ArgumentParser(description="构建 combined-e2-v1 独立语料库")
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args()
    if args.rebuild and ROOT.exists():
        resolved = ROOT.resolve()
        if resolved != BACKEND_DATA / "combined-e2-v1":
            raise RuntimeError("拒绝清理非 combined-e2 目录")
        shutil.rmtree(resolved)
    _prepare_environment()
    sys.path.insert(0, str(BACKEND_DIR))
    import chroma_store
    import tasks
    from config import Config
    from models import close_connection, create_document, get_connection, get_document, init_db

    if Path(Config.DATABASE_URL).resolve() != ROOT / "app.db":
        raise RuntimeError("DATABASE_URL 未指向 combined-e2 库")
    if Path(Config.CHROMA_PERSIST_DIR).resolve() != ROOT / "chroma":
        raise RuntimeError("CHROMA_PERSIST_DIR 未指向 combined-e2 库")
    chroma_store.COLLECTION_NAME = COLLECTION
    chroma_store.reset()
    init_db()

    docs = []
    for path in sorted((BACKEND_DIR / "markdown_src").glob("*/*.md")):
        docs.append((path.name, path.parent.name, path.read_text(encoding="utf-8"), "main"))
    for path in sorted(EXTRA_DIR.glob("*.md")):
        docs.append((path.name, DOMAIN_BY_PREFIX[path.name[:2]], path.read_text(encoding="utf-8"), "extra"))
    if len(docs) != 34:
        raise RuntimeError(f"combined-e2 文档应为 34，实际 {len(docs)}")
    conn = get_connection()
    existing = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    close_connection()
    if existing:
        raise RuntimeError("combined-e2 库已有文档；重建请加 --rebuild")

    manifest = []
    for filename, domain, content, source in docs:
        doc_id = create_document(filename, domain, source_content=content)
        tasks.submit_processing(doc_id).result()
        stored = get_document(doc_id)
        if not stored or stored["status"] != "completed":
            raise RuntimeError(f"灌库失败：{filename} {stored}")
        manifest.append({"doc_id": doc_id, "filename": filename, "domain": domain, "source": source, "chunks": stored["chunk_count"]})
        print(f"[combined-e2] {source} {filename} doc_id={doc_id} chunks={stored['chunk_count']}")
    conn = get_connection()
    counts = {
        "documents": conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
        "chunks": conn.execute("SELECT COALESCE(SUM(chunk_count),0) FROM documents").fetchone()[0],
        "keyword_rows": conn.execute("SELECT COUNT(*) FROM chunk_index").fetchone()[0],
        "failed": conn.execute("SELECT COUNT(*) FROM documents WHERE status!='completed'").fetchone()[0],
        "chroma": chroma_store.get_collection().count(),
    }
    close_connection()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "build.json").write_text(
        json.dumps({"collection": COLLECTION, "root": str(ROOT), "documents": manifest, **counts}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"collection": COLLECTION, "main": 22, "extra": 12, **counts}, ensure_ascii=False, indent=2))
    if counts["failed"] or counts["chunks"] != counts["keyword_rows"] or counts["chunks"] != counts["chroma"]:
        raise RuntimeError("combined-e2 计数不一致")


if __name__ == "__main__":
    main()
