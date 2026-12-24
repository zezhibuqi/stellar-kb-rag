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
from embeddings import EMBEDDING_MODEL  # noqa: E402
from experiments.metrics import contains_any, first_relevant_rank, summarize_records  # noqa: E402
from reranker import RERANKER_MODEL  # noqa: E402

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


def stratified_limit(golden_set: list[dict], limit: int | None) -> list[dict]:
    """按领域轮转抽样，避免 `[:limit]` 在按领域排序的题库上只取到第一个领域。"""
    indexed = []
    for original_index, item in enumerate(golden_set, start=1):
        enriched = dict(item)
        enriched["_experiment_id"] = item.get("id") or f"gs-{original_index:03d}"
        indexed.append(enriched)
    if not limit or limit >= len(indexed):
        return indexed
    groups: dict[str, list[dict]] = {}
    for item in indexed:
        groups.setdefault(item.get("domain", "unknown"), []).append(item)
    queues = [list(items) for items in groups.values()]
    sampled: list[dict] = []
    while len(sampled) < limit and any(queues):
        for queue in queues:
            if len(sampled) >= limit:
                break
            if queue:
                sampled.append(queue.pop(0))
    return sampled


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
        "llm_called": False,
        "configured_llm_model": provider.id,
        "model_id": None,
        "model": None,
        "embedding_model": EMBEDDING_MODEL,
        "reranker_model": RERANKER_MODEL,
        "temperature": None,
        "rrf_k": Config.AGENT_RRF_K,
        "vector_top_k": Config.AGENT_RETRIEVE_K,
        "keyword_top_k": Config.AGENT_KEYWORD_TOP_K,
        "fusion_top_n": Config.AGENT_FUSION_TOP_N,
        "rerank_top_n": Config.AGENT_RERANK_TOP_N,
        "returned_top_k": Config.AGENT_SEARCH_CANDIDATES,
        "keyword_reserved": Config.AGENT_KEYWORD_RESERVED,
        "chunk_size": Config.MAX_CHUNK_SIZE,
        "chunk_overlap": Config.MAX_CHUNK_OVERLAP,
        "evidence_max_chars": Config.AGENT_EVIDENCE_MAX_CHARS,
        "fused_dedup_key": ["doc_id", "start_line"],
        "returned_dedup_key": [
            "doc_id",
            "parent_start_line",
            "parent_end_line",
            "chunk_id_if_oversized",
        ],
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
    keyword_seat: bool = True,
    seat_strategy: str | None = None,
    limit: int | None = None,
    metadata: dict | None = None,
    progress_every: int = 5,
    stop_on_error: bool = True,
) -> list[dict]:
    """顺序运行一个检索条件；逐题记录显式判分、通道原始行与席位归因。

    单题异常会写入 error 字段并在 stop_on_error=True 时停止当前条件；已经完成的
    记录仍会返回给调用方落盘，不再在 append 后抛异常丢失。
    """
    metadata = metadata or collect_metadata()
    rows = stratified_limit(golden_set, limit)
    records: list[dict] = []
    for index, item in enumerate(rows, start=1):
        question_id = item.get("_experiment_id") or item.get("id") or f"gs-{index:03d}"
        started = time.perf_counter()
        error = None
        result: dict = {}
        try:
            result = rag.hybrid_retrieve_with_permission(
                item["question"],
                "admin",
                retrieval_mode=condition,
                rerank=rerank,
                keyword_seat=keyword_seat,
                seat_strategy=seat_strategy,
                include_candidates=True,
            )
        except Exception as exc:  # noqa: BLE001 - 原始结果需保留错误
            error = f"{type(exc).__name__}: {exc}"
        elapsed_ms = (time.perf_counter() - started) * 1000

        returned = result.get("items") or []
        candidates = result.get("candidates") or []
        raw_channels = result.get("raw_channels") or {}
        seat_info = result.get("seat_info") or {}
        needles = item["answer_must_contain"]
        source_file = item.get("source_file")
        gold_chunks = item.get("gold_chunks") or []
        gold_chunk_ids = {
            (chunk.get("doc_id"), chunk.get("chunk_id"))
            for chunk in gold_chunks
        }

        gold_rank = _rank_by_source_file(returned, source_file)
        gold_chunk_rank = _rank_by_gold_chunk(returned, gold_chunk_ids)
        text_rank = first_relevant_rank(
            returned,
            needles,
            prefer_matched_text=False,
        )
        matched_rank = first_relevant_rank(
            returned,
            needles,
            prefer_matched_text=True,
        )
        candidate_answer_rank = first_relevant_rank(
            candidates,
            needles,
            prefer_matched_text=True,
        )
        candidate_gold_rank = _rank_by_source_file(candidates, source_file)
        candidate_gold_chunk_rank = _rank_by_gold_chunk(
            candidates, gold_chunk_ids
        )
        retrieval = result.get("retrieval") or {}
        compact_candidates = [
            _compact_candidate(
                candidate,
                rank,
                needles=needles,
                source_file=source_file,
                gold_chunk_ids=gold_chunk_ids,
            )
            for rank, candidate in enumerate(candidates, start=1)
        ]
        compact_raw_channels = {
            name: [
                _compact_candidate(
                    row,
                    rank,
                    needles=needles,
                    source_file=source_file,
                    gold_chunk_ids=gold_chunk_ids,
                )
                for rank, row in enumerate(rows_in_channel, start=1)
            ]
            for name, rows_in_channel in raw_channels.items()
        }
        raw_channel_gold_chunks = {}
        for name, rows_in_channel in raw_channels.items():
            raw_rank = _rank_by_gold_chunk(rows_in_channel, gold_chunk_ids)
            raw_channel_gold_chunks[name] = {
                "rank": raw_rank,
                "hit_all": raw_rank is not None,
                "hit_top30": raw_rank is not None and raw_rank <= 30,
            }
        gold_chunk_raw_top30_hit = any(
            value["hit_top30"]
            for value in raw_channel_gold_chunks.values()
        )
        gold_chunk_raw_any_hit = any(
            value["hit_all"]
            for value in raw_channel_gold_chunks.values()
        )
        candidate_counts = {
            **retrieval,
            "raw_vector": len(raw_channels.get("vector") or []),
            "raw_keyword": len(
                raw_channels.get("project_keyword")
                or raw_channels.get("classic_bm25")
                or []
            ),
            "fused_unique": len(candidates),
            "returned": len(returned),
        }
        seat_present = any(bool(row.get("keyword_seat")) for row in returned)
        answer_text_hit = text_rank is not None
        answer_matched_hit = matched_rank is not None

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
                "keyword_seat": keyword_seat,
                "keyword_seat_effective": retrieval.get(
                    "keyword_seat_effective", False
                ),
                "seat_info": seat_info,
                "seat_present": seat_present,
                "returned": [_serialize_item(row) for row in returned],
                "candidates": compact_candidates,
                "raw_channels": compact_raw_channels,
                "candidate_counts": candidate_counts,
                "fused_candidate_count": len(candidates),
                "returned_count": len(returned),
                "gold_file_hit": gold_rank is not None,
                "gold_file_rank": gold_rank,
                "gold_file_rr": _reciprocal(gold_rank),
                "gold_chunk_ids": [
                    {
                        "doc_id": chunk.get("doc_id"),
                        "chunk_id": chunk.get("chunk_id"),
                    }
                    for chunk in gold_chunks
                ],
                "gold_chunk_hit": gold_chunk_rank is not None,
                "gold_chunk_rank": gold_chunk_rank,
                "gold_chunk_rr": _reciprocal(gold_chunk_rank),
                "answer_text_hit": answer_text_hit,
                "answer_text_rank": text_rank,
                "answer_text_rr": _reciprocal(text_rank),
                "answer_matched_hit": answer_matched_hit,
                "answer_matched_rank": matched_rank,
                "answer_matched_rr": _reciprocal(matched_rank),
                "only_expand": answer_text_hit and not answer_matched_hit,
                "answer_in_fused_candidates": candidate_answer_rank is not None,
                "candidate_answer_rank": candidate_answer_rank,
                "gold_file_in_fused_candidates": candidate_gold_rank is not None,
                "candidate_gold_file_rank": candidate_gold_rank,
                "gold_chunk_in_fused_candidates": (
                    candidate_gold_chunk_rank is not None
                ),
                "candidate_gold_chunk_rank": candidate_gold_chunk_rank,
                "gold_chunk_in_raw_channels": raw_channel_gold_chunks,
                "gold_chunk_raw_top30_hit": gold_chunk_raw_top30_hit,
                "gold_chunk_raw_any_hit": gold_chunk_raw_any_hit,
                "dedup_keys": {
                    "fused": "rrf:(doc_id,start_line)",
                    "returned": "evidence_unit_key",
                },
                "timings": {"retrieval_ms": elapsed_ms},
                "usage": {},
                "model": metadata["model_id"],
                "llm_called": metadata["llm_called"],
                "configured_llm_model": metadata["configured_llm_model"],
                "embedding_model": metadata["embedding_model"],
                "reranker_model": metadata["reranker_model"],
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
                f"gold_chunk_hit={sum(1 for row in records if row.get('gold_chunk_hit'))} "
                f"text_hit={sum(1 for row in records if row.get('answer_text_hit'))} "
                f"matched_hit={sum(1 for row in records if row.get('answer_matched_hit'))} "
                f"error={sum(1 for row in records if row['error'])}",
                flush=True,
            )
        if error and stop_on_error:
            break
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
        "matched_term": item.get("matched_term", ""),
        "source_channel": item.get("source_channel", ""),
        "source_channels": item.get("source_channels", []),
        "channel_rank": item.get("channel_rank"),
        "rrf_score": item.get("rrf_score"),
        "rrf_key": item.get("rrf_key"),
        "keyword_seat": bool(item.get("keyword_seat")),
        "keyword_seat_order": item.get("keyword_seat_order"),
    }


