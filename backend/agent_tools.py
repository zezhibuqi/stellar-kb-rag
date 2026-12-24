"""增强模式工具（设计文档 7.8 / ADR 0010）。

两个工具都以「绑定角色后返回闭包」的形式对外提供：角色在构建时固化，
规划输出无法影响权限与过滤条件。返回值统一是结构化结果——
命中 / 拒绝 / 空 都是**数据而不是异常**，由编排器决定怎么呈现。

知识检索为双通道：BM25 关键词通道与向量通道各自召回后用 RRF 融合，
再交给重排挑选；两条通道使用同一套「角色 → 允许领域」过滤。
"""

import logging

import chroma_store
import keyword_index
import order_qa
import seat_policy
from config import Config
from langchain_core.documents import Document
from models import get_allowed_domains
from rag import DEFAULT_TOP_K, rerank_top_n

logger = logging.getLogger("agent_tools")

STATUS_OK = "ok"
STATUS_DENIED = "denied"
STATUS_EMPTY = "empty"
RETRIEVAL_MODES = ("hybrid", "vector", "keyword", "bm25")


def _candidate(
    doc_id,
    chunk_id,
    filename,
    domain,
    start_line,
    parent_type,
    parent_start_line,
    parent_end_line,
    text,
    matched_term: str | None = None,
    source_channel: str | None = None,
) -> dict:
    """把向量通道与关键词通道的不同来源统一成同一种候选结构（RRF 融合的前提）。"""
    return {
        "doc_id": doc_id,
        "chunk_id": chunk_id,
        "filename": filename,
        "domain": domain,
        "chunk_type": "table" if parent_type == "table" else "text",
        "start_line": start_line,
        "parent_type": parent_type,
        "parent_start_line": parent_start_line,
        "parent_end_line": parent_end_line,
        "text": text or "",
        # 来源预览与原文定位必须继续使用最初命中的 chunk；text 在后续会替换成
        # 展开后的证据单元供模型阅读。
        "matched_text": text or "",
        "matched_term": matched_term or "",
        "source_channel": source_channel or "",
    }


def rrf_fuse(
    channels: list[list[dict]],
    top_n: int,
    rrf_k: int | None = None,
    channel_names: list[str] | None = None,
) -> list[dict]:
    """按 RRF 融合多条通道的排名（ADR 0010）：只用名次、不比较两路分值。

    同一证据单元（doc_id + 起始行）在两路都出现时得分相加，因此"被两路同时
    认可"的候选会上浮——这正是关键词通道救回"向量排第 8 却挤不进重排"的机制。
    """
    rrf_k = rrf_k if rrf_k is not None else Config.AGENT_RRF_K
    names = channel_names or [f"channel_{index}" for index in range(1, len(channels) + 1)]
    scores: dict[tuple, float] = {}
    first_seen: dict[tuple, dict] = {}
    source_channels: dict[tuple, list[str]] = {}
    for name, rows in zip(names, channels):
        for rank, row in enumerate(rows, start=1):
            key = (row.get("doc_id"), row.get("start_line"))
            scores[key] = scores.get(key, 0.0) + 1.0 / (rrf_k + rank)
            if key not in first_seen:
                first_seen[key] = dict(row)
            elif not first_seen[key].get("text") and row.get("text"):
                first_seen[key] = dict(row)
            if row.get("matched_term") and not first_seen[key].get("matched_term"):
                first_seen[key]["matched_term"] = row["matched_term"]
            source_channels.setdefault(key, [])
            if name not in source_channels[key]:
                source_channels[key].append(name)
    ordered = sorted(scores.items(), key=lambda item: (-item[1], str(item[0])))
    fused = []
    for key, score in ordered[:top_n]:
        row = dict(first_seen[key])
        row["rrf_score"] = score
        row["source_channels"] = list(source_channels[key])
        row["rrf_key"] = {"doc_id": key[0], "start_line": key[1]}
        fused.append(row)
    return fused


