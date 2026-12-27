"""E2 前的兼容改动：标准模式显式采集 usage，默认返回契约保持不变。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import llm
import rag


def test_invoke_records_usage_only_when_sink_is_supplied(monkeypatch):
    """非流式生成沿用可选 usage 出口；默认调用不增加字段或参数。"""
    calls: list[dict] = []

    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="回答"))],
            usage=SimpleNamespace(
                prompt_tokens=12, completion_tokens=3, total_tokens=15
            ),
        )

    fake = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    monkeypatch.setattr(llm, "get_client", lambda provider=None: fake)

    sink: dict = {}
    assert llm.invoke("问题", usage=sink) == "回答"
    assert sink == {
        "prompt_tokens": 12,
        "completion_tokens": 3,
        "total_tokens": 15,
    }
    assert llm.invoke("问题") == "回答"


def test_prefixed_answer_default_shapes_do_not_expose_usage(monkeypatch):
    """未显式请求 usage 时，非流式结果和流式 done 事件都保持旧结构。"""
    monkeypatch.setattr(rag.llm, "invoke", lambda prompt: "回答")
    result = rag._prefixed_llm_answer("", "问题", [], stream=False)
    assert result == {"answer": "回答", "sources": []}

    def fake_stream(prompt):
        yield "答"
        yield "案"

    monkeypatch.setattr(rag.llm, "stream", fake_stream)
    events = [
        json.loads(item)
        for item in rag._prefixed_llm_answer("", "问题", [], stream=True)
    ]
    assert events == [
        {"token": "答"},
        {"token": "案"},
        {"done": True, "sources": []},
    ]


def test_prefixed_answer_non_stream_forwards_and_returns_usage(monkeypatch):
    captured: dict = {}

    def fake_invoke(prompt, usage=None):
        captured["prompt"] = prompt
        captured["sink"] = usage
        usage.update(
            {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}
        )
        return "回答"

    monkeypatch.setattr(rag.llm, "invoke", fake_invoke)
    sink: dict = {}
    result = rag._prefixed_llm_answer(
        "提示", "问题", [{"doc_id": 1}], stream=False, usage=sink
    )
    assert captured["sink"] is sink
    assert sink["total_tokens"] == 9
    assert result["answer"] == "提示\n\n回答"
    assert result["sources"] == [{"doc_id": 1}]
    assert result["usage"] == sink


def test_prefixed_answer_stream_forwards_usage_and_emits_done_usage(monkeypatch):
    def fake_stream(prompt, usage=None):
        yield "答"
        usage.update(
            {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15}
        )

    monkeypatch.setattr(rag.llm, "stream", fake_stream)
    sink: dict = {}
    events = [
        json.loads(item)
        for item in rag._prefixed_llm_answer(
            "", "问题", [], stream=True, usage=sink
        )
    ]
    assert events == [
        {"token": "答"},
        {
            "done": True,
            "sources": [],
            "usage": {
                "prompt_tokens": 11,
                "completion_tokens": 4,
                "total_tokens": 15,
            },
        },
    ]
    assert sink == events[-1]["usage"]


def test_answer_question_forwards_usage_to_generation_path(monkeypatch):
    captured: dict = {}
    sink: dict = {}
    monkeypatch.setattr(
        rag.order_qa,
        "route_question",
        lambda question, history=None, **kwargs: {"intent": "knowledge"},
    )
    monkeypatch.setattr(
        rag,
        "hybrid_search_with_permission",
        lambda question, role: [
            {
                "filename": "f.md",
                "domain": "common",
                "doc_id": 1,
                "chunk_id": 2,
                "chunk_type": "text",
                "start_line": 1,
                "matched_text": "证据",
                "text": "证据",
            }
        ],
    )

    def fake_prefixed(
        prefix, prompt, sources, stream, temperature=None, usage=None, provider=None
    ):
        captured["usage"] = usage
        return {"answer": "回答", "sources": sources, "usage": usage}

    monkeypatch.setattr(rag, "_prefixed_llm_answer", fake_prefixed)
    result = rag.answer_question("问题", user_role="admin", usage=sink)
    assert captured["usage"] is sink
    assert result["usage"] is sink


def test_fixed_answer_exposes_empty_usage_only_on_request():
    plain = rag._fixed_answer("固定回答", [], stream=False)
    assert plain == {"answer": "固定回答", "sources": []}
    sink = {}
    with_usage = rag._fixed_answer("固定回答", [], stream=False, usage=sink)
    assert with_usage["usage"] == {}
