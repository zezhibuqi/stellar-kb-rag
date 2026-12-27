"""检索与权限过滤 + Reranker 重排 + 问答组装（含订单结构化问答集成）。"""

import json
from typing import Sequence

from langchain_core.documents import Document

import chroma_store
import llm
import order_qa
from config import Config
from models import get_allowed_domains
from reranker import SiliconFlowReranker

DEFAULT_TOP_K = 10
RERANK_TOP_N = 5
SYSTEM_PROMPT = (
    "你是星辰科技集团的内部知识助手。请根据提供的参考资料回答问题。"
    "如果资料中没有相关信息，请如实说“该问题超出我的知识范围”，不要编造。"
)
ORDER_SYSTEM_PROMPT = (
    "你是星辰科技集团的内部知识助手。请根据提供的参考资料回答问题。"
    "订单数据来自订单数据库，必须严格按表格数据回答，不得估算或编造。"
    "参考资料中的订单数据即为事实依据，必须直接引用其中数值回答，"
    "任何情况下都不得回答“该问题超出我的知识范围”。"
    "仅当参考资料完全为空时才回答“该问题超出我的知识范围”。"
)
NO_ANSWER = "该问题超出我的知识范围"


def search_with_permission(
    query: str, user_role: str, k: int = DEFAULT_TOP_K
) -> list[Document]:
    """按角色权限过滤的向量检索（设计文档 7.2）。"""
    allowed_domains = get_allowed_domains(user_role)
    return chroma_store.similarity_search(
        query, k=k, where={"domain": {"$in": allowed_domains}}
    )


def rerank_top_n(
    documents: Sequence[Document],
    query: str,
    top_n: int = RERANK_TOP_N,
) -> list[Document]:
    """对检索结果重排并取 Top-N；失败时抛异常（不降级）。"""
    reranker = SiliconFlowReranker(top_n=top_n)
    return list(reranker.compress_documents(documents=documents, query=query))


def format_history(history: list | None) -> str:
    """把服务端截取的历史消息拼成「用户：…／助手：…」文本，供提示词复用。

    历史只含已完成且有内容的最终问答，不含增强模式的子问题卡片（设计文档 2.7）。
    """
    parts = []
    for msg in history or []:
        role = msg.get("role")
        content = msg.get("content", "")
        if role == "user":
            parts.append(f"用户：{content}")
        elif role == "assistant":
            parts.append(f"助手：{content}")
    return ("\n".join(parts) + "\n") if parts else ""


def build_prompt(question: str, history: list | None, context: str) -> str:
    """组装标准模式提示词；上下文里出现订单查询结果时切换为订单专用 System Prompt。

    订单专用提示词的关键差异：明确「不得回答超出知识范围」、数值必须逐字引用，
    避免模型把订单数据当成「没查到」而拒答。
    """
    system = (
        ORDER_SYSTEM_PROMPT
        if "【订单数据库查询结果】" in context
        else SYSTEM_PROMPT
    )
    return (
        f"{system}\n\n参考资料：\n{context}\n\n"
        f"{format_history(history)}用户：{question}"
    )


def build_sources(documents: Sequence) -> list[dict]:
    """把召回文档转成前端引用来源结构（含 doc_id/行号，用于跳转原文定位）。"""
    return [
        {
            "source_type": "vector",
            "filename": doc.metadata.get("filename", ""),
            "domain": doc.metadata.get("domain", ""),
            "content_preview": doc.page_content[:200],
            "doc_id": doc.metadata.get("doc_id"),
            "chunk_id": doc.metadata.get("chunk_id"),
            "chunk_type": doc.metadata.get("chunk_type"),
            "start_line": doc.metadata.get("start_line"),
        }
        for doc in documents
    ]


def build_hybrid_sources(items: Sequence[dict]) -> list[dict]:
    """把混合检索候选转换为引用来源。

    content_preview 取最初命中的 chunk，而不是展开后的证据单元：前者用于定位与
    核对，后者只进入模型上下文，两者共用同一次检索结果。
    """
    return [
        {
            "source_type": "vector",
            "filename": item.get("filename", ""),
            "domain": item.get("domain", ""),
            "content_preview": (
                item.get("matched_text") or item.get("text") or ""
            )[:200],
            "doc_id": item.get("doc_id"),
            "chunk_id": item.get("chunk_id"),
            "chunk_type": item.get("chunk_type"),
            "start_line": item.get("start_line"),
        }
        for item in items
    ]


