"""增强模式接入测试（设计文档 6.2 / 7.5）：模式校验、stage 事件、trace 落库。"""

import json
from types import SimpleNamespace

import pytest

import llm
import order_qa
import orchestrator
from app import create_app
from config import Config


@pytest.fixture()
def client():
    """独立的 Flask 测试客户端。"""
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


def _login(client, username="admin", password="123456"):
    """登录并返回 JWT。"""
    resp = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert resp.status_code == 200
    return resp.get_json()["token"]


def _headers(token):
    """拼装 Bearer 认证头。"""
    return {"Authorization": f"Bearer {token}"}


def _new_conversation(client, token) -> int:
    """新建会话并返回 id（V2.0 起问答必须挂在会话上）。"""
    return client.post("/api/conversations", headers=_headers(token)).get_json()["id"]


def _plan() -> dict:
    """构造一个「需要拆解、单子问题」的规划结果。"""
    return {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": [
            {
                "id": 1,
                "query": "2025 动力电池系统 营收",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
            }
        ],
        "truncated": 0,
        "fallback": False,
    }


def _dependent_plan() -> dict:
    """构造包含真实顺序依赖的两跳规划。"""
    return {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": [
            {
                "id": 1,
                "query": "SC-500 工商业储能一体柜 配套 电芯 型号",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": None,
            },
            {
                "id": 2,
                "query": "{1} 单体质量能量密度 25℃ 循环寿命",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": 1,
            },
        ],
        "truncated": 0,
        "fallback": False,
    }


def _sub_results() -> list[dict]:
    """构造一条已完成的子问题结果（含一条表格证据）。"""
    return [
        {
            "id": 1,
            "query": "2025 动力电池系统 营收",
            "source": "knowledge",
            "answer": "1688 万元",
            "coverage": "sufficient",
            "evidence_ids": [1],
            "key_entities": [],
            "evidence": [
                {
                    "doc_id": 1,
                    "filename": "2025年度报告.md",
                    "domain": "finance",
                    "chunk_id": 0,
                    "chunk_type": "table",
                    "start_line": 3,
                    "parent_start_line": 3,
                    "parent_end_line": 5,
                    "text": "| 营收 | 1688 |",
                }
            ],
            "order": None,
            "error": None,
        }
    ]


def test_enhanced_requires_capable_model(monkeypatch, client):
    """当前模型没有 agent_capable 时，enhanced 请求返回 400 MODE_UNAVAILABLE（不暗中换模型）。"""
    monkeypatch.setattr(
        llm, "get_active_provider", lambda: SimpleNamespace(agent_capable=False)
    )
    token = _login(client)
    conversation_id = _new_conversation(client, token)
    resp = client.post(
        "/api/chat",
        headers=_headers(token),
        json={
            "conversation_id": conversation_id,
            "mode": "enhanced",
            "stream": True,
            "question": "问题",
        },
    )
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "MODE_UNAVAILABLE"


def test_enhanced_requires_stream(monkeypatch, client):
    """增强模式只支持流式：stream=false 返回 400 MODE_REQUIRES_STREAM。"""
    monkeypatch.setattr(
        llm, "get_active_provider", lambda: SimpleNamespace(agent_capable=True)
    )
    token = _login(client)
    conversation_id = _new_conversation(client, token)
    resp = client.post(
        "/api/chat",
        headers=_headers(token),
        json={
            "conversation_id": conversation_id,
            "mode": "enhanced",
            "stream": False,
            "question": "问题",
        },
    )
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "MODE_REQUIRES_STREAM"


def test_unknown_mode_rejected(client):
    """未知 mode 值同样按 MODE_UNAVAILABLE 处理（不静默退回标准模式）。"""
    token = _login(client)
    conversation_id = _new_conversation(client, token)
    resp = client.post(
        "/api/chat",
        headers=_headers(token),
        json={
            "conversation_id": conversation_id,
            "mode": "turbo",
            "stream": True,
            "question": "问题",
        },
    )
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "MODE_UNAVAILABLE"


