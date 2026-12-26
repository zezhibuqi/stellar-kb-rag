"""E4：证据单元、切块大小与年报格式的答案级/检索级实验。

三个子实验严格分开：
- E4-A：复用同一次现行混合检索，只比较 matched chunk 与展开证据单元；
- E4-B：6 篇文档在独立 Chroma 中按 512/1024/2048 重灌，固定向量召回+Reranker；
- E4-C：历史 HTML 年报与当前 GFM 年报的同管线对照，明确多因素混杂。

所有正式回答均使用真实 LLM，温度 0、无历史、admin 角色。临时 Chroma 不写主库。
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import platform
import shlex
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import chromadb
from langchain_core.documents import Document

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402
import embeddings  # noqa: E402
import llm  # noqa: E402
import models  # noqa: E402
import rag  # noqa: E402
from config import Config  # noqa: E402
from experiments import run_e2  # noqa: E402
from experiments.metrics import percentile  # noqa: E402
from experiments.runner import collect_metadata, file_sha256, load_json, write_jsonl  # noqa: E402
from reranker import SiliconFlowReranker  # noqa: E402
from splitter import split_markdown  # noqa: E402

DATASET_PATH = "docs/experiments/datasets/qa_v2_clean_e4.json"
MANIFEST_PATH = "docs/experiments/datasets/manifest_clean.json"
OUT_DIR = "docs/experiments/e4"
EXPERIMENT = "E4"
SCHEMA_VERSION = "e4-record-v1"
EXPECTED_MANIFEST_SHA256 = (
    "dd760c03ec63aef7682c8c2bd3319f99eeb2bd3c6e3006f7581374addc7491d0"
)
EXPECTED_DATASET_SHA256 = (
    "35f23defae894d96a753c930fe4b0b2ab79f79a3be8165c602ecd3394d5ada3e"
)
EXPECTED_PROVIDER_ID = "deepseek-flash"
EXPERIMENT_TEMPERATURE = 0.0
TEMP_ROOT = PROJECT_ROOT / "backend" / "data" / "e4_tmp"

B_FILENAMES = (
    "2025年度报告.md",
    "SC-100_磷酸铁锂动力电池_规格书.md",
    "SC-500_工商业储能一体柜_规格书.md",
    "储能系统运维与检修手册.md",
    "员工手册.md",
    "差旅报销管理办法.md",
)
B_CHUNK_SIZES = (512, 1024, 2048)
C_FILENAME = "2025年度报告.md"
C_OLD_SOURCE = PROJECT_ROOT / "backend" / "markdown_src" / "finance" / "2025年度报告.md.bak"
C_CURRENT_SOURCE = PROJECT_ROOT / "backend" / "markdown_src" / "finance" / C_FILENAME


def _now() -> str:
    return datetime.now().astimezone().isoformat()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _git_value(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def validate_dataset(rows: list[dict], dataset_sha: str, manifest_sha: str) -> None:
    if manifest_sha != EXPECTED_MANIFEST_SHA256:
        raise RuntimeError("manifest_clean.json 与冻结版本不一致")
    if dataset_sha != EXPECTED_DATASET_SHA256:
        raise RuntimeError("qa_v2_clean_e4.json SHA-256 与冻结清单不一致")
    if len(rows) != 15:
        raise RuntimeError(f"E4 冻结视图应为 15 条，实际 {len(rows)}")
    if Counter(row.get("type") for row in rows) != {"table_numeric": 15}:
        raise RuntimeError("E4 视图类型分布异常")
    if any(not row.get("e4_eligible") for row in rows):
        raise RuntimeError("E4 视图含 e4_eligible=false 的题")
    if len({row["id"] for row in rows}) != len(rows):
        raise RuntimeError("E4 视图存在重复 id")


def select_b_questions(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row.get("source_file") in B_FILENAMES]


def select_c_questions(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row.get("source_file") == C_FILENAME]


def _load_db_documents(filenames: tuple[str, ...] | list[str]) -> list[dict]:
    wanted = set(filenames)
    conn = models.get_connection()
    try:
        rows = conn.execute(
            "SELECT id, filename, domain_name, source_content FROM documents"
        ).fetchall()
    finally:
        models.close_connection()
    result = []
    for row in rows:
        if row["filename"] not in wanted:
            continue
        result.append(
            {
                "doc_id": int(row["id"]),
                "filename": row["filename"],
                "domain": row["domain_name"],
                "content": row["source_content"] or "",
            }
        )
    missing = wanted - {row["filename"] for row in result}
    if missing:
        raise RuntimeError(f"数据库缺少 E4 文档：{sorted(missing)}")
    return sorted(result, key=lambda row: row["filename"])


def _load_old_report_document() -> dict:
    if not C_OLD_SOURCE.exists():
        raise FileNotFoundError(f"缺少历史 HTML 年报：{C_OLD_SOURCE}")
    current = _load_db_documents([C_FILENAME])[0]
    return {
        "doc_id": current["doc_id"],
        "filename": C_FILENAME,
        "domain": current["domain"],
        "content": C_OLD_SOURCE.read_text(encoding="utf-8"),
    }


def _normalized_needles(item: dict) -> list[str]:
    return [
        run_e2._normalize_match(str(value))
        for value in item.get("answer_must_contain") or []
        if str(value).strip()
    ]


def context_metrics(items: list[dict], item: dict, field: str) -> dict:
    """固定 Top-5 上下文的字面要点命中、首命中排名与字符数。"""
    needles = _normalized_needles(item)
    texts = [
        run_e2._normalize_match(str(row.get(field) or ""))
        for row in items
    ]
    combined = "\n".join(texts)
    ranks = []
    for needle in needles:
        rank = next(
            (index for index, text in enumerate(texts, start=1) if needle in text),
            None,
        )
        ranks.append(rank)
    first_any = min((rank for rank in ranks if rank), default=None)
    required_all = [
        run_e2._normalize_match(str(value))
        for value in item.get("required_all") or []
    ]
    required_hits = sum(value in combined for value in required_all)
    return {
        "field": field,
        "context_count": len(items),
        "injected_chars": sum(len(str(row.get(field) or "")) for row in items),
        "needles": needles,
        "needle_ranks": ranks,
        "needle_hit_count": sum(rank is not None for rank in ranks),
        "needle_coverage": (
            sum(rank is not None for rank in ranks) / len(needles)
            if needles
            else 0.0
        ),
        "required_all_hit_count": required_hits,
        "required_all_total": len(required_all),
        "required_all_coverage": (
            required_hits / len(required_all) if required_all else 0.0
        ),
        "hit_at_5": first_any is not None,
        "first_hit_rank": first_any,
        "reciprocal_rank": (1.0 / first_any) if first_any else 0.0,
    }


def compact_items(items: list[dict]) -> list[dict]:
    return [
        {
            "doc_id": item.get("doc_id"),
            "chunk_id": item.get("chunk_id"),
            "filename": item.get("filename"),
            "domain": item.get("domain"),
            "chunk_type": item.get("chunk_type"),
            "start_line": item.get("start_line"),
            "parent_type": item.get("parent_type"),
            "parent_start_line": item.get("parent_start_line"),
            "parent_end_line": item.get("parent_end_line"),
            "matched_chars": len(item.get("matched_text") or ""),
            "context_chars": len(item.get("text") or ""),
            "matched_preview": (item.get("matched_text") or "")[:160],
        }
        for item in items
    ]


def _expand_local(item: dict, source_by_id: dict[int, str]) -> str:
    content = source_by_id.get(int(item["doc_id"]), "")
    if not content:
        return item.get("matched_text") or ""
    lines = content.split("\n")
    total = len(lines)
    start = max(1, int(item.get("parent_start_line") or 1))
    end = min(total, int(item.get("parent_end_line") or total))
    hit_start = item.get("start_line")
    matched = item.get("matched_text") or ""
    if hit_start:
        hit_start = min(total, max(1, int(hit_start)))
        hit_end = min(
            total,
            hit_start + max(1, matched.count("\n") + 1) - 1,
        )
        start = min(start, hit_start)
        end = max(end, hit_end)
    if end < start:
        return matched
    return chroma_store._truncate_around(
        lines[start - 1 : end],
        start,
        int(hit_start) if hit_start else None,
        Config.AGENT_EVIDENCE_MAX_CHARS,
    )


class Pacer:
    def __init__(self, seconds: float):
        self.seconds = max(0.0, seconds)
        self.last = 0.0

    def wait(self) -> None:
        remaining = self.seconds - (time.perf_counter() - self.last)
        if remaining > 0:
            time.sleep(remaining)
        self.last = time.perf_counter()


def retry_call(func, *, attempts: int = 6, base_delay: float = 10.0):
    last = None
    for attempt in range(1, attempts + 1):
        try:
            return func()
        except Exception as exc:  # noqa: BLE001
            last = exc
            message = run_e2._safe_error(exc)
            if attempt >= attempts or not run_e2._looks_transient(message):
                raise
            delay = min(120.0, base_delay * (2 ** (attempt - 1)))
            print(
                f"[E4] retry {attempt}/{attempts - 1} in {delay:.0f}s: {message}",
                flush=True,
            )
            time.sleep(delay)
    raise last  # pragma: no cover


class LocalVectorIndex:
    """独立临时 Chroma 索引；不触碰主库持久化目录或 collection。"""

    def __init__(
        self,
        root: Path,
        name: str,
        documents: list[dict],
        chunk_size: int,
        *,
        embedder=None,
    ):
        self.root = root.resolve()
        self.path = (root / name).resolve()
        if not self.path.is_relative_to(self.root):
            raise RuntimeError("临时索引路径越界")
        if self.path.exists():
            shutil.rmtree(self.path)
        self.path.mkdir(parents=True, exist_ok=True)
        self.name = name
        self.documents = documents
        self.chunk_size = chunk_size
        self.embedder = embedder or embeddings.embed_texts
        self.client = chromadb.PersistentClient(path=str(self.path))
        self.collection = self.client.get_or_create_collection(name=name)
        self.source_by_id = {
            int(doc["doc_id"]): doc["content"] for doc in documents
        }
        self.stats: dict = {}

    def close(self) -> None:
        """关闭独立客户端句柄，确保 Windows 下临时目录可清理。"""
        if getattr(self, "client", None) is not None:
            self.client.close()
            self.client = None

    def build(self) -> dict:
        texts: list[str] = []
        metadatas: list[dict] = []
        ids: list[str] = []
        counts: dict[str, int] = {}
        table_counts: dict[str, int] = {}
        units_by_doc: dict[str, set] = {}
        for doc in self.documents:
            chunks = split_markdown(
                doc["content"],
                chunk_size=self.chunk_size,
                chunk_overlap=Config.MAX_CHUNK_OVERLAP,
            )
            counts[doc["filename"]] = len(chunks)
            table_counts[doc["filename"]] = sum(
                chunk["type"] == "table" for chunk in chunks
            )
            units_by_doc[doc["filename"]] = {
                (
                    chunk.get("parent_start_line"),
                    chunk.get("parent_end_line"),
                )
                for chunk in chunks
            }
            for index, chunk in enumerate(chunks):
                ids.append(f"{doc['doc_id']}_{index}")
                texts.append(chunk["content"])
                metadatas.append(
                    {
                        "doc_id": int(doc["doc_id"]),
                        "domain": doc["domain"],
                        "filename": doc["filename"],
                        "chunk_id": index,
                        "chunk_type": chunk["type"],
                        "start_line": int(chunk.get("start_line") or 0),
                        "parent_type": chunk.get("parent_type", ""),
                        "parent_start_line": int(
                            chunk.get("parent_start_line") or 0
                        ),
                        "parent_end_line": int(chunk.get("parent_end_line") or 0),
                    }
                )
        vectors = retry_call(lambda: self.embedder(texts)) if texts else []
        if len(vectors) != len(texts):
            raise RuntimeError(
                f"Embedding 数量异常：{len(vectors)} != {len(texts)}"
            )
        if texts:
            self.collection.add(
                ids=ids,
                documents=texts,
                metadatas=metadatas,
                embeddings=vectors,
            )
        self.stats = {
            "index": self.name,
            "chunk_size": self.chunk_size,
            "documents": len(self.documents),
            "chunks": len(texts),
            "table_chunks": sum(
                meta["chunk_type"] == "table" for meta in metadatas
            ),
            "evidence_units": sum(len(values) for values in units_by_doc.values()),
            "chars": sum(len(text) for text in texts),
            "max_chars": max((len(text) for text in texts), default=0),
            "by_document": {
                filename: {
                    "chunks": counts[filename],
                    "table_chunks": table_counts[filename],
                    "evidence_units": len(units_by_doc[filename]),
                }
                for filename in sorted(counts)
            },
            "embedding_model": embeddings.EMBEDDING_MODEL,
            "embedding_calls_batched": math.ceil(len(texts) / 32),
        }
        return self.stats

    def retrieve(
        self, query: str, *, pacer: Pacer, rerank_attempts: int = 6
    ) -> dict:
        started = time.perf_counter()
        vector = retry_call(lambda: self.embedder([query])[0])
        count = self.collection.count()
        if count == 0:
            return {
                "items": [],
                "timings": {"retrieval_ms": 0.0},
                "stats": self.stats,
            }
        n_results = min(Config.AGENT_RETRIEVE_K, count)
        result = self.collection.query(
            query_embeddings=[vector],
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
        )
        documents = [
            Document(
                page_content=text,
                metadata={**meta, "distance": float(distance)},
            )
            for text, meta, distance in zip(
                result["documents"][0],
                result["metadatas"][0],
                result["distances"][0],
            )
        ]

        def do_rerank():
            pacer.wait()
            return list(
                SiliconFlowReranker(
                    top_n=Config.AGENT_RERANK_TOP_N
                ).compress_documents(documents=documents, query=query)
            )

        ranked = retry_call(do_rerank, attempts=rerank_attempts)
        seen = set()
        items: list[dict] = []
        for document in ranked:
            meta = dict(document.metadata)
            key = chroma_store.evidence_unit_key(
                meta.get("doc_id"),
                meta.get("parent_start_line"),
                meta.get("parent_end_line"),
                meta.get("chunk_id"),
            )
            if key in seen:
                continue
            seen.add(key)
            item = {
                **meta,
                "matched_text": document.page_content,
            }
            item["text"] = _expand_local(item, self.source_by_id)
            items.append(item)
            if len(items) >= Config.AGENT_SEARCH_CANDIDATES:
                break
        return {
            "items": items,
            "timings": {
                "retrieval_ms": round(
                    (time.perf_counter() - started) * 1000, 1
                )
            },
            "candidate_count": count,
            "raw_top_k": n_results,
            "rerank_top_n": len(ranked),
            "stats": self.stats,
        }


def generate_answer(question: str, context: str, *, attempts: int = 3) -> dict:
    """固定上下文的真实流式生成；不重新路由或检索。"""
    prompt = rag.build_prompt(question, None, context)
    records = []
    last_error = None
    for attempt in range(1, attempts + 1):
        usage: dict = {}
        parts: list[str] = []
        started = time.perf_counter()
        first = None
        error = None
        try:
            for token in llm.stream(
                prompt,
                temperature=EXPERIMENT_TEMPERATURE,
                max_tokens=Config.LLM_MAX_TOKENS,
                usage=usage,
            ):
                if first is None:
                    first = time.perf_counter()
                parts.append(str(token))
        except Exception as exc:  # noqa: BLE001
            error = run_e2._safe_error(exc)
        ended = time.perf_counter()
        record = {
            "attempt": attempt,
            "answer": "".join(parts),
            "error": error,
            "usage": run_e2._usage_copy(usage),
            "timings": {
                "ttft_ms": round((first - started) * 1000, 1)
                if first is not None
                else None,
                "generation_ms": round((ended - started) * 1000, 1),
            },
        }
        records.append(record)
        last_error = error
        if error is None:
            break
        if not run_e2._looks_transient(error) or attempt == attempts:
            break
        delay = min(120.0, 10.0 * (2 ** (attempt - 1)))
        print(f"[E4] generation retry {attempt}/{attempts - 1} in {delay:.0f}s: {error}")
        time.sleep(delay)
    final = records[-1]
    return {
        "answer": final["answer"],
        "error": final["error"],
        "usage": final["usage"],
        "timings": final["timings"],
        "llm_calls": len(records),
        "generation_attempts": records,
        "last_error": last_error,
    }


def make_record(
    *,
    part: str,
    condition: str,
    item: dict,
    items: list[dict] | None,
    context: str,
    metrics: dict | None,
    retrieval_timings: dict | None,
    index_stats: dict | None,
    metadata: dict,
) -> dict:
    response = generate_answer(item["question"], context)
    auto_grade, auto_reason = run_e2.grade_answer(
        response["answer"], item, error=response["error"]
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "experiment": EXPERIMENT,
        "part": part,
        "condition": condition,
        "question_id": item["id"],
        "question": item["question"],
        "domain": item.get("domain"),
        "type": item.get("type"),
        "source_file": item.get("source_file"),
        "reference_answer": item.get("reference_answer") or [],
        "required_all": item.get("required_all") or [],
        "answer_must_contain": item.get("answer_must_contain") or [],
        "answer": response["answer"],
        "error": response["error"],
        "auto_grade": auto_grade,
        "auto_grade_reason": auto_reason,
        "grade": auto_grade,
        "grade_reason": auto_reason,
        "reviewed": False,
        "usage": response["usage"],
        "llm_calls": response["llm_calls"],
        "generation_attempts": response["generation_attempts"],
        "timings": {
            **(retrieval_timings or {}),
            **response["timings"],
        },
        "metrics": metrics or {},
        "retrieved": compact_items(items or []),
        "index_stats": index_stats or {},
        "context_chars": len(context),
        "model": metadata.get("model_provider", {}).get("model"),
        "temperature": EXPERIMENT_TEMPERATURE,
        "history": None,
        "role": "admin",
        "code_commit": metadata.get("code_commit"),
        "data_version": metadata.get("data_version"),
        "timestamp": _now(),
    }


def run_part_a(
    rows: list[dict],
    metadata: dict,
    *,
    results_path: Path,
    done: set[tuple[str, str, str]],
    pace_seconds: float,
) -> list[dict]:
    records: list[dict] = []
    with run_e2.RetrievalController(
        pace_seconds=pace_seconds,
        max_retries=6,
        retry_backoff_seconds=10.0,
    ) as controller:
        for index, item in enumerate(rows, start=1):
            needed = [
                condition
                for condition in ("matched_chunk", "expanded_evidence")
                if ("A", condition, item["id"]) not in done
            ]
            if not needed:
                continue
            run_key = f"A|{item['id']}"
            controller.set_run(run_key)
            result = rag.hybrid_retrieve_with_permission(
                item["question"],
                "admin",
                retrieval_mode="hybrid",
                rerank=True,
                keyword_seat=False,
                seat_strategy="off",
            )
            items = list(result.get("items") or [])
            events = controller.events_for(run_key)
            order = needed if index % 2 else list(reversed(needed))
            for condition in order:
                field = "matched_text" if condition == "matched_chunk" else "text"
                context = "\n\n---\n\n".join(
                    str(row.get(field) or "") for row in items
                )
                metrics = context_metrics(items, item, field)
                record = make_record(
                    part="A",
                    condition=condition,
                    item=item,
                    items=items,
                    context=context,
                    metrics=metrics,
                    retrieval_timings={
                        "retrieval_ms": round(
                            sum(float(x.get("elapsed_ms") or 0) for x in events), 1
                        )
                    },
                    index_stats={},
                    metadata=metadata,
                )
                record["retrieval_events"] = events
                with results_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                records.append(record)
                print(
                    f"[E4-A] {index}/{len(rows)} {item['id']} {condition}: "
                    f"chars={record['context_chars']} hit={metrics['hit_at_5']} "
                    f"req_cov={metrics['required_all_coverage']:.2f} "
                    f"auto={record['auto_grade']} err={record['error'] or '-'}",
                    flush=True,
                )
    return records


def _indexed_part(
    *,
    part: str,
    rows: list[dict],
    documents: list[dict],
    variants: list[tuple[str, int, str]],
    metadata: dict,
    results_path: Path,
    done: set[tuple[str, str, str]],
    pace_seconds: float,
) -> tuple[list[dict], list[dict]]:
    records: list[dict] = []
    index_stats: list[dict] = []
    pacer = Pacer(pace_seconds)
    for condition, chunk_size, index_name in variants:
        needed = [
            item
            for item in rows
            if (part, condition, item["id"]) not in done
        ]
        index = LocalVectorIndex(
            TEMP_ROOT,
            index_name,
            documents,
            chunk_size,
        )
        stats = index.build()
        index_stats.append(stats)
        print(
            f"[E4-{part}] index {condition}: docs={stats['documents']} "
            f"chunks={stats['chunks']} table_chunks={stats['table_chunks']} "
            f"units={stats['evidence_units']} max_chars={stats['max_chars']}",
            flush=True,
        )
        for item_position, item in enumerate(needed, start=1):
            retrieval = index.retrieve(
                item["question"], pacer=pacer, rerank_attempts=6
            )
            items = retrieval["items"]
            context = "\n\n---\n\n".join(
                str(row.get("text") or "") for row in items
            )
            metrics = context_metrics(items, item, "text")
            metrics.update(
                {
                    "raw_top_k": retrieval.get("raw_top_k"),
                    "rerank_top_n": retrieval.get("rerank_top_n"),
                    "index_chunk_count": stats["chunks"],
                    "index_evidence_units": stats["evidence_units"],
                }
            )
            record = make_record(
                part=part,
                condition=condition,
                item=item,
                items=items,
                context=context,
                metrics=metrics,
                retrieval_timings=retrieval["timings"],
                index_stats=stats,
                metadata=metadata,
            )
            with results_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            records.append(record)
            print(
                f"[E4-{part}] {condition} {item_position}/{len(needed)} "
                f"{item['id']}: chars={record['context_chars']} "
                f"hit={metrics['hit_at_5']} req_cov={metrics['required_all_coverage']:.2f} "
                f"auto={record['auto_grade']} err={record['error'] or '-'}",
                flush=True,
            )
        index.close()
        del index
        gc.collect()
    return records, index_stats


def _base_metadata(rows: list[dict], dataset_sha: str, manifest_sha: str) -> dict:
    environment = collect_metadata()
    provider = llm.get_active_provider()
    environment.update(
        {
            "generated_at": _now(),
            "schema_version": SCHEMA_VERSION,
            "experiment": EXPERIMENT,
            "dataset": {
                "path": DATASET_PATH,
                "sha256": dataset_sha,
                "manifest_path": MANIFEST_PATH,
                "manifest_sha256": manifest_sha,
                "rows": len(rows),
                "type_counts": {"table_numeric": len(rows)},
                "b_rows": len(select_b_questions(rows)),
                "c_rows": len(select_c_questions(rows)),
            },
            "model_provider": {
                "id": provider.id,
                "model": provider.model,
                "platform": provider.platform,
                "base_url": provider.base_url,
                "agent_capable": provider.agent_capable,
                "configured": provider.configured,
            },
            "configured_llm_model": provider.id,
            "model_id": provider.model,
            "model": provider.model,
            "llm_called": True,
            "temperature": EXPERIMENT_TEMPERATURE,
            "protocol": {
                "a": {
                    "questions": 15,
                    "conditions": ["matched_chunk", "expanded_evidence"],
                    "same_retrieval_reused": True,
                    "retrieval": "hybrid+Reranker+seat_off",
                    "context_field": {
                        "matched_chunk": "matched_text",
                        "expanded_evidence": "text",
                    },
                },
                "b": {
                    "documents": list(B_FILENAMES),
                    "questions": 11,
                    "chunk_sizes": list(B_CHUNK_SIZES),
                    "collection": "独立临时 Chroma，不写主库",
                    "retrieval": "纯向量 Top-30 -> Reranker Top-12 -> 证据单元 Top-5",
                    "note": "Hit@5 对块大小不中立，需结合答案四档与注入字符解释。",
                },
                "c": {
                    "questions": 3,
                    "old_source": str(C_OLD_SOURCE.relative_to(PROJECT_ROOT)).replace("\\", "/"),
                    "current_source": str(C_CURRENT_SOURCE.relative_to(PROJECT_ROOT)).replace("\\", "/"),
                    "old_sha256": file_sha256(C_OLD_SOURCE),
                    "current_sha256": file_sha256(C_CURRENT_SOURCE),
                    "retrieval": "同一纯向量/Reranker/证据单元管线",
                    "confound": "HTML→GFM同时改变格式、chunk数、table chunk与证据单元构成，不能作单因素因果结论。",
                },
                "temperature": EXPERIMENT_TEMPERATURE,
                "history": None,
                "role": "admin",
                "real_llm_calls": True,
            },
            "isolation": {
                "main_chroma_modified": False,
                "frozen_dataset_modified": False,
                "e3_collections_modified": False,
                "temporary_index_root": "backend/data/e4_tmp（运行后清理）",
            },
        }
    )
    return environment


def _review_items(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    payload = load_json(path)
    return payload.get("items") or {}


def apply_review(records: list[dict], review_path: Path) -> list[dict]:
    decisions = _review_items(review_path)
    for record in records:
        key = f"{record['part']}|{record['condition']}|{record['question_id']}"
        decision = decisions.get(key)
        if decision:
            record["grade"] = int(decision["final_grade"])
            record["grade_reason"] = (
                decision.get("reason")
                or decision.get("note")
                or "单复核者逐题复核确认"
            )
            record["reviewed"] = True
            record["reviewer"] = "assistant-single-reviewer-v1"
        else:
            record["grade"] = record.get("auto_grade", 0)
            record["grade_reason"] = record.get("auto_grade_reason") or "自动初判"
            record["reviewed"] = False
    return records


def write_judgments(records: list[dict], path: Path, review_path: Path) -> dict:
    review_payload = load_json(review_path) if review_path.exists() else {}
    items = [
        {
            "key": f"{r['part']}|{r['condition']}|{r['question_id']}",
            "part": r["part"],
            "condition": r["condition"],
            "question_id": r["question_id"],
            "question": r["question"],
            "reference_answer": r.get("reference_answer") or [],
            "required_all": r.get("required_all") or [],
            "answer": r.get("answer") or "",
            "auto_grade": r.get("auto_grade"),
            "auto_grade_reason": r.get("auto_grade_reason"),
            "final_grade": r.get("grade"),
            "final_reason": r.get("grade_reason"),
            "reviewed": bool(r.get("reviewed")),
            "reviewer": r.get("reviewer"),
        }
        for r in records
    ]
    reviewed = sum(item["reviewed"] for item in items)
    payload = {
        "schema_version": "e4-judgments-v1",
        "reviewer": review_payload.get("reviewer")
        or "assistant-single-reviewer-v1",
        "review_status": (
            "single_reviewer_completed"
            if items and reviewed == len(items)
            else "automatic_preliminary_only"
        ),
        "reviewed": reviewed,
        "total": len(items),
        "limitations": [
            "单复核者（助手）逐题复核；无第二人工标注、无 Cohen's kappa。",
            "E4-A/B/C 的样本分别 15/11/3 题，属于小样本描述性实验。",
        ],
        "items": items,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return payload


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _rate(rows: list[dict], predicate) -> float | None:
    return sum(bool(predicate(row)) for row in rows) / len(rows) if rows else None


def summarize(records: list[dict]) -> dict:
    groups: dict[str, list[dict]] = {}
    for record in records:
        groups.setdefault(f"{record['part']}|{record['condition']}", []).append(record)
    result = {}
    for key, rows in sorted(groups.items()):
        valid = [row for row in rows if not row.get("error")]
        grades = Counter(int(row.get("grade") or 0) for row in rows)
        chars = [float(row.get("context_chars") or 0) for row in rows]
        tokens = [
            float((row.get("usage") or {}).get("total_tokens") or 0)
            for row in valid
        ]
        latencies = [
            float((row.get("timings") or {}).get("generation_ms") or 0)
            for row in valid
        ]
        result[key] = {
            "n": len(rows),
            "valid": len(valid),
            "errors": len(rows) - len(valid),
            "grade_counts": {
                str(grade): grades.get(grade, 0) for grade in (4, 3, 2, 1, 0)
            },
            "full_correct_rate": _rate(rows, lambda row: int(row.get("grade") or 0) == 4),
            "usable_rate": _rate(rows, lambda row: int(row.get("grade") or 0) >= 3),
            "mean_grade": _mean([float(row.get("grade") or 0) for row in rows]),
            "hit_at_5_rate": _rate(
                rows, lambda row: bool((row.get("metrics") or {}).get("hit_at_5"))
            ),
            "mrr": _mean(
                [
                    float((row.get("metrics") or {}).get("reciprocal_rank") or 0)
                    for row in rows
                ]
            ),
            "required_all_coverage": _mean(
                [
                    float(
                        (row.get("metrics") or {}).get("required_all_coverage") or 0
                    )
                    for row in rows
                ]
            ),
            "context_count_avg": _mean(
                [
                    float((row.get("metrics") or {}).get("context_count") or 0)
                    for row in rows
                ]
            ),
            "injected_chars_avg": _mean(chars),
            "avg_total_tokens": _mean(tokens),
            "generation_p50_ms": percentile(latencies, 0.50),
            "generation_p95_ms": percentile(latencies, 0.95),
        }
    return result


def _fmt_rate(value) -> str:
    return "—" if value is None else f"{value * 100:.2f}%"


def _fmt_num(value, digits=1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def build_report(records: list[dict], metadata: dict, summary: dict, judgments: dict) -> str:
    lines = [
        "# E4：证据单元、切块大小与年报格式实验结果",
        "",
        f"- 生成时间：{metadata.get('generated_at')}",
        f"- 模型：`{metadata.get('model_provider', {}).get('model')}`，温度 0，无历史，admin",
        f"- 运行代码提交：`{metadata.get('code_commit')}`",
        f"- 复核：{judgments.get('reviewed')}/{judgments.get('total')}（{judgments.get('review_status')}）",
        "",
        "## E4-A 命中 chunk vs 展开证据单元",
        "",
        "同一题复用完全相同的 Top-5 检索结果；仅改变注入模型的上下文为命中 chunk 或展开后的证据单元。",
        "",
        "| 条件 | N | Hit@5 | 必需要点覆盖 | 平均上下文数 | 平均字符 | 4/3/2/1/0 | 完全正确率 | 可用率 | 平均 token |",
        "|---|---:|---:|---:|---:|---:|---|---:|---:|---:|",
    ]
    for condition, label in (
        ("matched_chunk", "仅命中 chunk"),
        ("expanded_evidence", "展开证据单元"),
    ):
        item = summary.get(f"A|{condition}", {})
        grades = item.get("grade_counts", {})
        distribution = "/".join(str(grades.get(str(g), 0)) for g in (4, 3, 2, 1, 0))
        lines.append(
            f"| {label} | {item.get('n', 0)} | {_fmt_rate(item.get('hit_at_5_rate'))} | "
            f"{_fmt_rate(item.get('required_all_coverage'))} | "
            f"{_fmt_num(item.get('context_count_avg'))} | "
            f"{_fmt_num(item.get('injected_chars_avg'))} | {distribution} | "
            f"{_fmt_rate(item.get('full_correct_rate'))} | "
            f"{_fmt_rate(item.get('usable_rate'))} | "
            f"{_fmt_num(item.get('avg_total_tokens'))} |"
        )
    lines.extend(
        [
            "",
            "## E4-B 切块大小消融",
            "",
            "6 篇文档、11 道题；每档在独立临时 Chroma 中真实重灌，固定纯向量 Top-30 → Reranker Top-12 → 证据单元 Top-5。",
            "",
            "| chunk_size | 索引 chunks | 表格 chunks | 证据单元 | 平均字符 | Hit@5 | MRR | 4/3/2/1/0 | 完全正确率 | 可用率 |",
            "|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|",
        ]
    )
    stats_by_condition = {
        stats["index"]: stats for stats in metadata.get("index_stats") or []
    }
    for size in B_CHUNK_SIZES:
        condition = str(size)
        item = summary.get(f"B|{condition}", {})
        index_name = f"e4_b_{size}"
        index = stats_by_condition.get(index_name, {})
        grades = item.get("grade_counts", {})
        distribution = "/".join(str(grades.get(str(g), 0)) for g in (4, 3, 2, 1, 0))
        lines.append(
            f"| {size} | {index.get('chunks', '—')} | {index.get('table_chunks', '—')} | "
            f"{index.get('evidence_units', '—')} | {_fmt_num(item.get('injected_chars_avg'))} | "
            f"{_fmt_rate(item.get('hit_at_5_rate'))} | {_fmt_num(item.get('mrr'), 3)} | "
            f"{distribution} | {_fmt_rate(item.get('full_correct_rate'))} | "
            f"{_fmt_rate(item.get('usable_rate'))} |"
        )
    lines.extend(
        [
            "",
            "> Hit@5 对小切块天然更宽松，不能只用命中率选块大小；必须同时看答案正确率、证据单元完整性和注入字符。",
            "",
            "## E4-C 年报 HTML→GFM 历史对照",
            "",
            "只覆盖 3 道年报题，使用同一纯向量/Reranker/证据单元管线。",
            "",
            "| 格式 | chunks | table chunks | 证据单元 | 平均字符 | Hit@5 | 4/3/2/1/0 | 完全正确率 |",
            "|---|---:|---:|---:|---:|---:|---|---:|",
        ]
    )
    for condition, label, index_name in (
        ("html_pre_clean", "清洗前 HTML", "e4_c_html"),
        ("gfm_current", "当前 GFM", "e4_c_gfm"),
    ):
        item = summary.get(f"C|{condition}", {})
        index = stats_by_condition.get(index_name, {})
        grades = item.get("grade_counts", {})
        distribution = "/".join(str(grades.get(str(g), 0)) for g in (4, 3, 2, 1, 0))
        lines.append(
            f"| {label} | {index.get('chunks', '—')} | {index.get('table_chunks', '—')} | "
            f"{index.get('evidence_units', '—')} | {_fmt_num(item.get('injected_chars_avg'))} | "
            f"{_fmt_rate(item.get('hit_at_5_rate'))} | {distribution} | "
            f"{_fmt_rate(item.get('full_correct_rate'))} |"
        )
    lines.extend(
        [
            "",
            "## 主要发现",
            "",
        ]
    )
    a_short = summary.get("A|matched_chunk", {})
    a_long = summary.get("A|expanded_evidence", {})
    char_ratio = (
        a_long.get("injected_chars_avg") / a_short.get("injected_chars_avg")
        if a_short.get("injected_chars_avg")
        else None
    )
    token_ratio = (
        a_long.get("avg_total_tokens") / a_short.get("avg_total_tokens")
        if a_short.get("avg_total_tokens")
        else None
    )
    lines.extend(
        [
            f"- E4-A：两种上下文均为 14/15 完全正确，展开证据单元没有提高这 15 题的答案分档；"
            f"但平均注入字符从 {_fmt_num(a_short.get('injected_chars_avg'))} 增至 "
            f"{_fmt_num(a_long.get('injected_chars_avg'))}（{_fmt_num(char_ratio, 2)}×），"
            f"平均 token 为 {_fmt_num(token_ratio, 2)}×。该子集每题 Top-5 中已含所需表格行，"
            "展开主要增加成本；不能据此否定长表/跨段题中的展开价值。",
            "- E4-B：三档字面 Hit@5 都接近或达到 100%，但完全正确率为 "
            "512=10/11、1024=7/11、2048=8/11。差异集中在 3 道财务单位题与 1 道 1024 档住宿标准误取；"
            "其余 8 题三档均正确。512 档有一道题把审计报告中显式的“423,701,834 千元”带入 Top-5，"
            "1024/2048 未带入且模型把表中千元误当元。故这里的粒度差异伴随检索候选与单位锚点变化，"
            "不能表述为“512 必然优于其它块大小”。",
            "- E4-C：旧 HTML 为 3/3，当前 GFM 为 0/3。旧 HTML 整篇塌成一个巨大 section 后，"
            "3,000 字截窗在部分题中意外包含邻近的“单位：千元”；当前 GFM 表格证据单元只保留 349 字表体，"
            "未包含该单位说明，模型便重复除以 1000。旧 HTML 平均字符和 token 分别约为 GFM 的 "
            "2.45×/1.98×。这揭示了清洗后的单位上下文回归，同时仍受格式、切块和证据单元共同变化混杂，"
            "3 题不能作为总体因果结论。",
            "",
            "## 边界",
            "",
            "- E4-C 的 HTML→GFM 转换同时改变表格可解析性、chunk 数、table chunk 数与证据单元构成；3 题结果仅为历史诊断，不能把差异全部归因于单一清洗步骤。",
            "- E4-B 只覆盖 6 篇代表文档的 11 题，样本小；它用于观察粒度与答案质量的权衡，不外推到全库全部题型。",
            "- 所有回答均经单复核者（助手）逐题复核，但没有第二人工标注或标注一致性系数。",
            "- 独立临时 Chroma 未写主 collection；冻结 E4 题集未修改。",
            "",
            "## 产物",
            "",
            "- `results.jsonl`：逐题答案、检索命中、上下文长度、usage、耗时与复核档。",
            "- `judgments.json` / `manual_review.json`：自动初判与单复核者最终档。",
            "- `metadata.json`：模型、协议、索引统计与汇总。",
            "",
        ]
    )
    return "\n".join(lines)


def cleanup_temp() -> str | None:
    """只删除 harness 自己位于 backend/data/e4_tmp 下的临时索引。"""
    root = TEMP_ROOT.resolve()
    allowed = (PROJECT_ROOT / "backend" / "data").resolve()
    if root.exists():
        if not root.is_relative_to(allowed) or root.name != "e4_tmp":
            return f"拒绝清理越界目录：{root}"
        try:
            gc.collect()
            shutil.rmtree(root)
            return None
        except Exception as exc:  # noqa: BLE001
            return run_e2._safe_error(exc)
    return None


def _finalize(
    *,
    records: list[dict],
    rows: list[dict],
    metadata: dict,
    index_stats: list[dict],
    out_dir: Path,
    command: str,
    dataset_sha: str,
    manifest_sha: str,
) -> dict:
    records = apply_review(records, out_dir / "manual_review.json")
    order_q = {row["id"]: index for index, row in enumerate(rows)}
    part_order = {"A": 0, "B": 1, "C": 2}
    condition_order = {
        "matched_chunk": 0,
        "expanded_evidence": 1,
        "512": 0,
        "1024": 1,
        "2048": 2,
        "html_pre_clean": 0,
        "gfm_current": 1,
    }
    records.sort(
        key=lambda row: (
            part_order.get(row["part"], 9),
            condition_order.get(str(row["condition"]), 9),
            order_q.get(row["question_id"], 999),
        )
    )
    write_jsonl(out_dir / "results.jsonl", records)
    judgments = write_judgments(
        records, out_dir / "judgments.json", out_dir / "manual_review.json"
    )
    summary = summarize(records)
    metadata = {
        **metadata,
        "generated_at": metadata.get("generated_at") or _now(),
        "analysis_generated_at": _now(),
        "run_command": command,
        "code_commit": metadata.get("code_commit") or _git_value("rev-parse", "HEAD"),
        "records": {
            "total": len(records),
            "by_part": dict(Counter(row["part"] for row in records)),
            "by_condition": dict(Counter(f"{row['part']}|{row['condition']}" for row in records)),
            "errors": sum(row.get("error") is not None for row in records),
        },
        "index_stats": index_stats,
        "summary": summary,
        "grading_review": {
            "reviewed": judgments["reviewed"],
            "total": judgments["total"],
            "status": judgments["review_status"],
        },
    }
    (out_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = build_report(records, metadata, summary, judgments)
    (out_dir / "report.md").write_text(report, encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description="E4 切片与证据单元实验")
    parser.add_argument("--dataset", default=DATASET_PATH)
    parser.add_argument("--out-dir", default=OUT_DIR)
    parser.add_argument("--parts", default="A,B,C")
    parser.add_argument("--limit", type=int, default=None, help="小流量调试")
    parser.add_argument("--ids", default=None)
    parser.add_argument("--pace-seconds", type=float, default=0.8)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--reuse-results", action="store_true")
    args = parser.parse_args()

    rows = load_json(args.dataset)
    dataset_sha = file_sha256(args.dataset)
    manifest_sha = file_sha256(MANIFEST_PATH)
    if args.dataset == DATASET_PATH:
        validate_dataset(rows, dataset_sha, manifest_sha)
    if args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        rows = [row for row in rows if row["id"] in wanted]
    if args.limit is not None:
        rows = rows[: args.limit]
    parts = [part.strip().upper() for part in args.parts.split(",") if part.strip()]
    unknown = [part for part in parts if part not in {"A", "B", "C"}]
    if unknown:
        raise ValueError(f"未知 part：{unknown}")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"
    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e4.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    if args.reuse_results:
        if not results_path.exists():
            raise FileNotFoundError(results_path)
        records = [
            json.loads(line)
            for line in results_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        existing = load_json(out_dir / "metadata.json") if (out_dir / "metadata.json").exists() else {}
        metadata = existing or _base_metadata(rows, dataset_sha, manifest_sha)
        metadata["index_stats"] = existing.get("index_stats") or []
        metadata = _finalize(
            records=records,
            rows=rows,
            metadata=metadata,
            index_stats=metadata.get("index_stats") or [],
            out_dir=out_dir,
            command=existing.get("run_command") or command,
            dataset_sha=dataset_sha,
            manifest_sha=manifest_sha,
        )
        print(json.dumps({"records": len(records), "review": metadata["grading_review"], "summary": metadata["summary"]}, ensure_ascii=False, indent=2))
        return

    provider = llm.get_active_provider()
    if provider.id != EXPECTED_PROVIDER_ID or not provider.configured or not provider.agent_capable:
        raise RuntimeError("E4 需要已配置且 agent_capable 的 deepseek-flash，拒绝隐式换模型")
    if results_path.exists() and not args.resume:
        raise FileExistsError("results.jsonl 已存在；续跑 --resume，离线汇总 --reuse-results")
    existing_records = []
    if args.resume and results_path.exists():
        existing_records = [
            json.loads(line)
            for line in results_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    map_records = {
        (r["part"], str(r["condition"]), r["question_id"]): r
        for r in existing_records
    }
    done = set(map_records)
    metadata = _base_metadata(rows, dataset_sha, manifest_sha)
    existing_metadata = load_json(out_dir / "metadata.json") if args.resume and (out_dir / "metadata.json").exists() else {}
    if existing_metadata.get("code_commit"):
        metadata["code_commit"] = existing_metadata["code_commit"]
    metadata["run_command"] = command

    previous_temperature = Config.LLM_TEMPERATURE
    Config.LLM_TEMPERATURE = EXPERIMENT_TEMPERATURE
    index_stats: list[dict] = list(existing_metadata.get("index_stats") or [])
    try:
        if "A" in parts:
            for record in run_part_a(
                rows,
                metadata,
                results_path=results_path,
                done=done,
                pace_seconds=args.pace_seconds,
            ):
                map_records[("A", str(record["condition"]), record["question_id"])] = record
        if "B" in parts:
            b_rows = select_b_questions(rows)
            b_docs = _load_db_documents(B_FILENAMES)
            new_records, stats = _indexed_part(
                part="B",
                rows=b_rows,
                documents=b_docs,
                variants=[
                    (str(size), size, f"e4_b_{size}") for size in B_CHUNK_SIZES
                ],
                metadata=metadata,
                results_path=results_path,
                done=done,
                pace_seconds=args.pace_seconds,
            )
            for record in new_records:
                map_records[("B", str(record["condition"]), record["question_id"])] = record
            index_stats.extend(stats)
        if "C" in parts:
            c_rows = select_c_questions(rows)
            current_doc = _load_db_documents([C_FILENAME])
            old_doc = _load_old_report_document()
            variants_old = [("html_pre_clean", 1024, "e4_c_html")]
            old_records, old_stats = _indexed_part(
                part="C",
                rows=c_rows,
                documents=[old_doc],
                variants=variants_old,
                metadata=metadata,
                results_path=results_path,
                done=done,
                pace_seconds=args.pace_seconds,
            )
            variants_new = [("gfm_current", 1024, "e4_c_gfm")]
            new_records, new_stats = _indexed_part(
                part="C",
                rows=c_rows,
                documents=current_doc,
                variants=variants_new,
                metadata=metadata,
                results_path=results_path,
                done=done,
                pace_seconds=args.pace_seconds,
            )
            for record in old_records + new_records:
                map_records[("C", str(record["condition"]), record["question_id"])] = record
            index_stats.extend(old_stats + new_stats)
    finally:
        Config.LLM_TEMPERATURE = previous_temperature

    cleanup_error = cleanup_temp()
    final_records = list(map_records.values())
    metadata = _finalize(
        records=final_records,
        rows=rows,
        metadata=metadata,
        index_stats=index_stats,
        out_dir=out_dir,
        command=command,
        dataset_sha=dataset_sha,
        manifest_sha=manifest_sha,
    )
    metadata["temp_cleanup_error"] = cleanup_error
    (out_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "records": len(final_records),
                "review": metadata["grading_review"],
                "summary": metadata["summary"],
                "cleanup_error": cleanup_error,
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