def _row_from_document(document) -> dict:
    """LangChain Document（重排结果）→ 候选 dict，metadata 缺失字段一律给安全默认值。"""
    meta = document.metadata or {}
    row = _candidate(
        meta.get("doc_id"),
        meta.get("chunk_id"),
        meta.get("filename", ""),
        meta.get("domain", ""),
        meta.get("start_line"),
        meta.get("parent_type", ""),
        meta.get("parent_start_line"),
        meta.get("parent_end_line"),
        document.page_content,
        matched_term=meta.get("matched_term"),
        source_channel=meta.get("source_channel"),
    )
    for key in ("channel_rank", "rrf_score", "source_channels", "rrf_key"):
        if key in meta:
            row[key] = meta[key]
    return row


def interleave_keyword_hits(ranked: list, keyword_rows: list[dict]) -> list[dict]:
    """把关键词通道的字面命中穿插进重排结果（席位保护）。

    重排按语义相似度打分，字面精确但语义分低的块（如年报释义表）会被整体
    淘汰——而它恰恰是"正式全称"这类问题的唯一依据。保留固定席位后，
    每子问题取前几条时就不会漏掉它。
    """
    ordered = [_row_from_document(document) for document in ranked]
    # 按「最稀有词优先」挑保留席位：命中数越少的词越有区分度，
    # 而按列表顺序取前几条会取到常见词（如"年报"）的命中，形同没保留
    by_term: dict[str, list[dict]] = {}
    for row in keyword_rows:
        by_term.setdefault(row.get("matched_term", ""), []).append(row)
    rarest_first = sorted(
        by_term.items(), key=lambda item: (len(item[1]), item[0])
    )
    reserved: list[dict] = []
    for term, group in rarest_first:
        if len(reserved) >= Config.AGENT_KEYWORD_RESERVED:
            break
        selected = dict(group[0])
        selected["matched_term"] = term
        selected["keyword_seat"] = True
        selected["keyword_seat_order"] = len(reserved) + 1
        reserved.append(selected)
    for position, row in enumerate(reserved):
        insert_at = min(len(ordered), position * 2 + 1)
        ordered.insert(insert_at, row)
    return ordered


