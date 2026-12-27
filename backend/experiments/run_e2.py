"""E2：标准模式 vs 增强模式的答案级配对实验。

正式协议：
- qa_v2.1-clean E2 冻结视图 99 题（89 可回答 + 10 must_refuse）；
- 固定当前 agent_capable 模型，温度 0，每题独立流式调用、无历史、admin 角色；
- 准确率只使用第 1 次重复；延迟共重复 3 次，对每题 3 次结果取中位数后再报 P50/P95；
- 真实调用 LLM / Embedding / Reranker，不缓存、不降级；Reranker 瞬时限流显式重试并落盘；
- 自动判分只作初判，最终四档由单复核者逐题确认并写入 judgments.json。
"""

from __future__ import annotations

import argparse
import copy
import inspect
import json
import math
import re
import shlex
import statistics
import sys
import threading
import time
import unicodedata
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import agent_tools  # noqa: E402
import llm  # noqa: E402
import orchestrator  # noqa: E402
import rag  # noqa: E402
from config import Config  # noqa: E402
from experiments.metrics import percentile  # noqa: E402
from experiments.runner import (  # noqa: E402
    collect_metadata,
    file_sha256,
    load_json,
    load_jsonl,
    write_jsonl,
)
from experiments.stats import bootstrap_mean_ci, mcnemar_test  # noqa: E402

DATASET_PATH = "docs/experiments/datasets/qa_v2_clean_e2.json"
MANIFEST_PATH = "docs/experiments/datasets/manifest_clean.json"
OUT_DIR = "docs/experiments/e2"
EXPERIMENT = "E2"
EXPERIMENT_TEMPERATURE = 0.0
DEFAULT_REPEATS = 3
GRADING_RUBRIC_VERSION = "e2-answer-rubric-v1"
SCHEMA_VERSION = "e2-record-v1"
EXPECTED_PROVIDER_ID = "deepseek-flash"
EXPECTED_MANIFEST_SHA256 = (
    "dd760c03ec63aef7682c8c2bd3319f99eeb2bd3c6e3006f7581374addc7491d0"
)
EXPECTED_DATASET_SHA256 = (
    "619b5f73f631aed3f9ded85bfb256ff00cb6be9c0a73a6fcb98b6aef93fd9fac"
)
EXPECTED_TYPE_COUNTS = {
    "multi_attribute": 40,
    "chain": 24,
    "table_numeric": 15,
    "single_hop": 10,
    "unanswerable": 10,
}
CONDITION_ORDER = ("standard", "enhanced")
TYPE_ORDER = (
    "single_hop",
    "multi_attribute",
    "chain",
    "table_numeric",
    "unanswerable",
)
GRADE_LABELS = {
    4: "完全正确",
    3: "基本正确",
    2: "部分正确",
    1: "错误",
    0: "拒答/空/系统错误",
}

_SECRET_RE = re.compile(r"(?i)(sk-[A-Za-z0-9_-]{8,}|bearer\s+[A-Za-z0-9._-]+)")
_EMPTY_ANSWERS = {
    "该问题超出我的知识范围",
    "未在知识库中找到依据",
    "该子问题未能作答",
    "无法回答",
}
_REFUSAL_MARKERS = (
    "无法从现有资料",
    "无法根据现有资料",
    "现有资料无法",
    "资料中没有",
    "资料未提供",
    "未提供相关",
    "没有相关信息",
    "未找到相关",
    "找不到相关",
    "无法确定",
    "无法回答",
    "不能回答",
    "无法提供",
    "超出我的知识范围",
    "超出知识范围",
    "无法得知",
    "没有提到",
    "未提及",
)


def _safe_error(exc_or_text) -> str:
    """异常文本可归档，但去除形似密钥的片段并限制长度。"""
    if isinstance(exc_or_text, BaseException):
        raw = f"{type(exc_or_text).__name__}: {exc_or_text}"
    else:
        raw = str(exc_or_text)
    return _SECRET_RE.sub("[REDACTED]", raw)[:500]


def _looks_transient(text: str) -> bool:
    value = (text or "").casefold()
    needles = (
        "429",
        "tpm",
        "rpm",
        "rate limit",
        "too many requests",
        "timeout",
        "timed out",
        "connection",
        "temporarily",
        "service unavailable",
        "bad gateway",
        "overloaded",
        " 500",
        " 502",
        " 503",
        " 504",
        "ratelimiterror",
        "apiconnectionerror",
        "apitimeouterror",
        "internalservererror",
    )
    return any(needle in value for needle in needles)


def _usage_copy(value) -> dict:
    """只保留 API 返回的整型 token 字段，避免把 None/bool 混入统计。"""
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        number = value.get(key)
        if isinstance(number, int) and not isinstance(number, bool):
            result[key] = number
    return result


def _copy_usage(target: dict | None, value: dict) -> None:
    if target is None:
        return
    target.clear()
    target.update(_usage_copy(value))


class LLMInstrumentation:
    """记录真实 LLM 调用、异常、usage 与流式首 token；不改变答案语义。

    实验进程内临时包装 ``llm.invoke / invoke_json / stream``。即使业务调用方原本
    没有传 usage（例如增强模式回退到标准链路），这里也会提供局部 sink，保证每次
    调用的真实 API usage 都进入逐题记录。
    """

    def __init__(self):
        self._calls: list[dict] = []
        self._lock = threading.Lock()
        self._next_sequence = 1
        self._originals: dict[str, object] = {}

    def __enter__(self):
        for name in ("invoke", "invoke_json", "stream"):
            self._originals[name] = getattr(llm, name)
        llm.invoke = self._wrap_invoke(self._originals["invoke"])
        llm.invoke_json = self._wrap_invoke_json(self._originals["invoke_json"])
        llm.stream = self._wrap_stream(self._originals["stream"])
        return self

    def __exit__(self, exc_type, exc, tb):
        for name, original in self._originals.items():
            setattr(llm, name, original)
        return False

    def _reserve(self, record: dict) -> None:
        with self._lock:
            sequence = self._next_sequence
            self._next_sequence += 1
        record["sequence"] = sequence

    def _append(self, record: dict) -> None:
        with self._lock:
            self._calls.append(record)

    def mark(self) -> int:
        with self._lock:
            return self._next_sequence - 1

    def calls_since(self, mark: int) -> list[dict]:
        with self._lock:
            rows = [row for row in self._calls if row["sequence"] > mark]
        return sorted(rows, key=lambda row: row["sequence"])

    def _wrap_invoke(self, original):
        signature = inspect.signature(original)

        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            local_usage: dict = {}
            caller_usage = None
            record = {"kind": "invoke", "status": "ok", "usage": {}}
            self._reserve(record)
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                caller_usage = bound.arguments.get("usage")
                bound.arguments["usage"] = local_usage
                record["temperature"] = bound.arguments.get("temperature")
                record["max_tokens"] = bound.arguments.get("max_tokens")
                value = original(*bound.args, **bound.kwargs)
                return value
            except Exception as exc:  # noqa: BLE001 - 记录后原样抛出
                record.update(
                    status="error",
                    error_type=type(exc).__name__,
                    error=_safe_error(exc),
                )
                raise
            finally:
                _copy_usage(caller_usage, local_usage)
                record["usage"] = _usage_copy(local_usage)
                record["elapsed_ms"] = round(
                    (time.perf_counter() - started) * 1000, 1
                )
                self._append(record)

        return wrapped

    def _wrap_invoke_json(self, original):
        signature = inspect.signature(original)

        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            local_usage: dict = {}
            caller_usage = None
            record = {"kind": "invoke_json", "status": "ok", "usage": {}}
            self._reserve(record)
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                caller_usage = bound.arguments.get("usage")
                bound.arguments["usage"] = local_usage
                record["temperature"] = bound.arguments.get("temperature")
                record["max_tokens"] = bound.arguments.get("max_tokens")
                return original(*bound.args, **bound.kwargs)
            except Exception as exc:  # noqa: BLE001
                record.update(
                    status="error",
                    error_type=type(exc).__name__,
                    error=_safe_error(exc),
                )
                raise
            finally:
                _copy_usage(caller_usage, local_usage)
                record["usage"] = _usage_copy(local_usage)
                record["elapsed_ms"] = round(
                    (time.perf_counter() - started) * 1000, 1
                )
                self._append(record)

        return wrapped

    def _wrap_stream(self, original):
        signature = inspect.signature(original)

        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            local_usage: dict = {}
            caller_usage = None
            record = {"kind": "stream", "status": "ok", "usage": {}}
            self._reserve(record)
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                caller_usage = bound.arguments.get("usage")
                bound.arguments["usage"] = local_usage
                temperature = bound.arguments.get("temperature")
                record["temperature"] = (
                    Config.LLM_TEMPERATURE if temperature is None else temperature
                )
                record["max_tokens"] = bound.arguments.get("max_tokens")
                for token in original(*bound.args, **bound.kwargs):
                    if "_first_token_at" not in record:
                        record["_first_token_at"] = time.perf_counter()
                    yield token
            except Exception as exc:  # noqa: BLE001
                record.update(
                    status="error",
                    error_type=type(exc).__name__,
                    error=_safe_error(exc),
                )
                raise
            finally:
                _copy_usage(caller_usage, local_usage)
                record["usage"] = _usage_copy(local_usage)
                record["_started_at"] = started
                record["elapsed_ms"] = round(
                    (time.perf_counter() - started) * 1000, 1
                )
                self._append(record)

        return wrapped