def hybrid_retrieve_with_permission(
    query: str,
    user_role: str,
    retrieval_mode: str = "hybrid",
    rerank: bool = True,
    keyword_seat: bool = False,
    include_candidates: bool = False,
    seat_strategy: str | None = None,
    include_pre_seat: bool = False,
) -> dict:
    """标准模式、评测与实验共用的检索入口，返回工具完整结构。

    返回最多 5 个候选，每项同时带命中 chunk（matched_text）和展开证据（text）。
    在函数内导入 agent_tools，避免它与本模块的重排函数形成顶层循环依赖。
    """
    from agent_tools import build_knowledge_search

    search = build_knowledge_search(
        user_role,
        k=Config.AGENT_RETRIEVE_K,
        retrieval_mode=retrieval_mode,
        rerank=rerank,
        keyword_seat=keyword_seat,
        include_candidates=include_candidates,
        seat_strategy=seat_strategy,
        include_pre_seat=include_pre_seat,
    )
    return search(query)


def hybrid_search_with_permission(
    query: str,
    user_role: str,
    retrieval_mode: str = "hybrid",
    rerank: bool = True,
    keyword_seat: bool = False,
    seat_strategy: str | None = None,
) -> list[dict]:
    """保持既有调用契约的列表入口；默认仍为混合检索 + 重排。"""
    result = hybrid_retrieve_with_permission(
        query,
        user_role,
        retrieval_mode=retrieval_mode,
        rerank=rerank,
        keyword_seat=keyword_seat,
        seat_strategy=seat_strategy,
    )
    return list(result.get("items") or [])


def _join_prefix(*parts: str) -> str:
    """拼接多个前缀话术（如「越权提示」+「路由回退提示」），自动跳过空串。"""
    return "\n\n".join(part for part in parts if part)


def _fixed_answer(
    text: str, sources: list, stream: bool, usage: dict | None = None
):
    """固定话术（越权/无结果/无资料），不调用 LLM，保持流式格式一致。"""
    if stream:
        def generate():
            """按 SSE 事件序列输出固定话术与来源，形状与 LLM 生成路径完全一致。"""
            yield json.dumps({"token": text}, ensure_ascii=False)
            done = {"done": True, "sources": sources}
            if usage is not None:
                done["usage"] = dict(usage)
            yield json.dumps(done, ensure_ascii=False)

        return generate()
    result = {"answer": text, "sources": sources}
    if usage is not None:
        result["usage"] = dict(usage)
    return result


def _prefixed_llm_answer(
    prefix: str,
    prompt: str,
    sources: list,
    stream: bool,
    temperature=None,
    usage: dict | None = None,
    provider=None,
):
    """前缀 + LLM 生成（前缀先作为 token 输出）。

    usage 只由实验/评测调用方显式传入：流式路径把它透传给 ``llm.stream``，并随
    done 事件回传；非流式路径随结果回传。默认调用不请求流式 usage，返回结构也不变。
    """
    if stream:
        def generate():
            """先吐前缀（如越权提示），再逐 token 转发模型输出，最后发 done 事件。"""
            if prefix:
                yield json.dumps({"token": prefix + "\n\n"}, ensure_ascii=False)
            stream_kwargs = {}
            if temperature is not None:
                stream_kwargs["temperature"] = temperature
            if usage is not None:
                stream_kwargs["usage"] = usage
            if provider is not None:
                stream_kwargs["provider"] = provider
            tokens = llm.stream(prompt, **stream_kwargs)
            for token in tokens:
                yield json.dumps({"token": token}, ensure_ascii=False)
            done = {"done": True, "sources": sources}
            if usage is not None:
                done["usage"] = dict(usage)
            yield json.dumps(done, ensure_ascii=False)

        return generate()
    invoke_kwargs = {}
    if temperature is not None:
        invoke_kwargs["temperature"] = temperature
    if usage is not None:
        invoke_kwargs["usage"] = usage
    if provider is not None:
        invoke_kwargs["provider"] = provider
    answer = llm.invoke(prompt, **invoke_kwargs)
    result = {
        "answer": (prefix + "\n\n" + answer) if prefix else answer,
        "sources": sources,
    }
    if usage is not None:
        result["usage"] = dict(usage)
    return result