def build_knowledge_search(
    user_role: str,
    k: int = DEFAULT_TOP_K,
    candidates: int | None = None,
    retrieval_mode: str = "hybrid",
    rerank: bool = True,
    keyword_seat: bool = False,
    include_candidates: bool = False,
    seat_strategy: str | None = None,
    include_pre_seat: bool = False,
):
    """知识检索工具：权限过滤 → 通道召回 → 融合/重排 → 证据展开与去重。

    retrieval_mode 仅供评测实验切换；默认 hybrid 与现行生产行为一致。
    生产默认关闭席位；keyword_seat=True 兼容映射为 legacy_early。
    seat_strategy 显式指定 S0~S5 策略；include_pre_seat 供离线回放捕获。
    include_candidates=True 时额外返回融合候选、各通道原始行与席位归因。
    """
    limit = candidates if candidates is not None else Config.AGENT_SEARCH_CANDIDATES
    resolved_strategy = seat_policy.resolve_strategy(
        seat_strategy, keyword_seat
    )
    if retrieval_mode not in RETRIEVAL_MODES:
        raise ValueError(f"未知检索模式：{retrieval_mode}")

    def knowledge_search(query: str) -> dict:
        """增强模式的知识检索工具：双通道召回 → RRF 融合 → 重排 → 证据单元展开去重。

        角色在构建闭包时固化，调用方无法传入角色或领域；关键词通道失败时回退纯向量
        并在 retrieval.keyword_status 里显式标记，避免「索引缺失」被误读成「没搜到」。
        返回结构固定为 {status, items, retrieval}，命中/空都是数据而非异常。
        """
        query = (query or "").strip()
        if not query:
            return {"status": STATUS_EMPTY, "items": [], "retrieval": {}}

        allowed_domains = get_allowed_domains(user_role)

        # 通道一：向量（语义）。与关键词通道共用同一套领域过滤。
        vector_rows: list[dict] = []
        if retrieval_mode in ("hybrid", "vector"):
            for rank, document in enumerate(
                chroma_store.similarity_search(
                    query, k=k, where={"domain": {"$in": allowed_domains}}
                ),
                start=1,
            ):
                row = _candidate(
                    (document.metadata or {}).get("doc_id"),
                    (document.metadata or {}).get("chunk_id"),
                    (document.metadata or {}).get("filename", ""),
                    (document.metadata or {}).get("domain", ""),
                    (document.metadata or {}).get("start_line"),
                    (document.metadata or {}).get("parent_type", ""),
                    (document.metadata or {}).get("parent_start_line"),
                    (document.metadata or {}).get("parent_end_line"),
                    document.page_content,
                    source_channel="vector",
                )
                row["channel_rank"] = rank
                vector_rows.append(row)

        # 通道二：BM25 关键词（字面）。失败或索引未就绪时回退纯向量，并显式记录，
        # 避免"索引缺失"被误读成"检索没搜到"
        keyword_status = "disabled"
        keyword_mode = "none"
        keyword_rows: list[dict] = []
        if retrieval_mode in ("hybrid", "keyword", "bm25"):
            keyword_status = "ok"
            try:
                keyword_result = (
                    keyword_index.search_bm25_global(
                        query,
                        domains=allowed_domains,
                        limit=Config.AGENT_KEYWORD_TOP_K,
                    )
                    if retrieval_mode == "bm25"
                    else keyword_index.search(
                        query,
                        domains=allowed_domains,
                        limit=Config.AGENT_KEYWORD_TOP_K,
                    )
                )
                keyword_mode = keyword_result["mode"]
                keyword_channel = (
                    "classic_bm25"
                    if retrieval_mode == "bm25"
                    else "project_keyword"
                )
                for rank, row in enumerate(keyword_result["rows"], start=1):
                    candidate = _candidate(
                        row["doc_id"],
                        row["chunk_id"],
                        row["filename"],
                        row["domain"],
                        row["start_line"],
                        row["parent_type"],
                        row["parent_start_line"],
                        row["parent_end_line"],
                        row["content"],
                        matched_term=row.get("matched_term"),
                        source_channel=keyword_channel,
                    )
                    candidate["channel_rank"] = rank
                    keyword_rows.append(candidate)
            except Exception as exc:  # noqa: BLE001 - 关键词通道不得拖垮混合检索
                keyword_status = "error"
                logger.warning(
                    "检索模式 %s 的关键词通道不可用：%s", retrieval_mode, exc
                )

        channels: list[list[dict]] = []
        channel_names: list[str] = []
        if retrieval_mode in ("hybrid", "vector"):
            channels.append(vector_rows)
            channel_names.append("vector")
        if retrieval_mode in ("hybrid", "keyword", "bm25"):
            channels.append(keyword_rows)
            channel_names.append(
                "classic_bm25"
                if retrieval_mode == "bm25"
                else "project_keyword"
            )
        fused = rrf_fuse(
            channels,
            Config.AGENT_FUSION_TOP_N,
            channel_names=channel_names,
        )
        fused_by_key = {
            (row.get("doc_id"), row.get("start_line")): row for row in fused
        }
        for row in keyword_rows:
            row["evidence_unit_key"] = list(
                chroma_store.evidence_unit_key(
                    row.get("doc_id"),
                    row.get("parent_start_line"),
                    row.get("parent_end_line"),
                    row.get("chunk_id"),
                )
            )
            fused_row = fused_by_key.get((row.get("doc_id"), row.get("start_line")))
            if fused_row:
                row["rrf_score"] = fused_row.get("rrf_score")
                row["source_channels"] = list(
                    fused_row.get("source_channels") or []
                )
                row["rrf_key"] = fused_row.get("rrf_key")

        needs_term_stats = bool(
            include_candidates
            or include_pre_seat
            or resolved_strategy in ("gated_early", "gated_last", "extra_context")
        )
        if needs_term_stats and keyword_rows:
            terms = sorted(
                {row.get("matched_term", "") for row in keyword_rows if row.get("matched_term")}
            )
            stats = keyword_index.term_statistics(terms, allowed_domains)
            for row in keyword_rows:
                term = row.get("matched_term", "")
                row["term_df"] = stats["document_frequency"].get(term)
                row["term_idf"] = stats["idf"].get(term)

        candidate_snapshot = [dict(row) for row in fused] if include_candidates else []
        raw_channels_snapshot = (
            {
                name: [dict(row) for row in rows]
                for name, rows in zip(channel_names, channels)
            }
            if include_candidates
            else {}
        )

        # 融合后的候选统一成带 metadata 的 Document，交给原有的重排与证据展开
        documents = [
            Document(
                page_content=row["text"],
                metadata={
                    "doc_id": row["doc_id"],
                    "chunk_id": row["chunk_id"],
                    "filename": row["filename"],
                    "domain": row["domain"],
                    "chunk_type": row["chunk_type"],
                    "start_line": row["start_line"],
                    "parent_type": row["parent_type"],
                    "parent_start_line": row["parent_start_line"],
                    "parent_end_line": row["parent_end_line"],
                    "matched_term": row.get("matched_term", ""),
                    "source_channel": row.get("source_channel", ""),
                    "source_channels": row.get("source_channels", []),
                    "rrf_score": row.get("rrf_score"),
                    "rrf_key": row.get("rrf_key"),
                    "channel_rank": row.get("channel_rank"),
                },
            )
            for row in fused
        ]
        effective_strategy = (
            resolved_strategy
            if rerank and retrieval_mode in ("hybrid", "keyword")
            else "off"
        )
        seat_effective = effective_strategy != "off"
        if rerank:
            ranked = rerank_top_n(
                documents, query, top_n=Config.AGENT_RERANK_TOP_N
            )
            ranked_rows = []
            for rank, document in enumerate(ranked, start=1):
                row = _row_from_document(document)
                row["pre_seat_rank"] = rank
                row["evidence_unit_key"] = list(
                    chroma_store.evidence_unit_key(
                        row.get("doc_id"),
                        row.get("parent_start_line"),
                        row.get("parent_end_line"),
                        row.get("chunk_id"),
                    )
                )
                ranked_rows.append(row)
            ranked_by_key = {
                (row.get("doc_id"), row.get("start_line")): row
                for row in ranked_rows
            }
            for row in keyword_rows:
                reranked_row = ranked_by_key.get(
                    (row.get("doc_id"), row.get("start_line"))
                )
                row["pre_seat_rank"] = (
                    reranked_row.get("pre_seat_rank") if reranked_row else None
                )
            seat_result = seat_policy.apply_seat_strategy(
                ranked_rows,
                keyword_rows,
                effective_strategy,
                query,
                limit=limit,
                max_reserved=Config.AGENT_KEYWORD_RESERVED,
            )
        else:
            ranked = []
            ranked_rows = []
            for rank, document in enumerate(documents, start=1):
                row = _row_from_document(document)
                row["pre_seat_rank"] = rank
                row["evidence_unit_key"] = list(
                    chroma_store.evidence_unit_key(
                        row.get("doc_id"),
                        row.get("parent_start_line"),
                        row.get("parent_end_line"),
                        row.get("chunk_id"),
                    )
                )
                ranked_rows.append(row)
            seat_result = seat_policy.apply_seat_strategy(
                ranked_rows,
                [],
                "off",
                query,
                limit=limit,
                max_reserved=Config.AGENT_KEYWORD_RESERVED,
            )

        def expand_row(candidate: dict) -> dict:
            text = chroma_store.expand_evidence_unit(
                candidate.get("doc_id"),
                candidate.get("parent_start_line"),
                candidate.get("parent_end_line"),
                candidate.get("start_line"),
                matched_text=candidate.get("matched_text"),
            )
            return {
                **candidate,
                "text": text or candidate.get("text", ""),
                "matched_text": candidate.get("matched_text")
                or candidate.get("text", ""),
            }

        items = [expand_row(row) for row in seat_result["selected_rows"]]
        extra_context = [expand_row(row) for row in seat_result["extra_rows"]]
        seat_audit = seat_result["audit"]
        seat_info = {
            **seat_audit,
            "requested": resolved_strategy != "off",
            "effective": seat_effective,
            "configured_reserved": Config.AGENT_KEYWORD_RESERVED,
            "keyword_seat": seat_effective,
        }
        pre_seat_snapshot = (
            [dict(row) for row in ranked_rows] if include_pre_seat else []
        )
        seat_keyword_snapshot = (
            [dict(row) for row in keyword_rows] if include_pre_seat else []
        )
        optional_payload = {}
        if include_candidates:
            optional_payload.update(
                {
                    "candidates": candidate_snapshot,
                    "raw_channels": raw_channels_snapshot,
                }
            )
        if include_candidates or include_pre_seat:
            optional_payload["seat_info"] = seat_info
        if include_pre_seat:
            optional_payload["pre_seat_ranked"] = pre_seat_snapshot
            optional_payload["seat_keyword_rows"] = seat_keyword_snapshot

        return {
            "status": STATUS_OK if items else STATUS_EMPTY,
            "items": items,
            "extra_context": extra_context,
            **optional_payload,
            "retrieval": {
                "retrieval_mode": retrieval_mode,
                "rerank": rerank,
                "seat_strategy": resolved_strategy,
                "seat_strategy_effective": effective_strategy,
                "seat_gate_version": (
                    seat_policy.SEAT_GATE_VERSION
                    if "gated" in effective_strategy or effective_strategy == "extra_context"
                    else None
                ),
                "keyword_seat_requested": resolved_strategy != "off",
                "keyword_seat_effective": seat_effective,
                "keyword_seat_configured": Config.AGENT_KEYWORD_RESERVED,
                "rrf_k": Config.AGENT_RRF_K,
                "keyword_status": keyword_status,
                "keyword_mode": keyword_mode,
                "vector_hits": len(vector_rows),
                "keyword_hits": len(keyword_rows),
                "fused": len(fused),
                "reranked": len(ranked),
                "injected": len(items),
                "extra_context": len(extra_context),
            },
        }

    return knowledge_search


def build_order_query(user_role: str):
    """订单查询工具：角色白名单 + 参数化 SQL（白名单校验在 order_qa 内）。"""

    def order_query(filters: dict | None = None, aggregation: str | None = None) -> dict:
        """增强模式的订单查询工具：角色白名单 + 参数化 SQL。

        「拒绝」与「空结果」同样作为数据返回（status=denied/empty），
        让编排器能区分「越权」和「确实没有这条订单」，前者绝不能进入 LLM。
        """
        if user_role not in order_qa.ORDER_ALLOWED_ROLES:
            return {
                "status": STATUS_DENIED,
                "rows": [],
                "aggregation": None,
                "truncated": False,
            }
        try:
            result = order_qa.execute_order_query(filters or {}, aggregation)
        except Exception:  # noqa: BLE001 - 查询异常不阻塞编排
            logger.exception("订单查询执行异常，按空结果处理")
            return {
                "status": STATUS_EMPTY,
                "rows": [],
                "aggregation": None,
                "truncated": False,
            }
        hit = bool(result.get("rows")) or result.get("aggregation") is not None
        return {"status": STATUS_OK if hit else STATUS_EMPTY, **result}

    return order_query