def test_enhanced_stream_emits_stage_events_and_persists_trace(monkeypatch, client):
    """SSE 事件序列（planning/planned/sub_answer/synthesizing）+ trace 与来源落库。"""
    monkeypatch.setattr(
        llm, "get_active_provider", lambda: SimpleNamespace(agent_capable=True)
    )
    monkeypatch.setattr(
        orchestrator,
        "plan_question",
        lambda q, history=None, **k: _dependent_plan(),
    )

    def fake_sub_answers(sub_plan, *args, **kwargs):
        base = _sub_results()[0]
        base = {
            **base,
            "answer": "SC-300",
            "key_entities": ["SC-300"],
            "evidence": [
                {
                    **base["evidence"][0],
                    "text": "第一跳证据：配套电芯型号为 SC-300",
                    "evidence_scope": "sub_question",
                }
            ],
        }
        return [
            {**base, "id": item["id"], "query": item["query"]}
            for item in sub_plan["sub_questions"]
        ]

    monkeypatch.setattr(orchestrator, "answer_sub_questions", fake_sub_answers)
    monkeypatch.setattr(orchestrator.llm, "stream", lambda *a, **k: iter(["答", "案"]))

    token = _login(client)
    conversation_id = _new_conversation(client, token)
    resp = client.post(
        "/api/chat",
        headers=_headers(token),
        json={
            "conversation_id": conversation_id,
            "mode": "enhanced",
            "stream": True,
            "question": "2025 年动力电池系统的营收是多少？",
        },
    )
    body = resp.get_data(as_text=True)
    assert '"stage": "planning"' in body
    assert '"stage": "planned"' in body
    assert '"stage": "sub_answer"' in body
    assert '"stage": "synthesizing"' in body
    assert 'data: {"token": "答"}' in body
    assert '"sub_question_id": 1' in body

    messages = client.get(
        f"/api/conversations/{conversation_id}/messages", headers=_headers(token)
    ).get_json()
    assistant = messages[1]
    assert assistant["mode"] == "enhanced"
    assert assistant["status"] == "completed"
    assert assistant["content"] == "答案"
    assert assistant["trace"]["rounds"] == 2
    assert (
        assistant["trace"]["sub_questions"][0]["query"]
        == "SC-500 工商业储能一体柜 配套 电芯 型号"
    )
    assert assistant["sources"][0]["sub_question_id"] == 1


def test_planner_fallback_prefixes_and_keeps_standard_answer(monkeypatch, client):
    """规划失败：加显式前缀后走标准模式单跳，trace 标记 fallback。"""
    monkeypatch.setattr(
        llm, "get_active_provider", lambda: SimpleNamespace(agent_capable=True)
    )
    monkeypatch.setattr(
        orchestrator,
        "plan_question",
        lambda q, history=None, **k: {
            "needs_decomposition": False,
            "intent": "knowledge",
            "filters": {},
            "aggregation": None,
            "sub_questions": [],
            "truncated": 0,
            "fallback": True,
        },
    )
    # 回退走的是 orchestrator 内部对 rag.answer_question 的调用
    monkeypatch.setattr(
        orchestrator.rag,
        "answer_question",
        lambda *a, **k: iter(
            ['{"token": "标准回答"}', '{"done": true, "sources": []}']
        ),
    )

    token = _login(client)
    conversation_id = _new_conversation(client, token)
    resp = client.post(
        "/api/chat",
        headers=_headers(token),
        json={
            "conversation_id": conversation_id,
            "mode": "enhanced",
            "stream": True,
            "question": "问题",
        },
    )
    body = resp.get_data(as_text=True)
    assert orchestrator.PLANNER_FALLBACK_PREFIX in body
    assert "标准回答" in body

    messages = client.get(
        f"/api/conversations/{conversation_id}/messages", headers=_headers(token)
    ).get_json()
    assert messages[1]["trace"]["fallback"] is True