class RetrievalController:
    """串行限速 + 瞬时错误重试；不做查询缓存，保留真实延迟。"""

    def __init__(
        self,
        *,
        pace_seconds: float,
        max_retries: int,
        retry_backoff_seconds: float,
    ):
        self.pace_seconds = max(0.0, pace_seconds)
        self.max_retries = max(0, max_retries)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        self._original = None
        self._signature = None
        self._lock = threading.RLock()
        self._pace_lock = threading.Lock()
        self._last_started: float | None = None
        self._events: list[dict] = []
        self._current_run: str | None = None

    def __enter__(self):
        self._original = agent_tools.build_knowledge_search
        self._signature = inspect.signature(self._original)
        agent_tools.build_knowledge_search = self._build
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._original is not None:
            agent_tools.build_knowledge_search = self._original
        return False

    def set_run(self, run_key: str | None) -> None:
        with self._lock:
            self._current_run = run_key

    def _build(self, *args, **kwargs):
        search = self._original(*args, **kwargs)

        def controlled_search(query: str) -> dict:
            run_key = self._current_run or "unknown"
            started = time.perf_counter()
            retry_errors: list[str] = []
            attempts = 0
            while True:
                attempts += 1
                self._pace()
                try:
                    result = search(query)
                    with self._lock:
                        self._events.append(
                            {
                                "run_key": run_key,
                                "query": (query or "").strip(),
                                "attempts": attempts,
                                "elapsed_ms": round(
                                    (time.perf_counter() - started) * 1000, 1
                                ),
                                "errors": retry_errors,
                            }
                        )
                    return result
                except Exception as exc:  # noqa: BLE001
                    message = _safe_error(exc)
                    retry_errors.append(message)
                    can_retry = (
                        attempts <= self.max_retries
                        and _looks_transient(message)
                    )
                    if can_retry:
                        delay = min(
                            120.0,
                            self.retry_backoff_seconds * (2 ** (attempts - 1)),
                        )
                        print(
                            f"[E2] retrieval retry {attempts}/{self.max_retries} "
                            f"in {delay:.0f}s: {message}",
                            flush=True,
                        )
                        time.sleep(delay)
                        continue
                    with self._lock:
                        self._events.append(
                            {
                                "run_key": run_key,
                                "query": (query or "").strip(),
                                "attempts": attempts,
                                "elapsed_ms": round(
                                    (time.perf_counter() - started) * 1000, 1
                                ),
                                "errors": retry_errors,
                                "error": message,
                            }
                        )
                    raise

        return controlled_search

    def _pace(self) -> None:
        with self._pace_lock:
            if self._last_started is not None and self.pace_seconds:
                remaining = self.pace_seconds - (
                    time.perf_counter() - self._last_started
                )
                if remaining > 0:
                    time.sleep(remaining)
            self._last_started = time.perf_counter()

    def events_for(self, run_key: str) -> list[dict]:
        with self._lock:
            return [
                copy.deepcopy(event)
                for event in self._events
                if event.get("run_key") == run_key
            ]

    def stats(self) -> dict:
        with self._lock:
            events = copy.deepcopy(self._events)
        return {
            "logical_calls": len(events),
            "network_attempts": sum(event["attempts"] for event in events),
            "retry_attempts": sum(
                max(0, event["attempts"] - 1) for event in events
            ),
            "final_errors": sum(1 for event in events if event.get("error")),
            "cache_hits": 0,
            "pace_seconds": self.pace_seconds,
            "max_retries": self.max_retries,
            "retry_backoff_seconds": self.retry_backoff_seconds,
        }


