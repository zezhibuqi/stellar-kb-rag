"""增强模式工具测试（设计文档 7.8）：权限固化、证据单元展开与去重、拒绝/空结果为数据。"""

import pytest
from langchain_core.documents import Document

import agent_tools
import chroma_store
import embeddings
import keyword_index
from models import create_document


def _fake_vector():
    """全零假向量（维度与 bge-m3 一致）。"""
    return [0.0] * 1024


def _identity_rerank(documents, query, top_n=5):
    """重排替身：保持召回顺序，只截前 top_n（让用例聚焦候选生成而非排序）。"""
    return list(documents)[:top_n]


@pytest.fixture(autouse=True)
def _mock_pipeline(monkeypatch):
    """把向量化与重排都换成替身，避免用例外呼 SiliconFlow。"""
    monkeypatch.setattr(
        embeddings, "embed_texts", lambda texts: [_fake_vector() for _ in texts]
    )
    monkeypatch.setattr(agent_tools, "rerank_top_n", _identity_rerank)


def _seed_table(domain="finance", filename="finance.md"):
    """向 Chroma 写一条带证据单元 metadata 的表格块，返回 doc_id。"""
    md = "\n".join(
        ["# 财务摘要", "", "| 项目 | 值 |", "|---|---|", "| 净利润 | 1688 |"]
    )
    doc_id = create_document(filename, domain, source_content=md)
    chroma_store.upsert_chunks(
        doc_id,
        domain,
        filename,
        [
            {
                "type": "table",
                "content": "## 财务摘要\n| 项目 | 值 |\n|---|---|\n| 净利润 | 1688 |",
                "start_line": 3,
                "parent_type": "table",
                "parent_start_line": 3,
                "parent_end_line": 5,
            }
        ],
    )
    return doc_id


def test_knowledge_search_returns_expanded_evidence_unit():
    """检索注入的是证据单元（整张表），而不是带前缀的切块文本。"""
    _seed_table()
    search = agent_tools.build_knowledge_search("admin")
    result = search("净利润")

    assert result["status"] == agent_tools.STATUS_OK
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["filename"] == "finance.md"
    assert item["parent_type"] == "table"
    # 注入的是证据单元（整张表），不是带回前缀的切块文本
    assert item["text"] == "| 项目 | 值 |\n|---|---|\n| 净利润 | 1688 |"
    # 引用预览仍使用命中 chunk 的原始文本（含检索前缀）
    assert item["matched_text"] == "## 财务摘要\n| 项目 | 值 |\n|---|---|\n| 净利润 | 1688 |"


def test_knowledge_search_dedupes_same_evidence_unit(monkeypatch):
    """同一张表切出的多个分段只算一个证据单元，避免重复注入。"""
    md = "\n".join(["# 表", "", "| A |", "|---|", "| 1 |"])
    doc_id = create_document("t.md", "finance", source_content=md)
    chroma_store.upsert_chunks(
        doc_id,
        "finance",
        "t.md",
        [
            {
                "type": "table",
                "content": f"part-{index}",
                "start_line": 3,
                "parent_type": "table",
                "parent_start_line": 3,
                "parent_end_line": 5,
            }
            for index in range(2)
        ],
    )
    search = agent_tools.build_knowledge_search("admin")
    result = search("表")
    assert len(result["items"]) == 1, "同一张表的分段只能算一个证据单元"


def test_knowledge_search_respects_role_permissions():
    """工具内部固化角色过滤：employee 只拿到 common，admin 两个领域都能拿到。"""
    _seed_table(domain="finance", filename="finance.md")
    _seed_table(domain="common", filename="common.md")

    employee = agent_tools.build_knowledge_search("employee")("内容")
    assert {item["domain"] for item in employee["items"]} == {"common"}

    admin = agent_tools.build_knowledge_search("admin")("内容")
    assert {item["domain"] for item in admin["items"]} == {"finance", "common"}


def test_knowledge_search_empty_query_is_empty_status():
    """空查询直接返回 empty 状态，不做检索（规划器偶尔会给出空串）。"""
    assert agent_tools.build_knowledge_search("admin")("  ")["status"] == (
        agent_tools.STATUS_EMPTY
    )


def test_order_query_denied_for_employee():
    """订单工具对非白名单角色返回 denied，且不带任何行（越权是数据不是异常）。"""
    result = agent_tools.build_order_query("employee")({"order_no": "DD20260315004"})
    assert result["status"] == agent_tools.STATUS_DENIED
    assert result["rows"] == []