def test_enhanced_request_pins_one_provider_across_plan_and_fallback(monkeypatch):
    """请求开始固定提供方；运行中切换当前模型不得影响本轮规划或标准回退。"""
    provider_a = SimpleNamespace(
        id="provider-a", model="model-a", agent_capable=True
    )
    provider_b = SimpleNamespace(
        id="provider-b", model="model-b", agent_capable=True
    )
    active_calls = {"n": 0}

    def changing_active_provider():
        active_calls["n"] += 1
        return provider_a if active_calls["n"] == 1 else provider_b

    monkeypatch.setattr(llm, "get_active_provider", changing_active_provider)
    observed: dict = {}

    def fake_plan(question, history=None, *, provider=None):
        observed["plan"] = provider
        return {
            "needs_decomposition": False,
            "intent": "knowledge",
            "filters": {},
            "aggregation": None,
            "sub_questions": [],
            "truncated": 0,
            "fallback": False,
            "usage": {},
        }

    def fake_standard(*args, provider=None, **kwargs):
        observed["standard"] = provider
        return iter(
            ['{"token": "回答"}', '{"done": true, "sources": []}']
        )

    monkeypatch.setattr(orchestrator, "plan_question", fake_plan)
    monkeypatch.setattr(orchestrator.rag, "answer_question", fake_standard)
    trace: dict = {}
    events = [
        json.loads(event)
        for event in orchestrator.run_enhanced("问题", "admin", None, trace)
    ]

    assert "".join(event.get("token", "") for event in events) == "回答"
    assert observed == {"plan": provider_a, "standard": provider_a}
    assert active_calls["n"] == 1
    assert trace["model"] == {"id": "provider-a", "model": "model-a"}


def test_parallel_plan_without_dependency_falls_back_to_standard(monkeypatch):
    """只有并列子问题、没有顺序依赖时，增强模式直接复用标准问答。"""
    plan = {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": [
            {
                "id": 1,
                "query": "2025 动力电池系统 营收",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": None,
            },
            {
                "id": 2,
                "query": "2025 动力电池系统 毛利率",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": None,
            },
        ],
        "truncated": 0,
        "fallback": False,
    }
    trace: dict = {}
    monkeypatch.setattr(orchestrator, "plan_question", lambda *a, **k: plan)
    monkeypatch.setattr(
        orchestrator.rag,
        "answer_question",
        lambda *a, **k: iter(
            ['{"token": "标准回答"}', '{"done": true, "sources": []}']
        ),
    )

    def forbidden_sub_answers(*args, **kwargs):
        raise AssertionError("并列计划不得进入子问题作答")

    monkeypatch.setattr(
        orchestrator, "answer_sub_questions", forbidden_sub_answers
    )

    events = [
        json.loads(event)
        for event in orchestrator.run_enhanced("问题", "admin", None, trace)
    ]

    assert "".join(event.get("token", "") for event in events) == "标准回答"
    assert not any(event.get("stage") == "sub_answer" for event in events)
    assert trace["fallback"] is True
    assert trace["fallback_reason"] == "parallel_plan"
    assert trace["single_hop"] is True
    assert trace["trigger_decision"]["reasons"] == ["parallel_plan"]


def test_parallel_fallback_reuses_plan_route_without_second_routing_call(monkeypatch):
    """并列计划回标准时直接复用规划器的意图/过滤条件，不再多调一次路由模型。"""
    plan = {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": [
            {
                "id": 1,
                "query": "营收",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": None,
            },
            {
                "id": 2,
                "query": "毛利率",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": None,
            },
        ],
        "truncated": 0,
        "fallback": False,
    }
    observed: dict = {}
    monkeypatch.setattr(
        orchestrator, "plan_question", lambda q, history=None, **k: plan
    )

    def fake_standard(*args, route=None, **kwargs):
        observed["route"] = route
        return iter(['{"done": true, "sources": []}'])

    monkeypatch.setattr(orchestrator.rag, "answer_question", fake_standard)
    list(orchestrator.run_enhanced("问题", "admin", None, {}))

    assert observed["route"] == {
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "fallback": False,
    }


def test_cyclic_dependency_plan_falls_back_to_standard(monkeypatch):
    """互相依赖的无效环不能冒充顺序依赖进入增强链路。"""
    plan = _dependent_plan()
    plan["sub_questions"][0]["depends_on"] = 2
    trace: dict = {}
    monkeypatch.setattr(orchestrator, "plan_question", lambda *a, **k: plan)
    monkeypatch.setattr(
        orchestrator.rag,
        "answer_question",
        lambda *a, **k: iter(
            ['{"token": "标准回答"}', '{"done": true, "sources": []}']
        ),
    )

    def forbidden_sub_answers(*args, **kwargs):
        raise AssertionError("循环依赖计划不得进入子问题作答")

    monkeypatch.setattr(
        orchestrator, "answer_sub_questions", forbidden_sub_answers
    )

    events = [
        json.loads(event)
        for event in orchestrator.run_enhanced("问题", "admin", None, trace)
    ]

    assert "".join(event.get("token", "") for event in events) == "标准回答"
    assert trace["fallback"] is True
    assert trace["fallback_reason"] == "invalid_dependency_plan"
    assert trace["trigger_decision"]["reasons"] == ["invalid_dependency_plan"]


