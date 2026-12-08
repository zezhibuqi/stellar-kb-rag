"""共享实验执行器：读取题库、运行检索条件并写入统一 JSONL。"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402
import llm  # noqa: E402
import models  # noqa: E402
import rag  # noqa: E402
from config import Config  # noqa: E402
from experiments.metrics import contains_any, first_relevant_rank, summarize_records  # noqa: E402

CHANNELS = {
    "vector": "vector",
    "bm25": "classic_bm25",
    "keyword": "project_keyword",
    "hybrid": "vector+project_keyword",
}


def load_json(path: str | Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_jsonl(path: str | Path) -> list[dict]:
    rows = []
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def write_jsonl(path: str | Path, records: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_metadata() -> dict:
    """记录可复现性所需的环境、索引与模型信息。"""
    conn = models.get_connection()
    try:
        documents = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        chunks = conn.execute(
            "SELECT COALESCE(SUM(chunk_count), 0) FROM documents"
        ).fetchone()[0]
        keyword_rows = conn.execute("SELECT COUNT(*) FROM chunk_index").fetchone()[0]
        missing_keyword = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE keyword_indexed_at IS NULL"
        ).fetchone()[0]
        app_db_bytes = Path(Config.DATABASE_URL).stat().st_size
    finally:
        models.close_connection()

    provider = llm.get_active_provider()
    chroma_count = chroma_store.get_collection().count()
    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "code_commit": git_commit(),
        "branch": subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "model_id": provider.id,
        "model": provider.model,
        "reranker_model": "BAAI/bge-reranker-v2-m3",
        "temperature": None,
        "documents": documents,
        "chunks": chunks,
        "chroma_collection": chroma_store.COLLECTION_NAME,
        "chroma_count": chroma_count,
        "keyword_rows": keyword_rows,
        "missing_keyword": missing_keyword,
        "database_bytes": app_db_bytes,
        "data_version": (
            f"{documents} docs / {chunks} chunks / keyword {keyword_rows} / "
            f"missing {missing_keyword}"
        ),
    }


def run_condition(
    golden_set: list[dict],
    *,
    experiment: str,
    condition: str,
    rerank: bool = True,
    limit: int | None = None,
    metadata: dict | None = None,
    progress_every: int = 5,
) -> list[dict]:
    """顺序运行一个检索条件；逐题记录 Top-5、Top-30 候选与耗时。"""
    metadata = metadata or collect_metadata()
    rows = golden_set[:limit] if limit else golden_set
    records: list[dict] = []
    for index, item in enumerate(rows, start=1):
        question_id = item.get("id") or f"gs-{index:03d}"
        started = time.perf_counter()
        error = None
        result: dict = {}
        try:
            result = rag.hybrid_retrieve_with_permission(
                item["question"],
                "admin",
                retrieval_mode=condition,
                rerank=rerank,
                include_candidates=True,
            )
        except Exception as exc:  # noqa: BLE001 - 原始结果需保留错误
            error = f"{type(exc).__name__}: {exc}"
        elapsed_ms = (time.perf_counter() - started) * 1000

        returned = result.get("items") or []
        candidates = result.get("candidates") or []
        rank = first_relevant_rank(
            returned,
            item["answer_must_contain"],
            prefer_matched_text=False,
        )
        recall_hit = first_relevant_rank(
            candidates,
            item["answer_must_contain"],
            prefer_matched_text=True,
        ) is not None
        retrieval = result.get("retrieval") or {}

        records.append(
            {
                "experiment": experiment,
                "condition": condition,
                "channel": CHANNELS.get(condition, condition),
                "question_id": question_id,
                "question": item["question"],
                "domain": item.get("domain", "unknown"),
                "source_file": item.get("source_file"),
                "retrieval_mode": condition,
                "rerank": rerank,
                "returned": [_serialize_item(row) for row in returned],
                "candidates": [_serialize_item(row) for row in candidates],
                "hit": rank is not None,
                "first_relevant_rank": rank,
                "reciprocal_rank": (1 / rank) if rank else 0.0,
                "recall_at_30": recall_hit,
                "candidate_counts": retrieval,
                "timings": {"retrieval_ms": elapsed_ms},
                "usage": {},
                "model": metadata["model_id"],
                "temperature": metadata["temperature"],
                "code_commit": metadata["code_commit"],
                "data_version": metadata["data_version"],
                "timestamp": datetime.now().astimezone().isoformat(),
                "error": error,
            }
        )
        if progress_every and (index % progress_every == 0 or index == len(rows)):
            print(
                f"[{experiment}] {condition}: {index}/{len(rows)} "
                f"hit={sum(1 for row in records if row['hit'])} "
                f"error={sum(1 for row in records if row['error'])}",
                flush=True,
            )
        if error:
            raise RuntimeError(
                f"{experiment}/{condition} 在 {question_id} 失败：{error}"
            )
    return records


def summarize(records: list[dict]) -> dict[str, dict]:
    return summarize_records(records)


def legacy_summary(records: list[dict]) -> dict:
    """把 backend/eval.py --out 的逐题结果转成与 harness 对齐的汇总。"""
    valid = [row for row in records if not row.get("error")]
    hits = [1.0 if row.get("hit") else 0.0 for row in valid]
    rr = [float(row.get("reciprocal_rank") or 0.0) for row in valid]
    return {
        "total": len(records),
        "valid": len(valid),
        "errors": len(records) - len(valid),
        "hit_rate": sum(hits) / len(hits) if hits else None,
        "mrr": sum(rr) / len(rr) if rr else None,
    }


def _serialize_item(item: dict) -> dict:
    return {
        "doc_id": item.get("doc_id"),
        "chunk_id": item.get("chunk_id"),
        "filename": item.get("filename"),
        "domain": item.get("domain"),
        "chunk_type": item.get("chunk_type"),
        "start_line": item.get("start_line"),
        "parent_type": item.get("parent_type"),
        "parent_start_line": item.get("parent_start_line"),
        "parent_end_line": item.get("parent_end_line"),
        "matched_text": item.get("matched_text") or item.get("text") or "",
        "text": item.get("text") or item.get("matched_text") or "",
    }
