"""E3-A 固定计划的离线结构/机制断言。"""

import json
from pathlib import Path

import orchestrator
from experiments import run_e3a


def _plans():
    return json.loads(Path(run_e3a.PLANS_PATH).read_text(encoding="utf-8"))["plans"]


def test_fixed_plan_set_is_eight_dependencies_and_four_parallel():
    plans = _plans()
    assert len(plans) == 12
    assert sum(p["kind"] == "sequential_dependency" for p in plans) == 8
    assert sum(p["kind"] == "multi_fact_parallel" for p in plans) == 4
    assert len({p["id"] for p in plans}) == 12
    for plan in plans:
        dependent = [q for q in plan["sub_questions"] if q.get("depends_on")]
        if plan["kind"] == "sequential_dependency":
            assert len(dependent) == 1
            assert dependent[0]["depends_on"] == 1
            assert "{1}" in dependent[0]["query"]
            assert "{" not in dependent[0]["filled_query"]
            assert plan["intermediate_entity"]
        else:
            assert not dependent
            assert all(q.get("fixed_key_entities") == [] for q in plan["sub_questions"])
        for sub in plan["sub_questions"]:
            assert sub["gold_evidence"]
            assert all(
                isinstance(ref["doc_id"], int) and isinstance(ref["chunk_id"], int)
                for ref in sub["gold_evidence"]
            )


def test_fixture_builder_uses_only_first_round_subquestions(monkeypatch):
    monkeypatch.setattr(
        run_e3a,
        "_evidence",
        lambda ref: {
            "doc_id": ref["doc_id"],
            "chunk_id": ref["chunk_id"],
            "parent_start_line": 1,
            "parent_end_line": 2,
            "filename": "fixture.md",
            "text": "fixture",
        },
    )
    plan = next(p for p in _plans() if p["id"] == "A-D01")
    fixtures = run_e3a._fixture_results(plan)
    assert len(fixtures) == 1
    assert fixtures[0]["id"] == 1
    assert fixtures[0]["key_entities"] == ["储能系统运维与检修手册"]
    assert fixtures[0]["coverage"] == "sufficient"
    assert "usage" in fixtures[0] and fixtures[0]["usage"] == {}


def test_mechanism_fields_require_filled_query_and_target_chunk():
    plan = next(p for p in _plans() if p["id"] == "A-D01")
    good = {
        "sub_questions": [
            {
                "pool": "chain",
                "query": "储能系统运维与检修手册 液冷系统检查周期",
                "evidence": [{"doc_id": 52, "chunk_id": 3}],
            }
        ]
    }
    fields = run_e3a._mechanism_fields(plan, good)
    assert fields["chain_scheduled"] == 1
    assert fields["placeholder_filled"] is True
    assert fields["target_evidence_hit"] is True

    bad = {
        "sub_questions": [
            {
                "pool": "chain",
                "query": "{1} 液冷系统检查周期",
                "evidence": [{"doc_id": 52, "chunk_id": 0}],
            }
        ]
    }
    fields = run_e3a._mechanism_fields(plan, bad)
    assert fields["placeholder_filled"] is False
    assert fields["target_evidence_hit"] is False


def test_fixed_context_returns_fixture_and_marks_state_then_restores(monkeypatch):
    plan = next(p for p in _plans() if p["id"] == "A-D01")
    fixture = {
        "id": 1,
        "query": plan["sub_questions"][0]["query"],
        "source": "knowledge",
        "answer": "储能系统运维与检修手册",
        "coverage": "sufficient",
        "key_entities": ["储能系统运维与检修手册"],
        "evidence": [
            {
                "doc_id": 54,
                "chunk_id": 0,
                "parent_start_line": 1,
                "parent_end_line": 86,
            }
        ],
    }
    original_plan = orchestrator.plan_question
    original_answer = orchestrator.answer_sub_questions
    state = orchestrator.new_evidence_state()
    with run_e3a._fixed_plan_context(plan, [fixture]):
        fixed = orchestrator.plan_question("任意问题")
        assert fixed["sub_questions"][0]["depends_on"] is None
        assert fixed["sub_questions"][1]["depends_on"] == 1
        returned = orchestrator.answer_sub_questions(
            {"sub_questions": fixed["sub_questions"][:1]},
            "任意问题",
            lambda q: {},
            lambda *a: {},
            state=state,
        )
        assert returned[0]["answer"] == "储能系统运维与检修手册"
        assert state["round1"] == 1
    assert orchestrator.plan_question is original_plan
    assert orchestrator.answer_sub_questions is original_answer
