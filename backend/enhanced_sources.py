"""增强模式证据到前端来源的纯映射：按子问题分组并去重全局证据。"""

import chroma_store
import order_qa


def _source_from_evidence(evidence: dict) -> dict:
    """把一条知识证据转成前端来源结构。"""
    return {
        "source_type": "vector",
        "filename": evidence.get("filename", ""),
        "domain": evidence.get("domain", ""),
        "content_preview": (
            evidence.get("matched_text") or evidence.get("text") or ""
        )[:200],
        "doc_id": evidence.get("doc_id"),
        "chunk_id": evidence.get("chunk_id"),
        "chunk_type": evidence.get("chunk_type"),
        "start_line": evidence.get("start_line"),
        "evidence_scope": evidence.get("evidence_scope", "sub_question"),
    }


def collect_sources(sub_results: list[dict]) -> list[dict]:
    """按子问题分组来源；全局证据去重后以 sub_question_id=None 单列一次。"""
    sources: list[dict] = []
    local_keys: set[tuple] = set()
    global_keys: set[tuple] = set()
    for item in sub_results:
        for evidence in item["evidence"]:
            if evidence.get("evidence_scope") == "global":
                continue
            key = chroma_store.evidence_unit_key(
                evidence.get("doc_id"),
                evidence.get("parent_start_line"),
                evidence.get("parent_end_line"),
                evidence.get("chunk_id"),
            )
            local_keys.add(key)
            sources.append(
                {
                    **_source_from_evidence(evidence),
                    "sub_question_id": item["id"],
                }
            )
        order_result = item.get("order")
        if order_result and order_result.get("status") == "ok":
            source = order_qa.build_database_source(order_result)
            source["sub_question_id"] = item["id"]
            source["evidence_scope"] = "sub_question"
            sources.append(source)

    for item in sub_results:
        for evidence in item["evidence"]:
            if evidence.get("evidence_scope") != "global":
                continue
            key = chroma_store.evidence_unit_key(
                evidence.get("doc_id"),
                evidence.get("parent_start_line"),
                evidence.get("parent_end_line"),
                evidence.get("chunk_id"),
            )
            if key in local_keys or key in global_keys:
                continue
            global_keys.add(key)
            sources.append(
                {
                    **_source_from_evidence(evidence),
                    "sub_question_id": None,
                    "evidence_scope": "global",
                }
            )
    return sources