def test_dependent_plan_shares_original_question_evidence_with_synthesis(monkeypatch):
    """真依赖计划只检索一次原问题，全局证据进入子答案、合成、来源与 trace。"""
    plan = _dependent_plan()
    question = "那款电芯的能量密度和循环寿命是多少？"
    global_item = {
        "doc_id": 9,
        "chunk_id": 3,
        "filename": "全局证据.md",
        "domain": "product",
        "chunk_type": "table",
        "start_line": 20,
        "parent_start_line": 20,
        "parent_end_line": 24,
        "text": "全局证据：能量密度 195 Wh/kg，循环寿命 8000 次",
        "matched_text": "能量密度 195 Wh/kg",
    }
    searched: list[str] = []
    answer_calls: list[dict] = []
    synthesis_prompts: list[str] = []

    def fake_search_tool(query):
        searched.append(query)
        return {
            "status": "ok",
            "items": [global_item],
            "retrieval": {"vector_hits": 30, "keyword_hits": 12, "injected": 1},
        }

    monkeypatch.setattr(
        orchestrator.agent_tools,
        "build_knowledge_search",
        lambda *a, **k: fake_search_tool,
    )

    def fake_sub_answers(sub_plan, *args, **kwargs):
        answer_calls.append(kwargs)
        supplied_global = kwargs.get("global_evidence") or []
        results = []
        for item in sub_plan["sub_questions"]:
            result = orchestrator._base_result(item)
            result["answer"] = "SC-300"
            result["coverage"] = "sufficient"
            result["key_entities"] = ["SC-300"]
            local_evidence = [
                {
                    "doc_id": 11,
                    "chunk_id": 2,
                    "parent_start_line": 10,
                    "parent_end_line": 14,
                    "filename": "第一跳证据.md",
                    "domain": "product",
                    "text": "SC-500 配套电芯型号为 SC-300。",
                    "evidence_scope": "sub_question",
                }
            ]
            local_evidence.extend(
                {**entry, "evidence_scope": "global"}
                for entry in supplied_global
            )
            result["evidence"] = local_evidence
            results.append(result)
        return results

    monkeypatch.setattr(orchestrator, "plan_question", lambda *a, **k: plan)
    monkeypatch.setattr(orchestrator, "answer_sub_questions", fake_sub_answers)

    def fake_stream(prompt, **kwargs):
        synthesis_prompts.append(prompt)
        return iter(["答案"])

    monkeypatch.setattr(orchestrator.llm, "stream", fake_stream)
    trace: dict = {}
    events = [
        json.loads(event)
        for event in orchestrator.run_enhanced(question, "admin", None, trace)
    ]

    assert searched == [question]
    assert len(answer_calls) == 2
    assert all(len(call["global_evidence"]) == 1 for call in answer_calls)
    assert "原问题全局证据" in synthesis_prompts[0]
    assert "能量密度 195 Wh/kg" in synthesis_prompts[0]
    assert trace["global_evidence"]["used"] is True
    assert trace["global_evidence"]["count"] == 1
    done = next(event for event in events if event.get("done"))
    assert done["sources"][-1]["filename"] == "全局证据.md"
    assert done["sources"][-1]["sub_question_id"] is None