def test_order_query_returns_aggregation_for_aftersale():
    """aftersale 可用聚合查询，count 与种子总数一致。"""
    result = agent_tools.build_order_query("aftersale")(None, "count")
    assert result["status"] == agent_tools.STATUS_OK
    assert result["aggregation"]["value"] == 50


def test_order_query_empty_for_unknown_order():
    """查不到订单返回 empty 状态（区别于 denied：说明有权限但确实没这条）。"""
    result = agent_tools.build_order_query("aftersale")({"order_no": "DD00000000000"})
    assert result["status"] == agent_tools.STATUS_EMPTY


# ── 双通道与 RRF 融合（ADR 0010）─────────────────────────────────────────


def _row(doc_id, start_line, name="f.md", text="内容"):
    """构造一条候选行，供 RRF 与席位保护用例拼装两路召回结果。"""
    return agent_tools._candidate(
        doc_id, 0, name, "finance", start_line, "table", start_line, start_line + 2, text
    )


def test_rrf_prefers_candidate_seen_by_both_channels():
    """RRF 融合：两路都认可的候选上浮到首位，融合后保留全部去重候选。"""
    vector = [_row(1, 10), _row(2, 20)]
    keyword = [_row(2, 20), _row(3, 30)]
    fused = agent_tools.rrf_fuse([vector, keyword], top_n=3, rrf_k=60)
    assert (fused[0]["doc_id"], fused[0]["start_line"]) == (2, 20), "两路都认可的候选应上浮"
    assert len(fused) == 3, "融合后应保留全部去重候选"


def test_knowledge_search_uses_keyword_channel_when_vector_misses(monkeypatch):
    """向量通道完全召回不到时，关键词通道仍能把目标块捞进结果（ADR 0010 的核心场景）。"""
    doc_id = _seed_table()
    keyword_index.index_document(doc_id)
    # 模拟"向量通道完全召回不到、关键词通道能命中"的场景
    monkeypatch.setattr(chroma_store, "similarity_search", lambda *a, **k: [])

    search = agent_tools.build_knowledge_search("admin")
    result = search("净利润")

    assert result["status"] == agent_tools.STATUS_OK
    assert result["items"][0]["doc_id"] == doc_id
    assert result["retrieval"]["keyword_mode"] == "match"
    assert result["retrieval"]["vector_hits"] == 0


def test_knowledge_search_degrades_to_vector_when_keyword_channel_fails(monkeypatch):
    """关键词通道抛异常时回退纯向量，并在 retrieval 里标记 keyword_status=error。"""
    _seed_table()

    def boom(*args, **kwargs):
        """模拟索引未就绪：关键词查询直接抛错。"""
        raise RuntimeError("索引未就绪")

    monkeypatch.setattr(keyword_index, "search", boom)
    search = agent_tools.build_knowledge_search("admin")
    result = search("净利润")

    assert result["status"] == agent_tools.STATUS_OK, "关键词通道失败不应影响回答"
    assert result["retrieval"]["keyword_status"] == "error"
    assert result["retrieval"]["keyword_hits"] == 0


def test_keyword_channel_respects_role_permissions(monkeypatch):
    """关键词通道是绕过 Chroma 的第二条路，漏掉领域过滤就是越权。"""
    finance_id = _seed_table(domain="finance", filename="finance.md")
    keyword_index.index_document(finance_id)
    monkeypatch.setattr(chroma_store, "similarity_search", lambda *a, **k: [])

    employee = agent_tools.build_knowledge_search("employee")("净利润")
    assert employee["items"] == [], "employee 不应通过关键词通道拿到 finance 内容"


def test_all_retrieval_modes_share_evidence_pipeline(monkeypatch):
    """E0/E1 四种模式均走同一重排后证据展开，且按模式跳过无关通道。"""
    doc_id = _seed_table()
    row = {
        "doc_id": doc_id,
        "chunk_id": 0,
        "filename": "finance.md",
        "domain": "finance",
        "start_line": 3,
        "parent_type": "table",
        "parent_start_line": 3,
        "parent_end_line": 5,
        "content": "| 项目 | 值 |\n|---|---|\n| 净利润 | 1688 |",
        "matched_term": "净利润",
    }
    calls: list[str] = []

    def fake_vector(*args, **kwargs):
        calls.append("vector")
        return [
            Document(
                page_content=row["content"],
                metadata={
                    "doc_id": doc_id,
                    "chunk_id": 0,
                    "filename": "finance.md",
                    "domain": "finance",
                    "start_line": 3,
                    "parent_type": "table",
                    "parent_start_line": 3,
                    "parent_end_line": 5,
                },
            )
        ]

    def fake_keyword(*args, **kwargs):
        calls.append("keyword")
        return {"rows": [row], "mode": "match"}

    def fake_bm25(*args, **kwargs):
        calls.append("bm25")
        return {"rows": [row], "mode": "match"}

    monkeypatch.setattr(chroma_store, "similarity_search", fake_vector)
    monkeypatch.setattr(keyword_index, "search", fake_keyword)
    monkeypatch.setattr(keyword_index, "search_bm25_global", fake_bm25)

    expected_calls = {
        "vector": {"vector"},
        "keyword": {"keyword"},
        "bm25": {"bm25"},
        "hybrid": {"vector", "keyword"},
    }
    for mode, expected in expected_calls.items():
        calls.clear()
        result = agent_tools.build_knowledge_search(
            "admin",
            retrieval_mode=mode,
            include_candidates=True,
        )("净利润")
        assert set(calls) == expected
        assert result["retrieval"]["retrieval_mode"] == mode
        assert result["items"][0]["text"].endswith("| 净利润 | 1688 |")
        assert len(result["candidates"]) == 1
        if mode in ("keyword", "hybrid"):
            assert result["candidates"][0]["matched_term"] == "净利润"