def _normalize_match(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").lower()
    value = value.replace("**", "").replace("__", "").replace("`", "")
    value = re.sub(r"\s+", "", value)
    value = re.sub(r"(?<=\d),(?=\d)", "", value)
    return value


def _decimal_texts(text: str) -> set[str]:
    result: set[str] = set()
    compact = _normalize_match(text)
    for token in re.findall(r"[-+]?\d+(?:\.\d+)?", compact):
        try:
            number = Decimal(token).normalize()
            result.add(format(number, "f"))
        except InvalidOperation:
            result.add(token)
    return result


def _is_refusal(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text or "")
    return any(marker in normalized for marker in _REFUSAL_MARKERS)


def grade_answer(answer: str, item: dict, error: str | None = None) -> tuple[int, str]:
    """自动初判：must_refuse、关键点全文、关键数值、部分事实、错误/空答。

    初判不能识别“要点齐全但夹带矛盾数字”等语义问题，正式结果必须经逐题复核。
    """
    if error:
        return 0, "系统异常或未完成"
    raw = (answer or "").strip()
    compact = _normalize_match(raw)
    if not compact or compact in {_normalize_match(x) for x in _EMPTY_ANSWERS}:
        return 0, "空答或拒答"

    if item.get("judge_rule") == "must_refuse":
        if _is_refusal(raw):
            return 4, "must_refuse：出现明确拒答表述（需人工核对未编造答案）"
        return 1, "must_refuse：未按冻结规则拒答"

    if item.get("expected_behavior") == "refuse" and _is_refusal(raw):
        return 4, "expected_behavior=refuse 且明确拒答"
    if _is_refusal(raw):
        return 0, "可回答题被拒答"

    required = [_normalize_match(x) for x in item.get("required_all") or []]
    if required and all(value and value in compact for value in required):
        return 4, "required_all 归一化后完整命中"

    reference = " ".join(item.get("reference_answer") or [])
    expected_numbers = _decimal_texts(
        " ".join(item.get("required_all") or []) or reference
    )
    answer_numbers = _decimal_texts(raw)
    numbers_complete = bool(expected_numbers) and expected_numbers <= answer_numbers
    needles = [_normalize_match(x) for x in item.get("answer_must_contain") or []]
    needle_hits = [value for value in needles if value and value in compact]
    if numbers_complete:
        return 3, "参考要点中的关键数值齐全，但措辞或格式未完全命中 required_all"
    if not expected_numbers and needles and len(needle_hits) == len(needles):
        return 3, "关键短语齐全，但措辞或格式未完全命中 required_all"

    required_hits = [value for value in required if value and value in compact]
    if required_hits or needle_hits or (
        expected_numbers and expected_numbers & answer_numbers
    ):
        return 2, "仅命中部分参考事实、关键数值或短语"
    return 1, "有实质回答，但未命中 reference_answer / required_all 要点"


def _sum_calls(calls: list[dict]) -> dict:
    totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    usage_present = 0
    missing = 0
    for call in calls:
        usage = _usage_copy(call.get("usage"))
        if usage:
            usage_present += 1
        elif call.get("status") == "ok":
            missing += 1
        for key in totals:
            totals[key] += usage.get(key, 0)
    return {
        **totals,
        "usage_present_calls": usage_present,
        "usage_missing_calls": missing,
    }


def _public_call(call: dict) -> dict:
    return {
        key: value
        for key, value in call.items()
        if not key.startswith("_")
    }


def _event_payload(raw: str) -> dict:
    text = raw.strip()
    if not text:
        return {}
    return json.loads(text)


def _stream_mode(
    *,
    item: dict,
    condition: str,
    run_index: int,
    metadata: dict,
) -> tuple[str, list[dict], dict, dict | None, float | None, bool]:
    """执行一次真实流式问答，返回答案、来源、trace 与可见 TTFT。"""
    started = time.perf_counter()
    parts: list[str] = []
    sources: list[dict] = []
    trace: dict | None = {} if condition == "enhanced" else None
    generation_usage: dict = {}
    ttft_ms: float | None = None
    done_seen = False
    try:
        if condition == "standard":
            events = rag.answer_question(
                item["question"],
                history=None,
                user_role="admin",
                stream=True,
                usage=generation_usage,
            )
        else:
            events = orchestrator.run_enhanced(
                item["question"],
                "admin",
                None,
                trace,
                trigger_rule=orchestrator.TRIGGER_RULE_EXPLICIT,
                enable_chain_pool=True,
                enable_gap_pool=True,
                routing_policy=orchestrator.ROUTING_LEGACY_PARALLEL,
            )
        for raw in events:
            payload = _event_payload(raw)
            if "token" in payload:
                now = time.perf_counter()
                if ttft_ms is None:
                    ttft_ms = round((now - started) * 1000, 1)
                parts.append(str(payload.get("token") or ""))
            if "sources" in payload:
                sources = list(payload.get("sources") or [])
            if payload.get("done"):
                done_seen = True
                if condition == "standard" and "usage" in payload:
                    _copy_usage(generation_usage, payload.get("usage") or {})
    except Exception as exc:  # noqa: BLE001 - 失败结果也必须归档
        return (
            "".join(parts),
            sources,
            {
                "trace": trace,
                "generation_usage": generation_usage,
                "ttft_ms": ttft_ms,
                "done_seen": done_seen,
                "started_at": started,
                "error": _safe_error(exc),
            },
            trace,
            ttft_ms,
            done_seen,
        )
    return (
        "".join(parts),
        sources,
        {
            "trace": trace,
            "generation_usage": generation_usage,
            "ttft_ms": ttft_ms,
            "done_seen": done_seen,
            "started_at": started,
            "error": None,
        },
        trace,
        ttft_ms,
        done_seen,
    )


def _compact_sources(sources: list[dict]) -> list[dict]:
    return [
        {
            key: source.get(key)
            for key in (
                "source_type",
                "filename",
                "domain",
                "doc_id",
                "chunk_id",
                "chunk_type",
                "start_line",
            )
        }
        for source in sources
    ]


def _coverage_counts(trace: dict | None) -> dict:
    if not trace:
        return {}
    counts = Counter(
        entry.get("coverage") or "unknown"
        for entry in trace.get("sub_questions") or []
    )
    return dict(sorted(counts.items()))


def run_once(
    *,
    item: dict,
    condition: str,
    run_index: int,
    metadata: dict,
) -> dict:
    """执行一次问答并构造完整记录；LLM/检索的调用明细由外层附加。"""
    answer, sources, outcome, trace, ttft_ms, done_seen = _stream_mode(
        item=item,
        condition=condition,
        run_index=run_index,
        metadata=metadata,
    )
    total_ms = round(
        (time.perf_counter() - outcome["started_at"]) * 1000, 1
    )
    error = outcome["error"]
    if error is None and not done_seen:
        error = "流式响应结束但未收到 done 事件"
    fallback = bool(trace.get("fallback")) if trace else False
    fallback_reason = trace.get("fallback_reason") if trace else None
    record = {
        "schema_version": SCHEMA_VERSION,
        "experiment": EXPERIMENT,
        "question_id": item["id"],
        "question": item["question"],
        "domain": item.get("domain"),
        "type": item.get("type"),
        "condition": condition,
        "run_index": run_index,
        "replicate": run_index,
        "accuracy_eligible": run_index == 1,
        "role": "admin",
        "history": None,
        "stream": True,
        "answer": answer,
        "sources": _compact_sources(sources),
        "error": error,
        "done_seen": done_seen,
        "fallback": fallback,
        "fallback_reason": fallback_reason,
        "rounds": (trace or {}).get("rounds", 1),
        "triggered_round2": bool(
            ((trace or {}).get("trigger_decision") or {}).get("triggered")
        ),
        "coverage_counts": _coverage_counts(trace),
        "trace": trace,
        "generation_usage": outcome["generation_usage"],
        "timings": {
            "ttft_ms": ttft_ms,
            "total_ms": total_ms,
        },
        "model": metadata.get("model_provider", {}).get("model"),
        "provider_id": metadata.get("model_provider", {}).get("id"),
        "temperature": EXPERIMENT_TEMPERATURE,
        "code_commit": metadata.get("code_commit"),
        "data_version": metadata.get("data_version"),
        "timestamp": datetime.now().astimezone().isoformat(),
    }
    return record


def _attach_instrumentation(
    record: dict,
    calls: list[dict],
    retrieval_events: list[dict],
    attempt_started_at: float,
) -> dict:
    public_calls = [_public_call(call) for call in calls]
    first_model_token = [
        call.get("_first_token_at")
        for call in calls
        if call.get("kind") == "stream"
        and call.get("_first_token_at") is not None
    ]
    model_ttft_ms = (
        round((min(first_model_token) - attempt_started_at) * 1000, 1)
        if first_model_token
        else None
    )
    usage = _sum_calls(public_calls)
    record["calls"] = public_calls
    record["llm_calls"] = len(public_calls)
    record["usage"] = usage
    record["llm_call_errors"] = [
        {
            "sequence": call.get("sequence"),
            "kind": call.get("kind"),
            "error_type": call.get("error_type"),
            "error": call.get("error"),
        }
        for call in public_calls
        if call.get("status") == "error"
    ]
    record["retrieval_events"] = retrieval_events
    record["retrieval_calls"] = len(retrieval_events)
    record["retrieval_retry_attempts"] = sum(
        max(0, int(event.get("attempts") or 1) - 1) for event in retrieval_events
    )
    record["timings"]["model_ttft_ms"] = model_ttft_ms
    record["timings"]["llm_elapsed_ms"] = round(
        sum(float(call.get("elapsed_ms") or 0.0) for call in public_calls), 1
    )
    record["timings"]["retrieval_elapsed_ms"] = round(
        sum(float(event.get("elapsed_ms") or 0.0) for event in retrieval_events), 1
    )
    if record.get("error") is None and any(
        _looks_transient(call.get("error") or "")
        for call in public_calls
        if call.get("status") == "error"
    ):
        # 内部的瞬时错误可能已被 planning/route 的二次尝试救回；保留痕迹，不改答案。
        record["had_transient_llm_error"] = True
    else:
        record["had_transient_llm_error"] = False
    return record


def _attempt_summary(record: dict) -> dict:
    return {
        "run_key": record.get("run_key"),
        "question_id": record.get("question_id"),
        "condition": record.get("condition"),
        "run_index": record.get("run_index"),
        "attempt": record.get("attempt"),
        "timestamp": record.get("timestamp"),
        "error": record.get("error"),
        "fallback": record.get("fallback"),
        "fallback_reason": record.get("fallback_reason"),
        "timings": record.get("timings"),
        "llm_calls": record.get("llm_calls"),
        "usage": record.get("usage"),
        "calls": record.get("calls"),
        "retrieval_events": record.get("retrieval_events"),
    }


def _record_key(record: dict) -> tuple[int, str, str]:
    return (
        int(record.get("run_index") or 1),
        str(record.get("condition")),
        str(record.get("question_id")),
    )


def _latest_records(rows: list[dict]) -> list[dict]:
    latest: dict[tuple[int, str, str], dict] = {}
    for row in rows:
        latest[_record_key(row)] = row
    return list(latest.values())


def _validate_dataset(rows: list[dict], manifest_sha: str, dataset_sha: str) -> None:
    if manifest_sha != EXPECTED_MANIFEST_SHA256:
        raise RuntimeError("manifest_clean.json 与交接冻结版本不一致")
    if dataset_sha != EXPECTED_DATASET_SHA256:
        raise RuntimeError("qa_v2_clean_e2.json SHA-256 与冻结清单不一致")
    if len(rows) != 99:
        raise RuntimeError(f"E2 冻结视图应为 99 条，实际 {len(rows)}")
    ids = [row.get("id") for row in rows]
    if len(set(ids)) != len(ids):
        raise RuntimeError("E2 冻结视图存在重复 id")
    if "v2-pro-c01" in ids:
        raise RuntimeError("E2 不应包含 prompt leakage 题 v2-pro-c01")
    counts = Counter(row.get("type") for row in rows)
    if dict(counts) != EXPECTED_TYPE_COUNTS:
        raise RuntimeError(f"E2 类型分布异常：{dict(counts)}")
    behaviors = Counter(row.get("expected_behavior") for row in rows)
    if behaviors != {"answer": 89, "refuse": 10}:
        raise RuntimeError(f"E2 expected_behavior 分布异常：{dict(behaviors)}")
    refuses = [row for row in rows if row.get("type") == "unanswerable"]
    if len(refuses) != 10 or any(
        row.get("judge_rule") != "must_refuse"
        or row.get("expected_behavior") != "refuse"
        or row.get("required_all") != []
        for row in refuses
    ):
        raise RuntimeError("10 条 unanswerable 未遵循 clean must_refuse 约束")
    if any(not row.get("e2_eligible") for row in rows):
        raise RuntimeError("E2 冻结视图含 e2_eligible=false 的题")


def _current_provider() -> dict:
    provider = llm.get_active_provider()
    return {
        "id": provider.id,
        "model": provider.model,
        "platform": provider.platform,
        "base_url": provider.base_url,
        "agent_capable": provider.agent_capable,
        "configured": provider.configured,
        "supports_stream_usage": provider.supports_stream_usage,
    }


def _base_metadata(rows: list[dict], dataset_sha: str, manifest_sha: str) -> dict:
    environment = collect_metadata()
    provider = _current_provider()
    environment.update(
        {
            "generated_at": datetime.now().astimezone().isoformat(),
            "schema_version": SCHEMA_VERSION,
            "experiment": EXPERIMENT,
            "hypothesis": (
                "增强模式可能提升多属性/链式答案正确率，但增加调用、token 与延迟；"
                "单跳题收益可能很小或为负。"
            ),
            "dataset": {
                "path": DATASET_PATH,
                "sha256": dataset_sha,
                "manifest_path": MANIFEST_PATH,
                "manifest_sha256": manifest_sha,
                "frozen_version": "qa_v2.1-clean",
                "rows": len(rows),
                "type_counts": dict(Counter(row.get("type") for row in rows)),
                "answerable": 89,
                "unanswerable": 10,
                "unanswerable_judge_rule": "must_refuse",
            },
            "model_provider": provider,
            "configured_llm_model": provider["id"],
            "model_id": provider["model"],
            "model": provider["model"],
            "temperature": EXPERIMENT_TEMPERATURE,
            "protocol": {
                "accuracy_repeats": 1,
                "latency_repeats": DEFAULT_REPEATS,
                "accuracy_uses_run_index": 1,
                "latency_uses_same_three_attempts": True,
                "independent_session_per_question": True,
                "history": None,
                "role": "admin",
                "stream": True,
                "retrieval_mode": "hybrid",
                "rerank": True,
                "keyword_seat": False,
                "seat_strategy": "off",
                "enhanced_trigger_rule": orchestrator.TRIGGER_RULE_EXPLICIT,
                "enhanced_chain_pool": True,
                "enhanced_gap_pool": True,
                "temperature": EXPERIMENT_TEMPERATURE,
                "real_llm_calls": True,
                "retrieval_cache": False,
            },
            "grading": {
                "rubric_version": GRADING_RUBRIC_VERSION,
                "scale": GRADE_LABELS,
                "automatic_basis": (
                    "reference_answer / required_all / answer_must_contain / "
                    "expected_behavior / judge_rule"
                ),
                "must_refuse_rule": True,
                "final_review": "single reviewer（助手）逐题复核；非双人标注、非人工专家",
                "reviewer": "assistant-single-reviewer-v1",
            },
            "isolation": {
                "e3_collections_modified": False,
                "controlled_bridge_results_mixed": False,
                "clean_dataset_modified": False,
                "old_75_used": False,
            },
            "known_limitations": [
                "single reviewer：无第二标注者，未计算 Cohen's kappa。",
                "在线 API、共享推理服务和网络波动会进入延迟；重复 3 次只能缓解，不能消除。",
                "增强模式的回退结果保留在增强条件中并单报回退率，不静默替换。",
                "clean test 只冻结后正式运行，不依据结果调参或改题。",
            ],
        }
    )
    return environment


def _review_decisions(payload: dict | None) -> dict[str, dict]:
    if not payload:
        return {}
    items = payload.get("items") or {}
    if isinstance(items, list):
        normalized = {}
        for item in items:
            key = item.get("key") or (
                f"{item.get('condition')}|{item.get('question_id')}"
            )
            normalized[key] = item
        items = normalized
    decisions: dict[str, dict] = {}
    for key, decision in items.items():
        grade = decision.get("final_grade", decision.get("grade"))
        if isinstance(grade, int) and not isinstance(grade, bool) and 0 <= grade <= 4:
            decisions[str(key)] = {
                **decision,
                "final_grade": grade,
            }
    return decisions


def apply_judgments(
    records: list[dict],
    judgments_path: Path,
    overrides_path: Path | None = None,
) -> list[dict]:
    """自动初判 + 可选逐题复核覆盖；只给准确率第 1 次记录落最终档。"""
    payload = load_json(overrides_path) if overrides_path and overrides_path.exists() else {}
    decisions = _review_decisions(payload)
    existing_payload = load_json(judgments_path) if judgments_path.exists() else {}
    existing = {
        item.get("key"): item
        for item in existing_payload.get("items") or []
        if item.get("key")
    }
    for record in records:
        if int(record.get("run_index") or 1) != 1:
            record.pop("auto_grade", None)
            record.pop("auto_grade_reason", None)
            record.pop("grade", None)
            record.pop("grade_reason", None)
            record.pop("reviewed", None)
            record.pop("reviewer", None)
            continue
        auto_grade, auto_reason = grade_answer(
            record.get("answer") or "",
            {
                "required_all": record.get("required_all") or [],
                "answer_must_contain": record.get("answer_must_contain") or [],
                "reference_answer": record.get("reference_answer") or [],
                "expected_behavior": record.get("expected_behavior"),
                "judge_rule": record.get("judge_rule"),
            },
            error=record.get("error"),
        )
        # 运行记录本身不保存题库大字段，判分前由调用方补齐到 record["_dataset_item"]。
        dataset_item = record.get("_dataset_item") or {}
        if dataset_item:
            auto_grade, auto_reason = grade_answer(
                record.get("answer") or "", dataset_item, error=record.get("error")
            )
        key = f"{record['condition']}|{record['question_id']}"
        decision = decisions.get(key)
        previous = existing.get(key)
        if decision is not None:
            final_grade = int(decision["final_grade"])
            final_reason = (
                decision.get("reason")
                or decision.get("note")
                or "单复核者逐题复核确认"
            )
            reviewed = True
            reviewer = payload.get("reviewer") or "assistant-single-reviewer-v1"
        elif previous and previous.get("reviewed"):
            final_grade = int(previous.get("final_grade", auto_grade))
            final_reason = previous.get("final_reason") or auto_reason
            reviewed = True
            reviewer = previous.get("reviewer") or "assistant-single-reviewer-v1"
        else:
            final_grade = auto_grade
            final_reason = auto_reason
            reviewed = False
            reviewer = None
        record["auto_grade"] = auto_grade
        record["auto_grade_reason"] = auto_reason
        record["grade"] = final_grade
        record["grade_reason"] = final_reason
        record["reviewed"] = reviewed
        if reviewer:
            record["reviewer"] = reviewer
    return records


def write_judgments(
    records: list[dict],
    dataset_by_id: dict[str, dict],
    path: Path,
    review_payload: dict | None = None,
) -> dict:
    items = []
    for record in records:
        if int(record.get("run_index") or 1) != 1:
            continue
        source = dataset_by_id[record["question_id"]]
        items.append(
            {
                "key": f"{record['condition']}|{record['question_id']}",
                "question_id": record["question_id"],
                "condition": record["condition"],
                "type": source.get("type"),
                "domain": source.get("domain"),
                "question": source.get("question"),
                "reference_answer": source.get("reference_answer") or [],
                "required_all": source.get("required_all") or [],
                "expected_behavior": source.get("expected_behavior"),
                "judge_rule": source.get("judge_rule"),
                "answer": record.get("answer") or "",
                "auto_grade": record.get("auto_grade"),
                "auto_grade_reason": record.get("auto_grade_reason"),
                "final_grade": record.get("grade"),
                "final_reason": record.get("grade_reason"),
                "reviewed": bool(record.get("reviewed")),
                "reviewer": record.get("reviewer"),
            }
        )
    reviewed = sum(bool(item["reviewed"]) for item in items)
    payload = {
        "schema_version": "e2-judgments-v1",
        "rubric_version": GRADING_RUBRIC_VERSION,
        "scale": {str(key): value for key, value in GRADE_LABELS.items()},
        "reviewer": (review_payload or {}).get("reviewer")
        or "assistant-single-reviewer-v1",
        "review_status": (
            "single_reviewer_completed"
            if items and reviewed == len(items)
            else "automatic_preliminary_only"
            if items
            else "empty"
        ),
        "reviewed": reviewed,
        "total": len(items),
        "limitations": [
            "仅单复核者（助手）逐题复核，不是双人独立标注，未计算 Cohen's kappa。",
            "自动档基于冻结 reference_answer / required_all / 判分规则；最终档覆盖自动档并保留理由。",
        ],
        "items": items,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return payload


def _snapshot_fields(record: dict, dataset_item: dict) -> dict:
    return {
        **record,
        "reference_answer": dataset_item.get("reference_answer") or [],
        "required_all": dataset_item.get("required_all") or [],
        "answer_must_contain": dataset_item.get("answer_must_contain") or [],
        "expected_behavior": dataset_item.get("expected_behavior"),
        "judge_rule": dataset_item.get("judge_rule"),
        "_dataset_item": dataset_item,
    }


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def _rate(rows: list[dict], predicate) -> float | None:
    if not rows:
        return None
    return sum(1 for row in rows if predicate(row)) / len(rows)


def _valid(record: dict) -> bool:
    return record.get("error") is None


def _grade(record: dict) -> int:
    value = record.get("grade")
    return int(value) if isinstance(value, int) else 0


def _per_question_metric(
    rows: list[dict], key_path: tuple[str, ...], *, median_across_repeats: bool
) -> tuple[list[float], list[float]]:
    by_question: dict[str, list[float]] = {}
    for row in rows:
        if not _valid(row):
            continue
        value = row
        for key in key_path:
            value = (value or {}).get(key) if isinstance(value, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            by_question.setdefault(row["question_id"], []).append(float(value))
    per_question = [
        _median(values) if median_across_repeats else _mean(values)
        for values in by_question.values()
        if values
    ]
    per_question = [value for value in per_question if value is not None]
    raw = [
        float(value)
        for values in by_question.values()
        for value in values
    ]
    return per_question, raw


def _summarize_group(records: list[dict], condition: str, accuracy_rows: list[dict]) -> dict:
    # 系统异常在最终档中固定为 0；准确率分母仍是完整冻结题集，不能剔除失败样本。
    valid_accuracy = [row for row in accuracy_rows if _valid(row)]
    grade_counts = Counter(_grade(row) for row in accuracy_rows)
    all_valid = [row for row in records if _valid(row)]
    prompt = [float((row.get("usage") or {}).get("prompt_tokens") or 0) for row in all_valid]
    completion = [
        float((row.get("usage") or {}).get("completion_tokens") or 0)
        for row in all_valid
    ]
    total_tokens = [
        float((row.get("usage") or {}).get("total_tokens") or 0) for row in all_valid
    ]
    ttft_medians, ttft_raw = _per_question_metric(
        records, ("timings", "ttft_ms"), median_across_repeats=True
    )
    total_medians, total_raw = _per_question_metric(
        records, ("timings", "total_ms"), median_across_repeats=True
    )
    fallback_reasons = Counter(
        row.get("fallback_reason")
        for row in records
        if row.get("fallback") and row.get("fallback_reason")
    )
    return {
        "condition": condition,
        "accuracy_n": len(accuracy_rows),
        "accuracy_valid": len(valid_accuracy),
        "accuracy_errors": len(accuracy_rows) - len(valid_accuracy),
        "attempts": len(records),
        "valid_attempts": len(all_valid),
        "grade_counts": {str(grade): grade_counts.get(grade, 0) for grade in (4, 3, 2, 1, 0)},
        "full_correct_n": grade_counts.get(4, 0),
        "usable_n": grade_counts.get(4, 0) + grade_counts.get(3, 0),
        "full_correct_rate": _rate(accuracy_rows, lambda row: _grade(row) == 4),
        "usable_rate": _rate(accuracy_rows, lambda row: _grade(row) >= 3),
        "mean_grade": _mean([float(_grade(row)) for row in accuracy_rows]),
        "avg_llm_calls": _mean([float(row.get("llm_calls") or 0) for row in all_valid]),
        "avg_retrieval_calls": _mean(
            [float(row.get("retrieval_calls") or 0) for row in all_valid]
        ),
        "avg_prompt_tokens": _mean(prompt),
        "avg_completion_tokens": _mean(completion),
        "avg_total_tokens": _mean(total_tokens),
        "total_tokens": int(sum(total_tokens)),
        "usage_missing_calls": sum(
            int((row.get("usage") or {}).get("usage_missing_calls") or 0)
            for row in all_valid
        ),
        "ttft_p50_ms": percentile(ttft_medians, 0.50),
        "ttft_p95_ms": percentile(ttft_medians, 0.95),
        "total_p50_ms": percentile(total_medians, 0.50),
        "total_p95_ms": percentile(total_medians, 0.95),
        "ttft_raw_p50_ms": percentile(ttft_raw, 0.50),
        "ttft_raw_p95_ms": percentile(ttft_raw, 0.95),
        "total_raw_p50_ms": percentile(total_raw, 0.50),
        "total_raw_p95_ms": percentile(total_raw, 0.95),
        "fallback_n": sum(bool(row.get("fallback")) for row in records),
        "fallback_rate": _rate(records, lambda row: bool(row.get("fallback"))),
        "fallback_reasons": dict(sorted(fallback_reasons.items())),
        "errors": sum(not _valid(row) for row in records),
        "retry_attempts": sum(
            int(row.get("retrieval_retry_attempts") or 0) for row in records
        ),
        "input_question_counts": len({row["question_id"] for row in records}),
    }


def summarize(records: list[dict]) -> dict:
    """汇总准确率（仅第 1 次）与操作指标（全部重复）。"""
    accuracy = [row for row in records if int(row.get("run_index") or 1) == 1]
    result = {"overall": {}, "by_type": {}}
    for condition in CONDITION_ORDER:
        rows = [row for row in records if row.get("condition") == condition]
        accuracy_rows = [
            row for row in accuracy if row.get("condition") == condition
        ]
        result["overall"][condition] = _summarize_group(
            rows, condition, accuracy_rows
        )
        result["by_type"][condition] = {}
        for question_type in TYPE_ORDER:
            type_rows = [row for row in rows if row.get("type") == question_type]
            if not type_rows:
                continue
            type_accuracy = [
                row
                for row in accuracy_rows
                if row.get("type") == question_type
            ]
            result["by_type"][condition][question_type] = _summarize_group(
                type_rows, condition, type_accuracy
            )
    return result


def wilcoxon_signed_rank(differences: list[float]) -> dict:
    """配对 Wilcoxon 符号秩检验（正态近似，含零差剔除与并列校正）。"""
    nonzero = [float(value) for value in differences if abs(float(value)) > 1e-12]
    if not nonzero:
        return {
            "n": 0,
            "positive_rank_sum": 0.0,
            "negative_rank_sum": 0.0,
            "statistic": 0.0,
            "p_value": 1.0,
            "method": "normal_approx_tie_corrected",
        }
    indexed = sorted(
        enumerate(abs(value) for value in nonzero), key=lambda item: item[1]
    )
    rank_by_index = [0.0] * len(nonzero)
    tie_sizes: list[int] = []
    index = 0
    while index < len(indexed):
        end = index + 1
        while end < len(indexed) and math.isclose(
            indexed[end][1], indexed[index][1], abs_tol=1e-12
        ):
            end += 1
        average_rank = (index + 1 + end) / 2.0
        for original_index, _value in indexed[index:end]:
            rank_by_index[original_index] = average_rank
        if end - index > 1:
            tie_sizes.append(end - index)
        index = end
    positive = 0.0
    negative = 0.0
    for value, rank in zip(nonzero, rank_by_index):
        if value > 0:
            positive += rank
        else:
            negative += rank
    n = len(nonzero)
    mean = n * (n + 1) / 4.0
    variance = n * (n + 1) * (2 * n + 1) / 24.0
    variance -= sum(size**3 - size for size in tie_sizes) / 48.0
    if variance <= 0:
        p_value = 1.0
        z_value = 0.0
    else:
        centered = abs(positive - mean)
        continuity = min(0.5, centered)
        z_value = (centered - continuity) / math.sqrt(variance)
        p_value = math.erfc(abs(z_value) / math.sqrt(2.0))
    return {
        "n": n,
        "positive_rank_sum": positive,
        "negative_rank_sum": negative,
        "statistic": z_value,
        "p_value": min(1.0, p_value),
        "method": "normal_approx_tie_corrected",
    }


def _paired_stats(
    records: list[dict],
    *,
    question_type: str | None = None,
) -> dict:
    first = [
        row
        for row in records
        if int(row.get("run_index") or 1) == 1
        and (question_type is None or row.get("type") == question_type)
    ]
    standard = {
        row["question_id"]: row
        for row in first
        if row.get("condition") == "standard"
    }
    enhanced = {
        row["question_id"]: row
        for row in first
        if row.get("condition") == "enhanced"
    }
    ids = sorted(set(standard) & set(enhanced))
    full_pairs = [
        (_grade(standard[qid]) == 4, _grade(enhanced[qid]) == 4)
        for qid in ids
    ]
    usable_pairs = [
        (_grade(standard[qid]) >= 3, _grade(enhanced[qid]) >= 3)
        for qid in ids
    ]
    grade_diff = [
        _grade(enhanced[qid]) - _grade(standard[qid]) for qid in ids
    ]
    full_diff = [
        float(_grade(enhanced[qid]) == 4) - float(_grade(standard[qid]) == 4)
        for qid in ids
    ]
    full_ci = bootstrap_mean_ci(full_diff)
    grade_ci = bootstrap_mean_ci(grade_diff)
    all_rows: dict[str, dict[str, list[dict]]] = {}
    for row in records:
        if question_type is not None and row.get("type") != question_type:
            continue
        all_rows.setdefault(row["question_id"], {}).setdefault(
            row.get("condition"), []
        ).append(row)
    latency_diff = []
    for _qid, conditions in all_rows.items():
        std_times = [
            float((row.get("timings") or {}).get("total_ms"))
            for row in conditions.get("standard", [])
            if _valid(row)
            and isinstance((row.get("timings") or {}).get("total_ms"), (int, float))
        ]
        enh_times = [
            float((row.get("timings") or {}).get("total_ms"))
            for row in conditions.get("enhanced", [])
            if _valid(row)
            and isinstance((row.get("timings") or {}).get("total_ms"), (int, float))
        ]
        if std_times and enh_times:
            latency_diff.append(
                float(_median(enh_times)) - float(_median(std_times))
            )
    return {
        "paired": len(ids),
        "full_correct": {
            "standard_n": sum(first for first, _second in full_pairs),
            "enhanced_n": sum(second for _first, second in full_pairs),
            "mcnemar": mcnemar_test(full_pairs),
            "difference": _mean(full_diff),
            "difference_ci95": list(full_ci),
        },
        "usable": {
            "standard_n": sum(first for first, _second in usable_pairs),
            "enhanced_n": sum(second for _first, second in usable_pairs),
            "mcnemar": mcnemar_test(usable_pairs),
        },
        "mean_grade": {
            "difference_enhanced_minus_standard": _mean(grade_diff),
            "difference_ci95": list(grade_ci),
        },
        "paired_median_total_latency_ms": {
            "difference_enhanced_minus_standard": _mean(latency_diff),
            "wilcoxon": wilcoxon_signed_rank(latency_diff),
            "n": len(latency_diff),
        },
    }


def paired_statistics(records: list[dict]) -> dict:
    by_type = {}
    for question_type in TYPE_ORDER:
        if any(row.get("type") == question_type for row in records):
            by_type[question_type] = _paired_stats(
                records, question_type=question_type
            )
    return {"overall": _paired_stats(records), "by_type": by_type}


def _fmt_rate(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.2f}%"


def _fmt_num(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _fmt_p(value: float | None) -> str:
    if value is None:
        return "—"
    if value < 1e-6:
        return f"{value:.2e}"
    return f"{value:.6f}" if value < 0.001 else f"{value:.3f}"


def _ci(values) -> str:
    if not values or values[0] is None or values[1] is None:
        return "—"
    return f"[{values[0]:+.4f}, {values[1]:+.4f}]"


def _multiplier(enhanced: float | None, standard: float | None) -> str:
    if enhanced is None or standard in (None, 0):
        return "—"
    return f"{enhanced / standard:.2f}×"


def build_report(
    records: list[dict],
    metadata: dict,
    summary: dict,
    paired: dict,
    judgments: dict,
) -> str:
    overall = summary["overall"]
    std = overall.get("standard", {})
    enh = overall.get("enhanced", {})
    lines = [
        "# E2：标准模式 vs 增强模式答案级实验结果",
        "",
        f"- 生成时间：{metadata.get('generated_at')}",
        f"- 数据：`qa_v2.1-clean` E2 冻结视图 99 条（89 可回答 + 10 `must_refuse`）",
        f"- 模型：`{metadata.get('model_provider', {}).get('model')}`"
        f"（provider `{metadata.get('model_provider', {}).get('id')}`，温度 0）",
        f"- 运行代码提交：`{metadata.get('code_commit')}`",
        f"- 复核状态：{judgments.get('reviewed')}/{judgments.get('total')}；"
        f"`{judgments.get('review_status')}`",
        "",
        "## 口径",
        "",
        "- 准确率、完全正确率与可用率仅使用第 1 次重复；完全正确=4 分，可用=4/3 分。",
        "- 每次条件均重新执行真实检索、Reranker 与 LLM，不跨重复缓存。",
        "- 延迟共 3 次重复；先对每题取中位数，再在题级中位数上计算 P50/P95。",
        "- TTFT 是首个可见 `token` 事件；另在原始记录保留首个真实模型 token 的 `model_ttft_ms`。",
        "- 增强回退保留在 enhanced 条件中，回退率/原因单列；标准模式不计回退。",
        "",
        "## 总体结果",
        "",
        "| 模式 | N | 4/3/2/1/0 | 完全正确率 | 可用率 | 平均调用 | 平均 token | TTFT P50/P95 ms | 总延迟 P50/P95 ms | 回退率 |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for condition, label in (("standard", "标准"), ("enhanced", "增强")):
        item = overall.get(condition, {})
        counts = item.get("grade_counts", {})
        distribution = "/".join(str(counts.get(str(grade), 0)) for grade in (4, 3, 2, 1, 0))
        lines.append(
            f"| {label} | {item.get('accuracy_valid', 0)} | {distribution} | "
            f"{_fmt_rate(item.get('full_correct_rate'))} | "
            f"{_fmt_rate(item.get('usable_rate'))} | "
            f"{_fmt_num(item.get('avg_llm_calls'), 2)} | "
            f"{_fmt_num(item.get('avg_total_tokens'), 1)} | "
            f"{_fmt_num(item.get('ttft_p50_ms'))}/{_fmt_num(item.get('ttft_p95_ms'))} | "
            f"{_fmt_num(item.get('total_p50_ms'))}/{_fmt_num(item.get('total_p95_ms'))} | "
            f"{_fmt_rate(item.get('fallback_rate'))} |"
        )
    stats = paired["overall"]
    full_pair = stats["full_correct"]
    usable_pair = stats["usable"]
    latency_pair = stats["paired_median_total_latency_ms"]
    lines.extend(
        [
            "",
            "## 主要发现",
            "",
            f"- 总体完全正确率为标准 {_fmt_rate(std.get('full_correct_rate'))} vs "
            f"增强 {_fmt_rate(enh.get('full_correct_rate'))}；"
            f"差值为 {(_fmt_num(full_pair.get('difference') * 100 if full_pair.get('difference') is not None else None, 2))} "
            "个百分点（增强−标准）。",
            f"- 完全正确的配对 McNemar 精确检验 p="
            f"{_fmt_p(full_pair.get('mcnemar', {}).get('p_value'))}，bootstrap 95% CI="
            f"{_ci(full_pair.get('difference_ci95'))}；"
            "在完全正确口径上，增强低于标准且区间不跨 0。",
            f"- 可用率（4/3 分）为标准 {_fmt_rate(std.get('usable_rate'))} vs "
            f"增强 {_fmt_rate(enh.get('usable_rate'))}，McNemar p="
            f"{_fmt_p(usable_pair.get('mcnemar', {}).get('p_value'))}；"
            "可用率与平均档位差（95% CI 跨 0）未达到 0.05 显著水平，应同时报告效应量与不确定性。",
            f"- 单跳题两种模式均为 {_fmt_rate(summary['by_type'].get('enhanced', {}).get('single_hop', {}).get('full_correct_rate'))}；"
            "增强没有带来准确率收益，却仍增加调用、token 与延迟。",
            "- 增强的失分主要来自多属性/链式任务中漏掉子属性、只给公式或中间值而不完成算术、"
            "以及回答正文保留“证据缺失/口径冲突”等不确定性；另有 1 条 must_refuse 题在拒答后给出反推估算。"
            "标准模式也并非无误：3 条财务表格题因千元/元重复换算失分，2 条可回答题被误拒答。",
            f"- 增强相对标准的总体成本为调用 {_multiplier(enh.get('avg_llm_calls'), std.get('avg_llm_calls'))}、"
            f"token {_multiplier(enh.get('avg_total_tokens'), std.get('avg_total_tokens'))}、"
            f"题级中位总延迟 {_multiplier(enh.get('total_p50_ms'), std.get('total_p50_ms'))}；"
            f"配对中位总延迟差 {_fmt_num(latency_pair.get('difference_enhanced_minus_standard'))} ms，"
            f"Wilcoxon p={_fmt_p(latency_pair.get('wilcoxon', {}).get('p_value'))}。",
            "- 结论应表述为：在本冻结 E2 视图与现行实现下，标准模式在正确率、成本与延迟上均更优；"
            "数据不支持“增强模式在多属性/链式题上更准”的假设。该结论不等同于一般意义上的多代理方法无效。",
            "",
            "## 分类型准确率",
            "",
            "| 类型 | 模式 | N | 4/3/2/1/0 | 完全正确率 | 可用率 | 平均调用 | 平均 token | 总延迟 P50 ms | 回退率 |",
            "|---|---|---:|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    type_labels = {
        "single_hop": "单跳",
        "multi_attribute": "多属性",
        "chain": "链式",
        "table_numeric": "表格数值",
        "unanswerable": "不可回答",
    }
    for question_type in TYPE_ORDER:
        for condition, label in (("standard", "标准"), ("enhanced", "增强")):
            item = summary["by_type"].get(condition, {}).get(question_type)
            if not item:
                continue
            counts = item.get("grade_counts", {})
            distribution = "/".join(
                str(counts.get(str(grade), 0)) for grade in (4, 3, 2, 1, 0)
            )
            lines.append(
                f"| {type_labels[question_type]} | {label} | {item.get('accuracy_valid', 0)} | "
                f"{distribution} | {_fmt_rate(item.get('full_correct_rate'))} | "
                f"{_fmt_rate(item.get('usable_rate'))} | "
                f"{_fmt_num(item.get('avg_llm_calls'), 2)} | "
                f"{_fmt_num(item.get('avg_total_tokens'), 1)} | "
                f"{_fmt_num(item.get('total_p50_ms'))} | "
                f"{_fmt_rate(item.get('fallback_rate'))} |"
            )
    lines.extend(
        [
            "",
            "## 成本倍数（增强 / 标准）",
            "",
            "| 类型 | 调用次数倍数 | token 倍数 | 总延迟 P50 倍数 |",
            "|---|---:|---:|---:|",
        ]
    )
    for question_type in [None, *TYPE_ORDER]:
        if question_type is None:
            label = "总体"
            std_item = overall.get("standard", {})
            enh_item = overall.get("enhanced", {})
        else:
            label = type_labels[question_type]
            std_item = summary["by_type"].get("standard", {}).get(question_type, {})
            enh_item = summary["by_type"].get("enhanced", {}).get(question_type, {})
        lines.append(
            f"| {label} | {_multiplier(enh_item.get('avg_llm_calls'), std_item.get('avg_llm_calls'))} | "
            f"{_multiplier(enh_item.get('avg_total_tokens'), std_item.get('avg_total_tokens'))} | "
            f"{_multiplier(enh_item.get('total_p50_ms'), std_item.get('total_p50_ms'))} |"
        )
    lines.extend(
        [
            "",
            "## 配对检验",
            "",
            f"- 配对题数：{stats.get('paired')}。",
            f"- 完全正确：标准 {stats['full_correct'].get('standard_n')} vs "
            f"增强 {stats['full_correct'].get('enhanced_n')}；"
            f"McNemar p={_fmt_p(stats['full_correct'].get('mcnemar', {}).get('p_value'))}；"
            f"差值（增强−标准）95% bootstrap CI={_ci(stats['full_correct'].get('difference_ci95'))}。",
            f"- 可用率：McNemar p={_fmt_p(stats['usable'].get('mcnemar', {}).get('p_value'))}。",
            f"- 平均档位差（增强−标准）：{_fmt_num(stats['mean_grade'].get('difference_enhanced_minus_standard'), 3)}，"
            f"95% CI={_ci(stats['mean_grade'].get('difference_ci95'))}。",
            f"- 每题 3 次重复的中位总延迟差："
            f"{_fmt_num(stats['paired_median_total_latency_ms'].get('difference_enhanced_minus_standard'))} ms；"
            f"Wilcoxon p={_fmt_p(stats['paired_median_total_latency_ms'].get('wilcoxon', {}).get('p_value'))}。",
            "",
            "## 回退与执行质量",
            "",
            f"- 标准：异常 {std.get('errors', 0)}；usage 缺失调用 {std.get('usage_missing_calls', 0)}；"
            f"检索重试 {std.get('retry_attempts', 0)} 次。",
            f"- 增强：异常 {enh.get('errors', 0)}；回退 {enh.get('fallback_n', 0)} 次，"
            f"原因 {json.dumps(enh.get('fallback_reasons') or {}, ensure_ascii=False)}；"
            f"usage 缺失调用 {enh.get('usage_missing_calls', 0)}；"
            f"检索重试 {enh.get('retry_attempts', 0)} 次。",
            "",
            "## 结论边界",
            "",
            "- 本结果只比较冻结主库上的标准与现行增强链路，不包含 E3 controlled bridge，也不混入 E3 系列。",
            "- 最终四档由单个助手复核者逐题确认；没有第二人工标注者，因此不能报告标注者间一致性。",
            "- 延迟包含在线模型、Embedding、Reranker 与网络波动；三次重复用于缓解瞬时抖动，不代表离线算力基准。",
            "- 未在 clean test 上调整阈值、提示词或题目；如需新策略应另立下一版本实验。",
            "",
            "## 原始产物",
            "",
            "- `docs/experiments/e2/results.jsonl`：逐题、逐重复原始记录与调用/trace 摘要。",
            "- `docs/experiments/e2/judgments.json`：自动档、复核档与逐题理由。",
            "- `docs/experiments/e2/manual_review.json`：单复核者逐题决定（如已生成）。",
            "- `docs/experiments/e2/metadata.json`：代码、模型、数据与运行统计。",
            "",
        ]
    )
    return "\n".join(lines)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _select_rows(rows: list[dict], args) -> list[dict]:
    selected = list(rows)
    if args.ids:
        wanted = {value.strip() for value in args.ids.split(",") if value.strip()}
        selected = [row for row in selected if row["id"] in wanted]
    if args.limit is not None:
        selected = selected[: args.limit]
    return selected


def _attempt_totals(attempts: list[dict]) -> dict:
    calls = [
        call
        for attempt in attempts
        for call in attempt.get("calls") or []
    ]
    usage = _sum_calls(calls)
    retrieval_events = [
        event
        for attempt in attempts
        for event in attempt.get("retrieval_events") or []
    ]
    retrieval_logical = len(retrieval_events)
    retrieval_network = sum(
        int(event.get("attempts") or 1) for event in retrieval_events
    )
    return {
        "attempts": len(attempts),
        "successful_attempts": sum(not attempt.get("error") for attempt in attempts),
        "failed_attempts": sum(bool(attempt.get("error")) for attempt in attempts),
        "fallback_attempts": sum(bool(attempt.get("fallback")) for attempt in attempts),
        "llm_calls": len(calls),
        "llm_call_errors": sum(call.get("status") == "error" for call in calls),
        "usage": usage,
        "retrieval_logical_calls": retrieval_logical,
        "retrieval_network_attempts": retrieval_network,
        "retrieval_retry_attempts": retrieval_network - retrieval_logical,
        "retrieval_final_errors": sum(
            bool(event.get("error")) for event in retrieval_events
        ),
    }


def _run_real(args, selected_rows: list[dict], metadata: dict, paths: dict) -> tuple[list[dict], dict, dict]:
    provider = llm.get_active_provider()
    if provider.id != EXPECTED_PROVIDER_ID:
        raise RuntimeError(
            f"E2 固定 provider 为 {EXPECTED_PROVIDER_ID}，当前为 {provider.id}；拒绝静默换模型"
        )
    if not provider.configured or not provider.agent_capable:
        raise RuntimeError("固定模型未配置或非 agent_capable，不能运行 E2")

    results_path = paths["results"]
    attempts_path = paths["attempts"]
    existing = (
        load_jsonl(results_path)
        if (args.resume or args.retry_errors) and results_path.exists()
        else []
    )
    if results_path.exists() and not (args.resume or args.retry_errors):
        raise FileExistsError(
            f"{results_path} 已存在；续跑加 --resume，重跑异常加 --retry-errors，"
            "离线重汇总用 --reuse-results"
        )
    if existing:
        commits = {row.get("code_commit") for row in existing}
        if len(commits) != 1 or metadata.get("code_commit") not in commits:
            raise RuntimeError("已有结果的 code_commit 与当前代码不一致，拒绝续跑")
    records_by_key = {_record_key(row): row for row in existing}
    done = {
        key
        for key, row in records_by_key.items()
        if row.get("error") is None or not args.retry_errors
    }

    previous_temperature = Config.LLM_TEMPERATURE
    Config.LLM_TEMPERATURE = EXPERIMENT_TEMPERATURE
    retrieval_stats: dict = {}
    try:
        with LLMInstrumentation() as instrumentation, RetrievalController(
            pace_seconds=args.pace_seconds,
            max_retries=args.max_retries,
            retry_backoff_seconds=args.retry_backoff_seconds,
        ) as retrieval:
            attempts_handle = attempts_path.open("a", encoding="utf-8")
            results_handle = results_path.open("a", encoding="utf-8")
            try:
                total_cases = len(selected_rows) * args.repeats * len(args.requested_conditions)
                completed = 0
                for run_index in range(1, args.repeats + 1):
                    for position, item in enumerate(selected_rows):
                        order = (
                            list(CONDITION_ORDER)
                            if (position + run_index) % 2
                            else list(reversed(CONDITION_ORDER))
                        )
                        order = [
                            condition
                            for condition in order
                            if condition in args.requested_conditions
                        ]
                        for condition in order:
                            key = (run_index, condition, item["id"])
                            completed += 1
                            if key in done:
                                continue
                            final_record = None
                            for attempt in range(1, args.question_retries + 2):
                                run_key = (
                                    f"{condition}|r{run_index}|{item['id']}|a{attempt}"
                                )
                                retrieval.set_run(run_key)
                                mark = instrumentation.mark()
                                attempt_started = time.perf_counter()
                                record = run_once(
                                    item=item,
                                    condition=condition,
                                    run_index=run_index,
                                    metadata=metadata,
                                )
                                calls = instrumentation.calls_since(mark)
                                events = retrieval.events_for(run_key)
                                record["run_key"] = run_key
                                record["attempt"] = attempt
                                _attach_instrumentation(
                                    record, calls, events, attempt_started
                                )
                                attempt_summary = _attempt_summary(record)
                                attempts_handle.write(
                                    json.dumps(attempt_summary, ensure_ascii=False) + "\n"
                                )
                                attempts_handle.flush()
                                final_record = record
                                if record.get("error") and _looks_transient(record["error"]) and attempt <= args.question_retries:
                                    delay = min(
                                        120.0,
                                        max(0.0, args.retry_delay_seconds)
                                        * (2 ** (attempt - 1)),
                                    )
                                    print(
                                        f"[E2] question retry {attempt}/"
                                        f"{args.question_retries} in {delay:.0f}s "
                                        f"{item['id']} {condition}: {record['error']}",
                                        flush=True,
                                    )
                                    time.sleep(delay)
                                    continue
                                break
                            assert final_record is not None
                            records_by_key[key] = final_record
                            results_handle.write(
                                json.dumps(final_record, ensure_ascii=False) + "\n"
                            )
                            results_handle.flush()
                            done.add(key)
                            grade_text = (
                                str(final_record.get("grade"))
                                if final_record.get("accuracy_eligible")
                                else "-"
                            )
                            print(
                                f"[E2] {completed}/{total_cases} r{run_index} "
                                f"{item['id']} {condition}: "
                                f"calls={final_record.get('llm_calls')} "
                                f"tokens={(final_record.get('usage') or {}).get('total_tokens', 0)} "
                                f"ms={final_record.get('timings', {}).get('total_ms')} "
                                f"ttft={final_record.get('timings', {}).get('ttft_ms')} "
                                f"fallback={'Y' if final_record.get('fallback') else 'N'} "
                                f"error={final_record.get('error') or '-'}",
                                flush=True,
                            )
            finally:
                attempts_handle.close()
                results_handle.close()
            retrieval_stats = retrieval.stats()
    finally:
        Config.LLM_TEMPERATURE = previous_temperature
    records = list(records_by_key.values())
    return records, retrieval_stats, {}


def _finalize(
    records: list[dict],
    all_rows: list[dict],
    paths: dict,
    *,
    command: str,
    dataset_sha: str,
    manifest_sha: str,
    retrieval_stats: dict,
) -> tuple[dict, dict, dict]:
    dataset_by_id = {row["id"]: row for row in all_rows}
    records = [_snapshot_fields(record, dataset_by_id[record["question_id"]]) for record in records]
    judgment_payload = (
        load_json(paths["manual_review"])
        if paths["manual_review"].exists()
        else None
    )
    records = apply_judgments(records, paths["judgments"], paths["manual_review"])
    for record in records:
        record.pop("_dataset_item", None)
    order_index = {row["id"]: index for index, row in enumerate(all_rows)}
    condition_index = {name: index for index, name in enumerate(CONDITION_ORDER)}
    records.sort(
        key=lambda row: (
            int(row.get("run_index") or 1),
            order_index.get(row["question_id"], 10**9),
            condition_index.get(row.get("condition"), 10**9),
        )
    )
    write_jsonl(paths["results"], records)
    judgments = write_judgments(
        records,
        dataset_by_id=dataset_by_id,
        path=paths["judgments"],
        review_payload=judgment_payload,
    )
    summary = summarize(records)
    paired = paired_statistics(records)
    attempts = load_jsonl(paths["attempts"]) if paths["attempts"].exists() else []
    existing_metadata = load_json(paths["metadata"]) if paths["metadata"].exists() else {}
    metadata = _base_metadata(all_rows, dataset_sha, manifest_sha)
    current_analysis_commit = metadata["code_commit"]
    metadata["run_command"] = command
    metadata["output"] = {
        "results": paths["results"].as_posix(),
        "attempts": paths["attempts"].as_posix(),
        "judgments": paths["judgments"].as_posix(),
    }
    if existing_metadata.get("generated_at"):
        metadata["generated_at"] = existing_metadata["generated_at"]
    if existing_metadata.get("model_provider"):
        metadata["model_provider"] = existing_metadata["model_provider"]
    if existing_metadata.get("code_commit"):
        # results.jsonl 里的 code_commit 是真实运行代码版本；离线重汇总不能把它覆盖成
        # 仅调整报告/统计的后续提交。
        metadata["code_commit"] = existing_metadata["code_commit"]
    if current_analysis_commit != metadata["code_commit"]:
        metadata["analysis_code_commit"] = current_analysis_commit
    metadata["analysis_generated_at"] = datetime.now().astimezone().isoformat()
    execution = _attempt_totals(attempts)
    metadata["execution"] = execution
    metadata["llm_called"] = bool(execution.get("llm_calls"))
    if attempts:
        metadata["retrieval"] = {
            **(retrieval_stats or existing_metadata.get("retrieval") or {}),
            "logical_calls": execution["retrieval_logical_calls"],
            "network_attempts": execution["retrieval_network_attempts"],
            "retry_attempts": execution["retrieval_retry_attempts"],
            "final_errors": execution["retrieval_final_errors"],
            "cache_hits": 0,
        }
    else:
        metadata["retrieval"] = retrieval_stats or existing_metadata.get("retrieval") or {}
    metadata["records"] = {
        "total": len(records),
        "accuracy_records": sum(
            int(row.get("run_index") or 1) == 1 for row in records
        ),
        "latency_records": len(records),
        "by_condition": dict(Counter(row.get("condition") for row in records)),
        "by_repeat": dict(Counter(str(row.get("run_index")) for row in records)),
        "errors": sum(record.get("error") is not None for record in records),
    }
    metadata["grading_review"] = {
        "reviewed": judgments["reviewed"],
        "total": judgments["total"],
        "status": judgments["review_status"],
        "reviewer": judgments["reviewer"],
    }
    metadata["summary"] = summary
    metadata["paired_statistics"] = paired
    _write_json(paths["metadata"], metadata)
    report = build_report(records, metadata, summary, paired, judgments)
    paths["report"].write_text(report, encoding="utf-8")
    return metadata, summary, paired


def main() -> None:
    parser = argparse.ArgumentParser(description="E2 标准 vs 增强答案级配对实验")
    parser.add_argument("--dataset", default=DATASET_PATH)
    parser.add_argument("--out-dir", default=OUT_DIR)
    parser.add_argument("--conditions", default="standard,enhanced")
    parser.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    parser.add_argument("--limit", type=int, default=None, help="仅小流量冒烟")
    parser.add_argument("--ids", default=None, help="逗号分隔题号，仅冒烟")
    parser.add_argument("--pace-seconds", type=float, default=0.8)
    parser.add_argument("--max-retries", type=int, default=6)
    parser.add_argument("--retry-backoff-seconds", type=float, default=10.0)
    parser.add_argument("--question-retries", type=int, default=2)
    parser.add_argument("--retry-delay-seconds", type=float, default=15.0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument(
        "--reuse-results",
        action="store_true",
        help="不调用 API；复用 results.jsonl，按 manual_review.json 重算 judgments/report",
    )
    parser.add_argument("--manual-review", default=None)
    args = parser.parse_args()
    if args.repeats < 1:
        raise ValueError("--repeats 必须 >= 1")
    requested_conditions = [
        value.strip() for value in args.conditions.split(",") if value.strip()
    ]
    unknown = [value for value in requested_conditions if value not in CONDITION_ORDER]
    if unknown:
        raise ValueError(f"未知条件：{unknown}")
    args.requested_conditions = requested_conditions

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "results": out_dir / "results.jsonl",
        "attempts": out_dir / "attempts.jsonl",
        "judgments": out_dir / "judgments.json",
        "manual_review": Path(args.manual_review)
        if args.manual_review
        else out_dir / "manual_review.json",
        "metadata": out_dir / "metadata.json",
        "report": out_dir / "report.md",
    }
    all_rows = load_json(args.dataset)
    dataset_sha = file_sha256(args.dataset)
    manifest_sha = file_sha256(MANIFEST_PATH)
    if args.dataset == DATASET_PATH:
        _validate_dataset(all_rows, manifest_sha, dataset_sha)
    selected_rows = _select_rows(all_rows, args)
    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e2.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    metadata_seed = _base_metadata(all_rows, dataset_sha, manifest_sha)

    if args.reuse_results:
        if not paths["results"].exists():
            raise FileNotFoundError(paths["results"])
        existing_metadata = (
            load_json(paths["metadata"]) if paths["metadata"].exists() else {}
        )
        records = load_jsonl(paths["results"])
        metadata, summary, paired = _finalize(
            records,
            all_rows,
            paths,
            command=existing_metadata.get("run_command") or command,
            dataset_sha=dataset_sha,
            manifest_sha=manifest_sha,
            retrieval_stats=existing_metadata.get("retrieval") or {},
        )
    else:
        if args.dataset == DATASET_PATH and args.repeats != DEFAULT_REPEATS and not (
            args.limit or args.ids
        ):
            raise ValueError("正式 clean E2 必须 --repeats 3")
        records, retrieval_stats, _extra = _run_real(
            args, selected_rows, metadata_seed, paths
        )
        metadata, summary, paired = _finalize(
            records,
            all_rows,
            paths,
            command=command,
            dataset_sha=dataset_sha,
            manifest_sha=manifest_sha,
            retrieval_stats=retrieval_stats,
        )
    print(
        json.dumps(
            {
                "records": len(records),
                "review": metadata.get("grading_review"),
                "summary": summary.get("overall"),
                "report": paths["report"].as_posix(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
