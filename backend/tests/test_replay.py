"""E3 受控回放：完全相同请求复用一次真实 LLM 输出，不同请求仍实际调用。"""

import llm
from experiments.replay import LLMResponseCache, ReplayInstrumentation


def test_identical_json_requests_replay_value_and_usage(monkeypatch):
    calls = []

    def fake_invoke_json(prompt, temperature=0.0, max_tokens=None, usage=None):
        calls.append(prompt)
        usage.update(
            {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}
        )
        return {"items": [prompt]}

    monkeypatch.setattr(llm, "invoke_json", fake_invoke_json)
    cache = LLMResponseCache()

    first_usage = {}
    with ReplayInstrumentation(cache) as first:
        first_value = llm.invoke_json("同一提示", usage=first_usage)
    second_usage = {}
    with ReplayInstrumentation(cache) as second:
        second_value = llm.invoke_json("同一提示", usage=second_usage)

    assert calls == ["同一提示"]
    assert first_value == second_value == {"items": ["同一提示"]}
    assert first_value is not second_value
    assert first_usage == second_usage
    assert second_usage["total_tokens"] == 14
    assert first.snapshot()[0]["cache_hit"] is False
    assert second.snapshot()[0]["cache_hit"] is True
    assert second.snapshot()[0]["synthetic"] is True
    assert cache.stats() == {"entries": 1, "hits": 1, "misses": 1}


def test_identical_stream_replays_tokens_and_usage(monkeypatch):
    calls = []

    def fake_stream(prompt, temperature=None, max_tokens=None, usage=None):
        calls.append(prompt)
        usage.update(
            {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}
        )
        yield "答"
        yield "案"

    monkeypatch.setattr(llm, "stream", fake_stream)
    cache = LLMResponseCache()
    sink = {}
    with ReplayInstrumentation(cache):
        first = list(llm.stream("同一提示", usage={}))
    with ReplayInstrumentation(cache) as second:
        second_tokens = list(llm.stream("同一提示", usage=sink))

    assert calls == ["同一提示"]
    assert first == second_tokens == ["答", "案"]
    assert sink["total_tokens"] == 10
    assert second.snapshot()[0]["cache_hit"] is True
    assert second.snapshot()[0]["usage"]["total_tokens"] == 10


def test_different_prompt_is_not_replayed(monkeypatch):
    calls = []

    def fake_invoke_json(prompt, temperature=0.0, max_tokens=None, usage=None):
        calls.append(prompt)
        usage.update({"total_tokens": len(prompt)})
        return {"value": prompt}

    monkeypatch.setattr(llm, "invoke_json", fake_invoke_json)
    cache = LLMResponseCache()
    with ReplayInstrumentation(cache):
        llm.invoke_json("甲", usage={})
        llm.invoke_json("乙", usage={})
    assert calls == ["甲", "乙"]
    assert cache.stats() == {"entries": 2, "hits": 0, "misses": 2}
