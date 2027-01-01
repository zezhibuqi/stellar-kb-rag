"""E3 第二轮触发开关：默认显式行为与 coverage_only 对照。"""

import json

import orchestrator


def _plan(*, pending: bool = True) -> dict:
    sub_questions = [
        {
            "id": 1,
            "query": "SC-500 配套电芯型号",
            "source": "knowledge",
            "filters": {},
            "aggregation": None,
            "depends_on": None,
        }
    ]
    if pending:
        sub_questions.append(
            {
                "id": 2,
                "query": "{1} 循环寿命",
                "source": "knowledge",
                "filters": {},
                "aggregation": None,
                "depends_on": 1,
            }
        )
    return {
        "needs_decomposition": True,
        "intent": "knowledge",
        "filters": {},
        "aggregation": None,
        "sub_questions": sub_questions,
        "truncated": 0,
        "fallback": False,
    }


def _run(monkeypatch, plan, *, first_coverage="sufficient", **kwargs):
    """用真实 run_enhanced 控制流消费替身子答案，记录第二批处理的编号。"""
    calls: list[list[int]] = []
    kwargs.setdefault("routing_policy", orchestrator.ROUTING_LEGACY_PARALLEL)
    monkeypatch.setattr(
        orchestrator, "plan_question", lambda q, history=None, **k: plan
    )

    def fake_answer(sub_plan, *args, **call_kwargs):
        ids = [item["id"] for item in sub_plan["sub_questions"]]
        calls.append(ids)
        results = []
        for item in sub_plan["sub_questions"]:
            result = orchestrator._base_result(item)
            result["answer"] = "SC-300"
            result["coverage"] = first_coverage if item["id"] == 1 else "sufficient"
            if item["id"] == 1:
                result["key_entities"] = ["SC-300"]
            result["evidence"] = [
                {
                    "doc_id": 1,
                    "chunk_id": 0,
                    "parent_start_line": 1,
                    "parent_end_line": 2,
                    "filename": "fixture.md",
                    "domain": "product",
                    "text": "SC-300 循环寿命证据",
                    "evidence_scope": "sub_question",
                }
            ]
            results.append(result)
        return results

    monkeypatch.setattr(orchestrator, "answer_sub_questions", fake_answer)
    monkeypatch.setattr(orchestrator.llm, "stream", lambda *a, **k: iter(["答案"]))
    trace: dict = {}
    events = [
        json.loads(event)
        for event in orchestrator.run_enhanced(
            "问题", "admin", None, trace, **kwargs
        )
    ]
    return calls, events, trace


def test_default_explicit_rule_runs_pending_chain_and_records_trace(monkeypatch):
    """默认参数保持现行行为：依赖型第二跳进入链式池并触发第二轮。"""
    calls, events, trace = _run(monkeypatch, _plan())

    assert calls == [[1], [2]]
    assert trace["rounds"] == 2
    assert trace["round_two_sub_questions"] == 1
    assert trace["sub_questions"][1]["pool"] == orchestrator.POOL_CHAIN
    decision = trace["trigger_decision"]
    assert decision["rule"] == "explicit"
    assert decision["effective"] == {"chain_pool": True, "gap_pool": True}
    assert decision["triggered"] is True
    assert decision["reasons"] == ["explicit_dependency"]
    assert decision["matched_pools"] == [orchestrator.POOL_CHAIN]
    assert decision["pending_dependency_ids"] == [2]
    assert decision["ignored_dependency_ids"] == []
    assert decision["scheduled_sub_questions"] == 1
    assert decision["executed_sub_questions"] == 1
    assert any(event.get("follow_up") for event in events)


