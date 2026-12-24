"""构建 E3-B 独立诊断语料库；绝不连接或修改主 enterprise_knowledge。

输出位于 backend/data/e3-b-bridge-v1（ignored）：
- app.db：独立 SQLite + FTS5 关键词索引
- chroma/：独立 collection ``e3_b_bridge_diagnostic_v1``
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
DIAG_ROOT = (BACKEND_DATA / "e3-b-bridge-v1").resolve()
COLLECTION_NAME = "e3_b_bridge_diagnostic_v1"
CORPUS_PATH = PROJECT_ROOT / "docs/experiments/e3-b-bridge/corpus_documents.json"


def _prepare_environment() -> None:
    """在导入 config/models/tasks 前固定独立路径。"""
    if DIAG_ROOT.parent != BACKEND_DATA or DIAG_ROOT.name != "e3-b-bridge-v1":
        raise RuntimeError("诊断根目录解析异常")
    DIAG_ROOT.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_URL"] = str(DIAG_ROOT / "app.db")
    os.environ["CHROMA_PERSIST_DIR"] = str(DIAG_ROOT / "chroma")
    os.environ["JWT_SECRET_KEY"] = "e3-b-diagnostic-only-not-production"


def main() -> None:
    parser = argparse.ArgumentParser(description="构建 E3-B 独立诊断语料库")
    parser.add_argument("--corpus", default=str(CORPUS_PATH))
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args()

    if args.rebuild and DIAG_ROOT.exists():
        resolved = DIAG_ROOT.resolve()
        if resolved != BACKEND_DATA / "e3-b-bridge-v1":
            raise RuntimeError("拒绝清理非诊断目录")
        shutil.rmtree(resolved)

    _prepare_environment()
    sys.path.insert(0, str(BACKEND_DIR))
    import chroma_store
    import tasks
    from config import Config
    from models import (
        close_connection,
        create_document,
        get_connection,
        get_document,
        init_db,
    )

    if Path(Config.DATABASE_URL).resolve() != DIAG_ROOT / "app.db":
        raise RuntimeError("DATABASE_URL 未指向诊断库")
    if Path(Config.CHROMA_PERSIST_DIR).resolve() != DIAG_ROOT / "chroma":
        raise RuntimeError("CHROMA_PERSIST_DIR 未指向诊断库")
    chroma_store.COLLECTION_NAME = COLLECTION_NAME
    chroma_store.reset()
    init_db()

    payload = json.loads(Path(args.corpus).read_text(encoding="utf-8"))
    documents = list(payload["documents"])
    if len(documents) != 18:
        raise RuntimeError(f"基础诊断文档应为 18 篇，实际 {len(documents)}")
    for topic in payload.get("distractor_topics") or []:
        for index in range(1, 5):
            documents.append(
                {
                    "filename": f"{topic['title']}记录{index}.md",
                    "domain": topic["domain"],
                    "content": (
                        f"# {topic['title']}记录 {index}\n\n"
                        f"**调研批次**：2026-D{index}  \n"
                        f"**用途**：{topic['terms']} 前期信息收集\n\n"
                        "## 调研范围\n\n"
                        f"本记录围绕{topic['terms']}整理公开渠道信息、访谈提纲和候选清单。"
                        "所有候选名称均待资格预审后确认，本记录不形成定点或委托结论。\n\n"
                        "## 过程记录\n\n"
                        f"第 {index} 批共收集 {3 + index} 份意向材料，完成 {2 + index} 次答疑。"
                        "评审维度包括交付能力、质量体系和响应机制，具体证据由正式档案另行核验。\n\n"
                        "## 结论状态\n\n"
                        "候选主体、认证编号、产能、人员、时限及许可信息均未在本调研记录中披露，"
                        "不得将本记录作为最终事实依据。"
                    ),
                }
            )

    existing = get_connection().execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if existing:
        raise RuntimeError("诊断库已有文档；重建请加 --rebuild")

    for doc in documents:
        doc_id = create_document(
            doc["filename"],
            doc["domain"],
            source_content=doc["content"],
        )
        tasks.submit_processing(doc_id).result()
        stored = get_document(doc_id)
        if not stored or stored["status"] != "completed":
            raise RuntimeError(f"灌库失败：{doc['filename']} {stored}")
        print(f"[E3-B build] {doc['filename']} doc_id={doc_id} chunks={stored['chunk_count']}")

    conn = get_connection()
    counts = {
        "documents": conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
        "chunks": conn.execute("SELECT COALESCE(SUM(chunk_count),0) FROM documents").fetchone()[0],
        "keyword_rows": conn.execute("SELECT COUNT(*) FROM chunk_index").fetchone()[0],
        "failed": conn.execute("SELECT COUNT(*) FROM documents WHERE status!='completed'").fetchone()[0],
        "chroma": chroma_store.get_collection().count(),
    }
    print(
        json.dumps(
            {
                "collection": COLLECTION_NAME,
                "base_documents": len(payload["documents"]),
                "distractor_documents": len(documents) - len(payload["documents"]),
                **counts,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if counts["failed"] or counts["chunks"] != counts["keyword_rows"] or counts["chunks"] != counts["chroma"]:
        raise RuntimeError("诊断语料库计数不一致")
    close_connection()


if __name__ == "__main__":
    main()
