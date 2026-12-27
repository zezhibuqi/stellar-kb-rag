"""构建 E1 精确匹配 pilot2 独立语料库。

只写 backend/data/e1-exact-pilot2-v1，不连接主 enterprise_knowledge。
"""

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
PILOT_ROOT = (BACKEND_DATA / "e1-exact-pilot2-v1").resolve()
COLLECTION_NAME = "e1_exact_pilot2_v1"
CORPUS_DIR = PROJECT_ROOT / "docs/experiments/e1-exact-pilot2/corpus"
OUT_DIR = PROJECT_ROOT / "docs/experiments/e1-exact-pilot2"
DOMAIN_BY_PREFIX = {
    "01": "product",
    "02": "aftersale",
    "03": "common",
    "04": "regulation",
    "05": "common",
    "06": "product",
    "07": "aftersale",
    "08": "common",
    "09": "regulation",
    "10": "common",
    "11": "common",
    "12": "finance",
}


def _prepare_environment() -> None:
    if PILOT_ROOT.parent != BACKEND_DATA or PILOT_ROOT.name != "e1-exact-pilot2-v1":
        raise RuntimeError("pilot2 根目录解析异常")
    PILOT_ROOT.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_URL"] = str(PILOT_ROOT / "app.db")
    os.environ["CHROMA_PERSIST_DIR"] = str(PILOT_ROOT / "chroma")
    os.environ["JWT_SECRET_KEY"] = "e1-exact-pilot2-only-not-production"


def main() -> None:
    parser = argparse.ArgumentParser(description="构建 E1 精确匹配 pilot 语料库")
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args()

    if args.rebuild and PILOT_ROOT.exists():
        resolved = PILOT_ROOT.resolve()
        if resolved != BACKEND_DATA / "e1-exact-pilot2-v1":
            raise RuntimeError("拒绝清理非 pilot2 目录")
        shutil.rmtree(resolved)

    _prepare_environment()
    sys.path.insert(0, str(BACKEND_DIR))
    import chroma_store
    import tasks
    from config import Config
    from models import close_connection, create_document, get_connection, get_document, init_db

    if Path(Config.DATABASE_URL).resolve() != PILOT_ROOT / "app.db":
        raise RuntimeError("DATABASE_URL 未指向 pilot 库")
    if Path(Config.CHROMA_PERSIST_DIR).resolve() != PILOT_ROOT / "chroma":
        raise RuntimeError("CHROMA_PERSIST_DIR 未指向 pilot 库")
    chroma_store.COLLECTION_NAME = COLLECTION_NAME
    chroma_store.reset()
    init_db()

    docs = sorted(CORPUS_DIR.glob("*.md"))
    if len(docs) != 13:
        raise RuntimeError(f"pilot2 语料应为 13 篇，实际 {len(docs)}")
    existing = get_connection().execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if existing:
        raise RuntimeError("pilot 库已有文档；重建请加 --rebuild")

    manifest = []
    for path in docs:
        prefix = path.name[:2]
        domain = DOMAIN_BY_PREFIX.get(prefix)
        if domain is None:
            raise RuntimeError(f"未配置领域：{path.name}")
        doc_id = create_document(path.name, domain, source_content=path.read_text(encoding="utf-8"))
        tasks.submit_processing(doc_id).result()
        stored = get_document(doc_id)
        if not stored or stored["status"] != "completed":
            raise RuntimeError(f"灌库失败：{path.name} {stored}")
        manifest.append(
            {
                "doc_id": doc_id,
                "filename": path.name,
                "domain": domain,
                "chunks": stored["chunk_count"],
            }
        )
        print(f"[E1-EXACT build] {path.name} doc_id={doc_id} chunks={stored['chunk_count']}")

    conn = get_connection()
    counts = {
        "documents": conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
        "chunks": conn.execute("SELECT COALESCE(SUM(chunk_count),0) FROM documents").fetchone()[0],
        "keyword_rows": conn.execute("SELECT COUNT(*) FROM chunk_index").fetchone()[0],
        "failed": conn.execute("SELECT COUNT(*) FROM documents WHERE status!='completed'").fetchone()[0],
        "chroma": chroma_store.get_collection().count(),
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "build.json").write_text(
        json.dumps(
            {
                "collection": COLLECTION_NAME,
                "root": str(PILOT_ROOT),
                "documents": manifest,
                **counts,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"collection": COLLECTION_NAME, **counts}, ensure_ascii=False, indent=2))
    if counts["failed"] or counts["chunks"] != counts["keyword_rows"] or counts["chunks"] != counts["chroma"]:
        raise RuntimeError("pilot 语料库计数不一致")
    close_connection()


if __name__ == "__main__":
    main()