def test_coverage_only_ignores_pending_dependency_when_first_round_is_sufficient(
    monkeypatch,
):
    """Before：待定依赖不等于 coverage 缺口，充分率足够时不得触发第二跳。"""
    calls, _, trace = _run(
        monkeypatch,
        _plan(),
        trigger_rule=orchestrator.TRIGGER_RULE_COVERAGE_ONLY,
        enable_chain_pool=True,
        enable_gap_pool=True,
    )

    assert calls == [[1]]
    assert trace["rounds"] == 1
    assert trace["round_two_sub_questions"] == 0
    decision = trace["trigger_decision"]
    assert decision["effective"] == {"chain_pool": False, "gap_pool": True}
    assert decision["triggered"] is False
    assert decision["reasons"] == []
    assert decision["matched_pools"] == []
    assert decision["pending_dependency_ids"] == [2]
    assert decision["ignored_dependency_ids"] == [2]


def test_coverage_only_still_runs_gap_pool_for_partial_coverage(monkeypatch):
    """Before 唯一保留的触发源是 coverage=partial/missing。"""
    calls, _, trace = _run(
        monkeypatch,
        _plan(),
        first_coverage="partial",
        trigger_rule=orchestrator.TRIGGER_RULE_COVERAGE_ONLY,
        enable_chain_pool=True,
        enable_gap_pool=True,
    )

    assert calls == [[1], [2]]
    decision = trace["trigger_decision"]
    assert decision["triggered"] is True
    assert decision["reasons"] == ["coverage_gap"]
    assert decision["matched_pools"] == [orchestrator.POOL_GAP]
    assert decision["unresolved_coverage_ids"] == [1]
    assert trace["sub_questions"][1]["pool"] == orchestrator.POOL_GAP


def test_explicit_rule_respects_individual_pool_switches(monkeypatch):
    """显式规则下两个池可分别关闭，不会换一种原因偷偷触发。"""
    chain_calls, _, chain_trace = _run(
        monkeypatch,
        _plan(),
        enable_chain_pool=False,
        enable_gap_pool=True,
    )
    assert chain_calls == [[1]]
    assert chain_trace["trigger_decision"]["triggered"] is False
    assert chain_trace["trigger_decision"]["ignored_dependency_ids"] == [2]

    gap_calls, _, gap_trace = _run(
        monkeypatch,
        _plan(pending=False),
        first_coverage="partial",
        enable_chain_pool=True,
        enable_gap_pool=False,
    )
    assert gap_calls == [[1]]
    assert gap_trace["trigger_decision"]["triggered"] is False
    assert gap_trace["trigger_decision"]["unresolved_coverage_ids"] == [1]
    assert gap_trace["trigger_decision"]["matched_pools"] == []


def test_unknown_trigger_rule_is_rejected(monkeypatch):
    """拼错实验开关时显式失败，不能运行成另一条触发规则。"""
    monkeypatch.setattr(orchestrator, "plan_question", lambda *a, **k: _plan())
    try:
        list(
            orchestrator.run_enhanced(
                "问题", "admin", trigger_rule="coverage-only"
            )
        )
    except ValueError as exc:
        assert "trigger_rule" in str(exc)
    else:
        raise AssertionError("未知 trigger_rule 必须抛错")


def test_arithmetic_switch_reaches_runtime_synthesis_prompt(monkeypatch):
    """run_enhanced 的实验开关必须真正进入流式合成提示词。"""
    captured = {}

    def fake_stream(prompt, **kwargs):
        captured["prompt"] = prompt
        return iter(["答"])

    monkeypatch.setattr(orchestrator, "plan_question", lambda *a, **k: _plan(pending=False))
    monkeypatch.setattr(
        orchestrator,
        "answer_sub_questions",
        lambda *a, **k: [
            dict(
                orchestrator._base_result(_plan(pending=False)["sub_questions"][0]),
                answer="原值",
                coverage="sufficient",
            )
        ],
    )
    monkeypatch.setattr(orchestrator.llm, "stream", fake_stream)
    list(
        orchestrator.run_enhanced(
            "差值是多少？",
            "admin",
            allow_derived_arithmetic=True,
            routing_policy=orchestrator.ROUTING_LEGACY_PARALLEL,
        )
    )
    assert "基本算术并给出结果" in captured["prompt"]