def test_ungrounded_chain_entity_does_not_trigger_second_hop(monkeypatch):
    """第一跳自称的中间实体若不在其所见证据中，不得填进第二跳查询。"""
    plan = _dependent_plan()
    calls: list[list[int]] = []
    synthesis_prompts: list[str] = []
    monkeypatch.setattr(
        orchestrator.agent_tools,
        "build_knowledge_search",
        lambda *a, **k: lambda query: {
            "status": "ok",
            "items": [
                {
                    "doc_id": 9,
                    "chunk_id": 0,
                    "parent_start_line": 1,
                    "parent_end_line": 2,
                    "filename": "全局证据.md",
                    "domain": "common",
                    "text": "原问题可直接检索到的综合证据。",
                    "evidence_scope": "global",
                }
            ],
            "retrieval": {"injected": 1},
        },
    )
    monkeypatch.setattr(orchestrator, "plan_question", lambda *a, **k: plan)

    def fake_sub_answers(sub_plan, *args, **kwargs):
        ids = [item["id"] for item in sub_plan["sub_questions"]]
        calls.append(ids)
        results = []
        for item in sub_plan["sub_questions"]:
            result = orchestrator._base_result(item)
            result["answer"] = "SC-999"
            result["coverage"] = "sufficient"
            result["key_entities"] = ["SC-999"]
            result["evidence"] = [
                {
                    "doc_id": 1,
                    "chunk_id": 0,
                    "parent_start_line": 1,
                    "parent_end_line": 4,
                    "filename": "供应商目录.md",
                    "domain": "common",
                    "text": "SC-500 的液冷板由瀚川精密热管理有限公司供应。",
                }
            ]
            results.append(result)
        return results

    monkeypatch.setattr(orchestrator, "answer_sub_questions", fake_sub_answers)

    def fake_stream(prompt, **kwargs):
        synthesis_prompts.append(prompt)
        return iter(["综合回答"])

    monkeypatch.setattr(orchestrator.llm, "stream", fake_stream)
    trace: dict = {}
    list(orchestrator.run_enhanced("问题", "admin", None, trace))

    assert calls == [[1]]
    assert trace["rounds"] == 1
    assert trace["trigger_decision"]["unresolved_reasons"] == {
        "2": "entity_not_grounded"
    }
    assert trace["sub_questions"][1]["chain_target_miss"] is True
    assert (
        trace["sub_questions"][1]["error"]
        == "中间实体未在证据中出现，未执行下一跳"
    )
    assert trace["sub_questions"][0]["entity_validation"]["accepted"] == []
    assert synthesis_prompts


def test_chain_second_hop_without_local_target_evidence_is_marked_miss(monkeypatch):
    """第二跳只有全局证据或覆盖不足时，trace 标记 chain_target_miss。"""
    plan = _dependent_plan()
    calls: list[list[int]] = []
    monkeypatch.setattr(
        orchestrator.agent_tools,
        "build_knowledge_search",
        lambda *a, **k: lambda query: {"status": "empty", "items": [], "retrieval": {}},
    )
    monkeypatch.setattr(orchestrator, "plan_question", lambda *a, **k: plan)

    def fake_sub_answers(sub_plan, *args, **kwargs):
        ids = [item["id"] for item in sub_plan["sub_questions"]]
        calls.append(ids)
        results = []
        for item in sub_plan["sub_questions"]:
            result = orchestrator._base_result(item)
            result["answer"] = "SC-300"
            result["coverage"] = "sufficient" if item["id"] == 1 else "missing"
            result["key_entities"] = ["SC-300"]
            result["evidence"] = [
                {
                    "doc_id": 1,
                    "chunk_id": 0,
                    "parent_start_line": 1,
                    "parent_end_line": 2,
                    "filename": "第一跳证据.md",
                    "domain": "product",
                    "text": "第一跳证据：配套电芯型号为 SC-300",
                }
            ]
            results.append(result)
        return results

    monkeypatch.setattr(orchestrator, "answer_sub_questions", fake_sub_answers)
    monkeypatch.setattr(orchestrator.llm, "stream", lambda *a, **k: iter(["回答"]))
    trace: dict = {}
    list(orchestrator.run_enhanced("问题", "admin", None, trace))

    assert calls == [[1], [2]]
    assert trace["sub_questions"][1]["pool"] == "chain"
    assert trace["sub_questions"][1]["chain_target_miss"] is True
    assert trace["trigger_decision"]["chain_target_miss_ids"] == [2]