def test_retrieval_mode_rejects_unknown_value():
    """未知模式显式报错，避免实验条件被静默当成 hybrid。"""
    with pytest.raises(ValueError, match="未知检索模式"):
        agent_tools.build_knowledge_search("admin", retrieval_mode="dense")


def test_rrf_fuse_records_score_channels_and_keyword_term():
    """RRF 融合结果保留可观测字段，并从关键词通道补回 matched_term。"""
    vector = [
        agent_tools._candidate(
            7, 0, "f.md", "finance", 10, "table", 10, 12, "向量文本",
            source_channel="vector",
        )
    ]
    keyword = [
        agent_tools._candidate(
            7, 0, "f.md", "finance", 10, "table", 10, 12, "关键词文本",
            matched_term="净利润", source_channel="project_keyword",
        )
    ]
    fused = agent_tools.rrf_fuse(
        [vector, keyword],
        top_n=30,
        rrf_k=60,
        channel_names=["vector", "project_keyword"],
    )
    assert len(fused) == 1
    assert fused[0]["matched_term"] == "净利润"
    assert fused[0]["source_channels"] == ["vector", "project_keyword"]
    assert fused[0]["rrf_key"] == {"doc_id": 7, "start_line": 10}
    assert fused[0]["rrf_score"] == pytest.approx(2 / 61)


def test_interleave_keyword_hits_selects_two_rarest_terms():
    """修复后按词分组，按最稀有词插入 2 个席位并标记顺序。"""
    ranked = [
        Document(
            page_content=f"d{index}",
            metadata={
                "doc_id": index,
                "chunk_id": 0,
                "filename": "f.md",
                "domain": "finance",
                "start_line": index,
                "parent_type": "table",
                "parent_start_line": index,
                "parent_end_line": index,
            },
        )
        for index in range(1, 5)
    ]
    keyword_rows = []
    for term, count in (("常见词", 3), ("最稀有", 1), ("次稀有", 2)):
        for index in range(count):
            keyword_rows.append(
                agent_tools._candidate(
                    10 + len(keyword_rows),
                    0,
                    "f.md",
                    "finance",
                    20 + index,
                    "table",
                    20 + index,
                    21 + index,
                    term,
                    matched_term=term,
                    source_channel="project_keyword",
                )
            )
    ordered = agent_tools.interleave_keyword_hits(ranked, keyword_rows)
    assert [ordered[1]["matched_term"], ordered[3]["matched_term"]] == [
        "最稀有",
        "次稀有",
    ]
    assert ordered[1]["keyword_seat_order"] == 1
    assert ordered[3]["keyword_seat_order"] == 2


def test_keyword_seat_switch_controls_post_rerank_interleave(monkeypatch):
    """默认关闭 seat；keyword_seat=True 兼容映射为 legacy_early。"""
    doc_id = _seed_table()
    keyword_index.index_document(doc_id)
    default = agent_tools.build_knowledge_search("admin")("净利润")
    assert default["retrieval"]["seat_strategy_effective"] == "off"
    assert default["retrieval"]["keyword_seat_effective"] is False

    on = agent_tools.build_knowledge_search(
        "admin", keyword_seat=True
    )("净利润")
    assert on["retrieval"]["seat_strategy_effective"] == "legacy_early"
    assert on["retrieval"]["keyword_seat_effective"] is True

    off = agent_tools.build_knowledge_search(
        "admin", keyword_seat=False
    )("净利润")
    assert off["retrieval"]["seat_strategy_effective"] == "off"
    assert off["retrieval"]["keyword_seat_effective"] is False