def answer_question(
    question: str,
    history: list | None = None,
    user_role: str = "employee",
    stream: bool = False,
    usage: dict | None = None,
    provider=None,
    route: dict | None = None,
):
    """意图路由 → 订单查询 / 知识检索 → 合并上下文 → LLM 生成。

    usage：可选的调用方字典。显式传入时，生成步骤的 token 用量写入该字典，并随
    非流式结果 / 流式 done 事件回传；默认 None 时请求与返回结构与生产路径一致。
    """
    provider = provider or llm.get_active_provider()
    route = route or order_qa.route_question(question, history, provider=provider)
    intent = route["intent"]

    refusal_prefix = ""
    fallback_prefix = ""
    order_context = ""
    order_hit = False
    db_sources: list = []

    if intent in ("order", "mixed"):
        prep = order_qa.prepare_order_context(route, user_role)
        if not prep["authorized"]:
            if intent == "mixed":
                refusal_prefix = order_qa.ORDER_FORBIDDEN_ANSWER
            else:
                return _fixed_answer(
                    order_qa.ORDER_FORBIDDEN_ANSWER, [], stream, usage=usage
                )
        else:
            result = prep["result"]
            order_hit = bool(result.get("rows")) or (
                result.get("aggregation") is not None
            )
            order_context = order_qa.format_order_context(result)
            db_sources.append(order_qa.build_database_source(result))

    vector_sources: list = []
    knowledge_context = ""
    if intent in ("knowledge", "mixed"):
        top5 = hybrid_search_with_permission(question, user_role)
        if route.get("fallback"):
            fallback_prefix = order_qa.ROUTER_FALLBACK_PREFIX
        if top5:
            vector_sources = build_hybrid_sources(top5)
            knowledge_context = "\n\n---\n\n".join(
                item.get("text", "") for item in top5
            )

    prefix = _join_prefix(refusal_prefix, fallback_prefix)
    answer_temperature = 0.0 if intent in ("order", "mixed") else None

    if intent == "knowledge":
        if not vector_sources:
            return _fixed_answer(
                _join_prefix(prefix, NO_ANSWER), [], stream, usage=usage
            )
        prompt = build_prompt(question, history, knowledge_context)
        return _prefixed_llm_answer(
            prefix,
            prompt,
            vector_sources,
            stream,
            answer_temperature,
            usage=usage,
            provider=provider,
        )

    if intent == "order":
        if not order_hit:
            return _fixed_answer(
                order_qa.NO_RESULT_ANSWER, db_sources, stream, usage=usage
            )
        prompt = build_prompt(question, history, order_context)
        return _prefixed_llm_answer(
            prefix,
            prompt,
            db_sources,
            stream,
            answer_temperature,
            usage=usage,
            provider=provider,
        )

    # intent == "mixed"
    if refusal_prefix:
        if not vector_sources:
            return _fixed_answer(prefix, [], stream, usage=usage)
        prompt = build_prompt(question, history, knowledge_context)
        return _prefixed_llm_answer(
            prefix,
            prompt,
            vector_sources,
            stream,
            answer_temperature,
            usage=usage,
            provider=provider,
        )

    if not order_hit and not vector_sources:
        return _fixed_answer(
            order_qa.NO_RESULT_ANSWER, db_sources, stream, usage=usage
        )

    if not order_hit:
        prompt = build_prompt(question, history, knowledge_context)
        return _prefixed_llm_answer(
            _join_prefix(prefix, order_qa.NO_RESULT_ANSWER),
            prompt,
            vector_sources + db_sources,
            stream,
            answer_temperature,
            usage=usage,
            provider=provider,
        )

    context_parts = [order_context]
    if knowledge_context:
        context_parts.append("【知识库检索结果】\n" + knowledge_context)
    prompt = build_prompt(question, history, "\n\n".join(context_parts))
    return _prefixed_llm_answer(
        prefix,
        prompt,
        vector_sources + db_sources,
        stream,
        answer_temperature,
        usage=usage,
        provider=provider,
    )