def test_chain_sufficient_answer_without_target_number_is_marked_miss(monkeypatch):
    """第二跳即使自报充分且有本地证据，缺少目标里的 25℃ 数字也不能算命中。"""
    plan = _dependent_plan()
    monkeypatch.setattr(
        orchestrator.agent_tools,
        "build_knowledge_search",
        lambda *a, **k: lambda query: {"status": "empty", "items": [], "retrieval": {}},
    )
    monkeypatch.setattr(
        orchestrator, "plan_question", lambda *a, **k: plan
    )

    def fake_sub_answers(sub_plan, *args, **kwargs):
        results = []
        for item in sub_plan["sub_questions"]:
            result = orchestrator._base_result(item)
            result["answer"] = "SC-300"
            result["coverage"] = "sufficient"
            result["key_entities"] = ["SC-300"]
            result["evidence"] = [
                {
                    "doc_id": 1,
                    "chunk_id": 0,
                    "parent_start_line": 1,
                    "parent_end_line": 2,
                    "filename": "证据.md",
                    "domain": "product",
                    "text": "第一跳证据：配套电芯型号为 SC-300。",
                    "evidence_scope": "sub_question",
                }
            ]
            results.append(result)
        return results

    monkeypatch.setattr(orchestrator, "answer_sub_questions", fake_sub_answers)
    monkeypatch.setattr(
        orchestrator.rag,
        "answer_question",
        lambda *a, **k: iter(
            ['{"token": "标准回答"}', '{"done": true, "sources": []}']
        ),
    )

    def forbidden_synthesis(*args, **kwargs):
        raise AssertionError("目标缺失且无全局证据时不得直接合成")

    monkeypatch.setattr(orchestrator.llm, "stream", forbidden_synthesis)
    trace: dict = {}
    events = [
        json.loads(event)
        for event in orchestrator.run_enhanced("问题", "admin", None, trace)
    ]

    assert trace["sub_questions"][1]["pool"] == "chain"
    assert trace["sub_questions"][1]["chain_target_miss"] is True
    assert trace["sub_questions"][1]["chain_target_missing_anchors"] == ["25"]
    assert trace["trigger_decision"]["chain_target_miss_ids"] == [2]
    assert "".join(event.get("token", "") for event in events) == "标准回答"
    assert trace["fallback"] is True
    assert trace["fallback_reason"] == "chain_target_miss"


def test_chain_triggers_round_two_even_when_round_one_succeeds(monkeypatch, client):
    """链式问题的第二跳由 depends_on 占位符驱动，与第一轮覆盖是否充分无关。"""
    monkeypatch.setattr(
        llm, "get_active_provider", lambda: SimpleNamespace(agent_capable=True)
    )
    plan = {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": [
            {
                "id": 1,
                "query": "SC-500 工商业储能一体柜 配套 电芯 型号",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": None,
            },
            {
                "id": 2,
                "query": "{1} 单体质量能量密度 25℃ 循环寿命",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": 1,
            },
        ],
        "truncated": 0,
        "fallback": False,
    }
    monkeypatch.setattr(
        orchestrator, "plan_question", lambda q, history=None, **k: plan
    )
    monkeypatch.setattr(
        orchestrator,
        "answer_sub_questions",
        lambda sub_plan, *a, **k: [
            {
                "id": item["id"],
                "query": item["query"],
                "source": item["source"],
                "pool": item.get("pool"),
                "answer": "SC-300",
                "coverage": "sufficient",
                "evidence_ids": [],
                "key_entities": ["SC-300"],
                    "evidence": [
                        {
                            "doc_id": 1,
                            "chunk_id": 0,
                            "parent_start_line": 1,
                            "parent_end_line": 2,
                            "filename": "第一跳证据.md",
                            "domain": "product",
                            "text": "第一跳证据：配套电芯型号为 SC-300",
                        }
                    ],
                "retrieval": [],
                "order": None,
                "error": None,
            }
            for item in sub_plan["sub_questions"]
        ],
    )
    monkeypatch.setattr(orchestrator.llm, "stream", lambda *a, **k: iter(["答"]))

    token = _login(client)
    conversation_id = _new_conversation(client, token)
    resp = client.post(
        "/api/chat",
        headers=_headers(token),
        json={
            "conversation_id": conversation_id,
            "mode": "enhanced",
            "stream": True,
            "question": "为 SC-500 供电的那款电芯，它的单体质量能量密度和 25℃ 循环寿命分别是多少？",
        },
    )
    body = resp.get_data(as_text=True)
    assert '"follow_up": true' in body

    messages = client.get(
        f"/api/conversations/{conversation_id}/messages", headers=_headers(token)
    ).get_json()
    trace = messages[1]["trace"]
    assert trace["rounds"] == 2
    assert trace["round_two_sub_questions"] == 1
    assert (
        trace["sub_questions"][1]["query"]
        == "SC-300 单体质量能量密度 25℃ 循环寿命"
    )
    assert trace["budgets"]["chain_limit"] > 0
    assert trace["sub_questions"][1]["pool"] == "chain"
    assert trace["sub_questions"][1]["chain_target_miss"] is False
    assert trace["trigger_decision"]["chain_target_miss_ids"] == []


