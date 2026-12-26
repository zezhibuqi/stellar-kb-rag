"""E4 harness 离线单测；不访问真实 API。"""

from __future__ import annotations

import json
import tempfile
import gc
import time
from pathlib import Path

import llm
from experiments import run_e4


def test_frozen_e4_dataset_and_selections():
    rows = run_e4.load_json(run_e4.DATASET_PATH)
    run_e4.validate_dataset(
        rows,
        run_e4.file_sha256(run_e4.DATASET_PATH),
        run_e4.file_sha256(run_e4.MANIFEST_PATH),
    )
    assert len(rows) == 15
    assert len(run_e4.select_b_questions(rows)) == 11
    assert [row["id"] for row in run_e4.select_c_questions(rows)] == [
        "v2-fin-t01",
        "v2-fin-t02",
        "v2-fin-t03",
    ]


def test_context_metrics_distinguish_chunk_and_expanded_context():
    item = {
        "answer_must_contain": ["350元/天"],
        "required_all": ["一线 350 元/天", "二线 250 元/天"],
    }
    items = [
        {
            "matched_text": "一线 350 元/天",
            "text": "一线 350 元/天\n二线 250 元/天",
        }
    ]
    chunk = run_e4.context_metrics(items, item, "matched_text")
    expanded = run_e4.context_metrics(items, item, "text")
    assert chunk["hit_at_5"] is True
    assert chunk["required_all_coverage"] == 0.5
    assert expanded["required_all_coverage"] == 1.0
    assert expanded["injected_chars"] > chunk["injected_chars"]


def test_local_index_builds_and_retrieves_without_main_collection(monkeypatch):
    content = "# 标题\n\n| 项目 | 值 |\n|---|---|\n| 一线 | 350 |\n| 二线 | 250 |\n"
    documents = [
        {
            "doc_id": 999,
            "filename": "demo.md",
            "domain": "common",
            "content": content,
        }
    ]

    def fake_embed(texts):
        return [[1.0, float(len(text) % 17)] for text in texts]

    class FakeReranker:
        def __init__(self, top_n=5):
            self.top_n = top_n

        def compress_documents(self, documents, query):
            return list(documents)[: self.top_n]

    monkeypatch.setattr(run_e4, "SiliconFlowReranker", FakeReranker)
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
        root = Path(directory) / "e4_tmp"
        index = run_e4.LocalVectorIndex(
            root,
            "e4_test_demo",
            documents,
            chunk_size=1024,
            embedder=fake_embed,
        )
        stats = index.build()
        assert stats["documents"] == 1
        assert stats["chunks"] >= 1
        result = index.retrieve("一线标准", pacer=run_e4.Pacer(0))
        assert result["items"]
        assert result["items"][0]["doc_id"] == 999
        assert "350" in result["items"][0]["text"]
        index.close()
        del index
        gc.collect()
        time.sleep(0.05)


def test_generate_answer_streams_real_usage_contract_with_fake_llm(monkeypatch):
    def fake_stream(prompt, temperature=None, max_tokens=None, usage=None):
        assert temperature == 0.0
        yield "答"
        yield "案"
        usage.update(
            {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
        )

    monkeypatch.setattr(llm, "stream", fake_stream)
    result = run_e4.generate_answer("问题", "上下文")
    assert result["answer"] == "答案"
    assert result["error"] is None
    assert result["usage"]["total_tokens"] == 7
    assert result["llm_calls"] == 1
    assert result["timings"]["ttft_ms"] is not None


def test_apply_review_overrides_auto_grade():
    record = {
        "part": "A",
        "condition": "expanded_evidence",
        "question_id": "q1",
        "auto_grade": 3,
        "auto_grade_reason": "格式差异",
    }
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
        path = Path(directory) / "manual_review.json"
        path.write_text(
            json.dumps(
                {
                    "items": {
                        "A|expanded_evidence|q1": {
                            "final_grade": 4,
                            "reason": "逐题确认要点齐全",
                        }
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        rows = run_e4.apply_review([record], path)
    assert rows[0]["grade"] == 4
    assert rows[0]["reviewed"] is True