def _compact_candidate(
    item: dict,
    rank: int,
    *,
    needles: list[str],
    source_file: str | None,
    gold_chunk_ids: set[tuple] | None = None,
) -> dict:
    """候选的审计快照：保留排序/通道/席位信息与命中布尔值，不重复存全文。"""
    matched_text = item.get("matched_text") or item.get("text") or ""
    return {
        "rank": rank,
        "doc_id": item.get("doc_id"),
        "chunk_id": item.get("chunk_id"),
        "filename": item.get("filename"),
        "domain": item.get("domain"),
        "chunk_type": item.get("chunk_type"),
        "start_line": item.get("start_line"),
        "parent_type": item.get("parent_type"),
        "parent_start_line": item.get("parent_start_line"),
        "parent_end_line": item.get("parent_end_line"),
        "matched_term": item.get("matched_term", ""),
        "source_channel": item.get("source_channel", ""),
        "source_channels": item.get("source_channels", []),
        "channel_rank": item.get("channel_rank"),
        "rrf_score": item.get("rrf_score"),
        "rrf_key": item.get("rrf_key"),
        "keyword_seat": bool(item.get("keyword_seat")),
        "answer_contains": contains_any(matched_text, needles),
        "gold_file_match": bool(
            source_file and item.get("filename") == source_file
        ),
        "gold_chunk_match": (
            item.get("doc_id"),
            item.get("chunk_id"),
        )
        in (gold_chunk_ids or set()),
        "matched_text_preview": matched_text[:200],
    }


def _rank_by_source_file(items: list[dict], source_file: str | None) -> int | None:
    if not source_file:
        return None
    for rank, item in enumerate(items, start=1):
        if item.get("filename") == source_file:
            return rank
    return None


def _rank_by_gold_chunk(
    items: list[dict], gold_chunk_ids: set[tuple]
) -> int | None:
    if not gold_chunk_ids:
        return None
    for rank, item in enumerate(items, start=1):
        key = (item.get("doc_id"), item.get("chunk_id"))
        if key in gold_chunk_ids:
            return rank
    return None


def _reciprocal(rank: int | None) -> float:
    return (1.0 / rank) if rank else 0.0