# ── 编排层失败语义与预算（设计文档 2.6 / 7.8）─────────────────────────────


def _consume(monkeypatch, plan, sub_results, *, question="问题", role="admin",
             stream_impl=None, trace=None):
    """直接消费 run_enhanced 事件流（不经 HTTP），用于失败分支测试。"""
    monkeypatch.setattr(
        orchestrator, "plan_question", lambda q, history=None, **k: plan
    )
    monkeypatch.setattr(
        orchestrator,
        "answer_sub_questions",
        lambda *args, **kwargs: [dict(item) for item in sub_results],
    )
    if stream_impl is not None:
        monkeypatch.setattr(orchestrator.llm, "stream", stream_impl)
    events = [json.loads(event) for event in orchestrator.run_enhanced(
        question,
        role,
        None,
        trace,
        routing_policy=orchestrator.ROUTING_LEGACY_PARALLEL,
    )]
    return events


def _order_denied_plan():
    """构造「只有一个订单子问题」的规划（用于验证越权短路）。"""
    return {
        "needs_decomposition": True,
        "intent": "order",
        "filters": {},
        "aggregation": None,
        "sub_questions": [
            {
                "id": 1,
                "query": "DD20260315004",
                "source": "order",
                "filters": {"order_no": "DD20260315004"},
                "aggregation": None,
                "depends_on": None,
            }
        ],
        "truncated": 0,
        "fallback": False,
    }


def test_all_order_denied_returns_fixed_answer_without_llm(monkeypatch):
    """越权订单：不调用任何 LLM，直接给固定话术（设计文档 2.6 安全约定）。"""
    plan = _order_denied_plan()
    denied = orchestrator._base_result(plan["sub_questions"][0])
    denied["order"] = {
        "status": "denied",
        "rows": [],
        "aggregation": None,
        "truncated": False,
    }

    def forbidden(*args, **kwargs):
        """替身：一旦被调用即说明越权保护失效。"""
        raise AssertionError("全部订单子问题被拒绝时不得调用 LLM")

    trace: dict = {}
    events = _consume(
        monkeypatch, plan, [denied], role="employee", stream_impl=forbidden, trace=trace
    )
    text = "".join(event["token"] for event in events if "token" in event)
    assert text == order_qa.ORDER_FORBIDDEN_ANSWER
    assert [event for event in events if event.get("done")][0]["sources"] == []
    assert trace["fallback_reason"] == "order_denied"


def test_all_sub_answers_failed_falls_back_to_standard(monkeypatch):
    """全部子问题作答失败：退回标准模式单跳一次，并显式说明（设计文档 2.6）。"""
    plan = _plan()
    failed = orchestrator._base_result(plan["sub_questions"][0])
    failed["error"] = "上游失败"
    monkeypatch.setattr(
        orchestrator.rag,
        "answer_question",
        lambda *args, **kwargs: iter(
            ['{"token": "标准回答"}', '{"done": true, "sources": []}']
        ),
    )

    def forbidden(*args, **kwargs):
        """替身：全部子答案失败时不应进入合成调用。"""
        raise AssertionError("全部子答案失败时不应进入合成调用")

    trace: dict = {}
    events = _consume(
        monkeypatch, plan, [failed], stream_impl=forbidden, trace=trace
    )
    text = "".join(event["token"] for event in events if "token" in event)
    assert orchestrator.SUB_ANSWER_FALLBACK_PREFIX in text
    assert "标准回答" in text
    assert trace["fallback"] is True
    assert trace["fallback_reason"] == "sub_answers_failed"


def test_decomposition_without_sub_questions_falls_back(monkeypatch):
    """规划说要拆解却给出空列表：按规划失败退回标准模式，不得带空证据合成。"""
    plan = {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": [],
        "truncated": 0,
        "fallback": False,
    }
    monkeypatch.setattr(
        orchestrator.rag,
        "answer_question",
        lambda *args, **kwargs: iter(['{"token": "标准回答"}']),
    )

    def forbidden(*args, **kwargs):
        """替身：空子问题列表不得进入合成调用。"""
        raise AssertionError("空子问题列表不得进入合成调用")

    trace: dict = {}
    events = _consume(monkeypatch, plan, [], stream_impl=forbidden, trace=trace)
    text = "".join(event["token"] for event in events if "token" in event)
    assert orchestrator.PLANNER_FALLBACK_PREFIX in text
    assert "标准回答" in text
    assert trace["fallback_reason"] == "planner_failed"


def test_total_budget_exhausted_skips_round_two(monkeypatch):
    """第一轮耗尽整轮预算：跳过补充检索、缺项显式落库（AGENT_TOTAL_BUDGET）。"""
    clock = {"t": 1000.0}
    monkeypatch.setattr(orchestrator.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(Config, "AGENT_TOTAL_BUDGET", 100)
    plan = {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": [
            {
                "id": 1,
                "query": "SC-500 配套电芯 型号",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": None,
            },
            {
                "id": 2,
                "query": "{1} 循环寿命",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": 1,
            },
        ],
        "truncated": 0,
        "fallback": False,
    }

    def answer(*args, **kwargs):
        """替身：返回一个成功的子问题结果，同时把假时钟推到预算之外。"""
        clock["t"] = 2000.0  # 第一轮把 100s 预算耗尽
        item = orchestrator._base_result(plan["sub_questions"][0])
        item["answer"] = "SC-300"
        item["coverage"] = "sufficient"
        item["key_entities"] = ["SC-300"]
        item["evidence"] = [
            {
                "doc_id": 1,
                "chunk_id": 0,
                "parent_start_line": 1,
                "parent_end_line": 2,
                "filename": "第一跳证据.md",
                "domain": "product",
                "text": "第一跳证据：配套电芯型号为 SC-300",
            }
        ]
        return [item]

    monkeypatch.setattr(
        orchestrator, "plan_question", lambda q, history=None, **k: plan
    )
    monkeypatch.setattr(orchestrator, "answer_sub_questions", answer)
    monkeypatch.setattr(
        orchestrator.agent_tools,
        "build_knowledge_search",
        lambda *args, **kwargs: lambda query: {
            "status": "ok",
            "items": [
                {
                    "doc_id": 9,
                    "chunk_id": 0,
                    "parent_start_line": 1,
                    "parent_end_line": 2,
                    "filename": "global.md",
                    "domain": "product",
                    "text": "原问题全局证据",
                    "evidence_scope": "global",
                }
            ],
            "retrieval": {"injected": 1},
        },
    )
    monkeypatch.setattr(orchestrator.llm, "stream", lambda *a, **k: iter(["答"]))

    trace: dict = {}
    events = [
        json.loads(event)
        for event in orchestrator.run_enhanced("问题", "admin", None, trace)
    ]
    follow_ups = [
        event
        for event in events
        if event.get("stage") == "sub_answer" and event.get("follow_up")
    ]
    assert follow_ups and follow_ups[0]["error"] == "超出整轮时间预算，未执行补充检索"
    assert trace["budget_exhausted"] is True
    assert trace["round_two_sub_questions"] == 1
    assert trace["timings"]["total_budget_s"] == 100


def test_trace_records_model_timings_and_usage(monkeypatch):
    """trace 补齐模型 id、每步耗时与 token 用量（设计文档 7.8）。"""
    plan = _plan()
    plan["usage"] = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
    item = _sub_results()[0]
    item["usage"] = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    item["elapsed_ms"] = 1234

    def fake_stream(prompt, **kwargs):
        """替身：往 usage 出口写入用量并返回一个 token，验证 trace 采集。"""
        kwargs["usage"].update(
            {"prompt_tokens": 500, "completion_tokens": 50, "total_tokens": 550}
        )
        return iter(["答"])

    trace: dict = {}
    _consume(monkeypatch, plan, [item], stream_impl=fake_stream, trace=trace)

    assert trace["model"]["id"] == llm.get_active_provider().id
    assert trace["model"]["model"]
    assert trace["timings"]["plan_ms"] >= 0
    assert trace["timings"]["synthesis_ms"] >= 0
    assert trace["usage"]["plan"]["total_tokens"] == 12
    assert trace["usage"]["synthesis"]["total_tokens"] == 550
    assert trace["usage"]["sub_answers"][0]["usage"]["total_tokens"] == 120
    assert trace["sub_questions"][0]["elapsed_ms"] == 1234
