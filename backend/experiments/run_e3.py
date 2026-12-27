"""E3：第二轮触发决策 Before/After 配对实验。

Before 仅让 coverage=partial/missing 触发缺口补查；After 使用现行显式依赖、
链式池与缺口池。两种条件都在同一代码、模型、提示词与温度下真实调用增强模式。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import inspect
import json
import re
import shlex
import sys
import threading
import time
import unicodedata
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import agent_tools  # noqa: E402
import llm  # noqa: E402
import orchestrator  # noqa: E402
from config import Config  # noqa: E402
from experiments.runner import (  # noqa: E402
    collect_metadata,
    file_sha256,
    load_json,
    load_jsonl,
    write_jsonl,
)
from experiments.stats import bootstrap_mean_ci, mcnemar_test  # noqa: E402

DATASET_PATH = "docs/experiments/datasets/qa_v2_clean_e3.json"
MANIFEST_PATH = "docs/experiments/datasets/manifest_clean.json"
OUT_DIR = "docs/experiments/e3"
EXPERIMENT_TEMPERATURE = 0.0
GRADING_RUBRIC_VERSION = "e3-answer-rubric-v1"

CONDITIONS = {
    "Before": {
        "trigger_rule": orchestrator.TRIGGER_RULE_COVERAGE_ONLY,
        "enable_chain_pool": False,
        "enable_gap_pool": True,
    },
    "After": {
        "trigger_rule": orchestrator.TRIGGER_RULE_EXPLICIT,
        "enable_chain_pool": True,
        "enable_gap_pool": True,
    },
}
CONDITION_ORDER = ("Before", "After")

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


def _safe_error(exc_or_text) -> str:
    """异常文本可归档，但去除任何形似密钥的片段并限制长度。"""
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
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        number = value.get(key)
        if isinstance(number, int) and not isinstance(number, bool):
            result[key] = number
    return result


class LLMInstrumentation:
    """按逻辑调用记录真实 LLM 请求、异常与 usage；不改提示词和返回契约。"""

    def __init__(self):
        self.calls: list[dict] = []
        self._lock = threading.Lock()
        self._originals: dict[str, object] = {}

    def __enter__(self):
        for name in ("invoke", "invoke_json", "stream"):
            original = getattr(llm, name)
            self._originals[name] = original
        llm.invoke = self._wrap_sync("invoke", self._originals["invoke"])
        llm.invoke_json = self._wrap_json(self._originals["invoke_json"])
        llm.stream = self._wrap_stream(self._originals["stream"])
        return self

    def __exit__(self, exc_type, exc, tb):
        for name, original in self._originals.items():
            setattr(llm, name, original)
        return False

    def _record(self, record: dict) -> None:
        with self._lock:
            self.calls.append(record)

    def _wrap_sync(self, name: str, original):
        signature = inspect.signature(original)

        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            record = {"kind": name, "status": "ok", "usage": {}}
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                temperature = bound.arguments.get("temperature")
                record["temperature"] = temperature
                record["max_tokens"] = bound.arguments.get("max_tokens")
                return original(*bound.args, **bound.kwargs)
            except Exception as exc:  # noqa: BLE001 - 记录后原样抛出
                record.update(
                    status="error",
                    error_type=type(exc).__name__,
                    error=_safe_error(exc),
                )
                raise
            finally:
                record["elapsed_ms"] = round(
                    (time.perf_counter() - started) * 1000, 1
                )
                self._record(record)

        return wrapped

    def _wrap_json(self, original):
        signature = inspect.signature(original)

        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            local_usage: dict = {}
            caller_usage = None
            record = {"kind": "invoke_json", "status": "ok", "usage": {}}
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
                record["usage"] = _usage_copy(local_usage)
                if caller_usage is not None:
                    caller_usage.clear()
                    caller_usage.update(local_usage)
                record["elapsed_ms"] = round(
                    (time.perf_counter() - started) * 1000, 1
                )
                self._record(record)

        return wrapped

    def _wrap_stream(self, original):
        signature = inspect.signature(original)

        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            local_usage: dict = {}
            caller_usage = None
            record = {"kind": "stream", "status": "ok", "usage": {}}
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
                    yield token
            except Exception as exc:  # noqa: BLE001
                record.update(
                    status="error",
                    error_type=type(exc).__name__,
                    error=_safe_error(exc),
                )
                raise
            finally:
                record["usage"] = _usage_copy(local_usage)
                if caller_usage is not None:
                    caller_usage.clear()
                    caller_usage.update(local_usage)
                record["elapsed_ms"] = round(
                    (time.perf_counter() - started) * 1000, 1
                )
                self._record(record)

        return wrapped

    def snapshot(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self.calls)


class RetrievalController:
    """串行限速 + 瞬时错误重试 + 同查询/同配置跨条件复用。

    只替换实验进程内的检索入口；返回结构与生产函数完全一致。缓存避免同一
    子查询在 Before/After 中重复占用 Embedding/Reranker 配额，也消除重排波动。
    """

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
        self._cache: dict[tuple, dict] = {}
        self._cache_origin: dict[tuple, str] = {}
        self._events: list[dict] = []
        self._last_started: float | None = None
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
        bound = self._signature.bind(*args, **kwargs)
        bound.apply_defaults()
        config_key = tuple(
            (name, repr(value))
            for name, value in sorted(bound.arguments.items())
        )

        def controlled_search(query: str) -> dict:
            key = (config_key, (query or "").strip())
            with self._lock:
                if key in self._cache:
                    self._events.append(
                        {
                            "run_key": self._current_run,
                            "query": key[1],
                            "cache_hit": True,
                            "cache_from": self._cache_origin[key],
                            "attempts": 0,
                            "elapsed_ms": 0.0,
                            "errors": [],
                        }
                    )
                    return copy.deepcopy(self._cache[key])

                started = time.perf_counter()
                retry_errors: list[str] = []
                attempts = 0
                while True:
                    attempts += 1
                    self._pace()
                    try:
                        result = search(query)
                        self._cache[key] = copy.deepcopy(result)
                        self._cache_origin[key] = self._current_run or "unknown"
                        self._events.append(
                            {
                                "run_key": self._current_run,
                                "query": key[1],
                                "cache_hit": False,
                                "cache_from": None,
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
                                f"[E3] retrieval retry {attempts}/{self.max_retries} "
                                f"in {delay:.0f}s: {message}",
                                flush=True,
                            )
                            time.sleep(delay)
                            continue
                        self._events.append(
                            {
                                "run_key": self._current_run,
                                "query": key[1],
                                "cache_hit": False,
                                "cache_from": None,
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
            misses = [event for event in self._events if not event["cache_hit"]]
            hits = [event for event in self._events if event["cache_hit"]]
            retries = sum(max(0, event["attempts"] - 1) for event in misses)
            errors = sum(1 for event in misses if event.get("error"))
            return {
                "unique_network_queries": len(self._cache),
                "network_calls": len(misses),
                "cache_hits": len(hits),
                "retry_attempts": retries,
                "final_errors": errors,
                "pace_seconds": self.pace_seconds,
                "max_retries": self.max_retries,
                "retry_backoff_seconds": self.retry_backoff_seconds,
            }


def _normalize_match(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").lower()
    value = value.replace("**", "").replace("`", "")
    value = re.sub(r"\s+", "", value)
    value = re.sub(r"(?<=\d),(?=\d)", "", value)
    return value


def _decimal_texts(text: str) -> set[str]:
    result: set[str] = set()
    compact = _normalize_match(text)
    for token in re.findall(r"(?<![a-z])\d+(?:\.\d+)?", compact):
        try:
            number = Decimal(token).normalize()
            result.add(format(number, "f"))
        except InvalidOperation:
            result.add(token)
    return result


def grade_answer(answer: str, item: dict, error: str | None = None) -> tuple[int, str]:
    """自动初判：精确文本/关键数值/关键证据三层，供后续逐题复核。

    4 分要求 required_all 在忽略空白、千分位和 Markdown 强调后完整出现；
    关键数值齐全但措辞/格式不同给 3；只答对部分要点给 2；有实质作答但未命中
    要点给 1；空答、拒答或系统异常给 0。
    """
    if error:
        return 0, "系统异常或未完成"
    raw = (answer or "").strip()
    compact = _normalize_match(raw)
    if not compact or compact in {_normalize_match(x) for x in _EMPTY_ANSWERS}:
        return 0, "空答或拒答"

    required = [_normalize_match(x) for x in item.get("required_all") or []]
    if required and all(value and value in compact for value in required):
        return 4, "required_all 归一化后完整命中"

    expected_numbers = _decimal_texts(" ".join(item.get("required_all") or []))
    answer_numbers = _decimal_texts(raw)
    numbers_complete = bool(expected_numbers) and expected_numbers <= answer_numbers
    needles = [_normalize_match(x) for x in item.get("answer_must_contain") or []]
    needle_hits = [value for value in needles if value and value in compact]
    if numbers_complete:
        return 3, "参考答案中的关键数值齐全，但措辞或格式不同"
    if not expected_numbers and needles and len(needle_hits) == len(needles):
        return 3, "关键短语齐全，但措辞或格式不同"
    if needle_hits or (expected_numbers & answer_numbers):
        return 2, "仅命中部分关键事实或来源数值"
    return 1, "有实质回答但未命中参考答案要点"


def _sum_usage(calls: list[dict]) -> dict:
    totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    missing = 0
    for call in calls:
        usage = call.get("usage") or {}
        if call.get("kind") in ("invoke_json", "stream") and not usage:
            missing += 1
        for key in totals:
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                totals[key] += value
    return {**totals, "usage_missing_calls": missing}


def _round_two_entries(trace: dict) -> list[dict]:
    return [
        entry
        for entry in trace.get("sub_questions") or []
        if entry.get("pool") in (orchestrator.POOL_CHAIN, orchestrator.POOL_GAP)
    ]


def _record_from_run(
    *,
    item: dict,
    condition: str,
    config: dict,
    answer: str,
    sources: list[dict],
    events: list[dict],
    trace: dict,
    calls: list[dict],
    retrieval_events: list[dict],
    wall_ms: float,
    error: str | None,
    attempt_history: list[dict],
    metadata: dict,
) -> dict:
    decision = trace.get("trigger_decision") or {}
    triggered = bool(decision.get("triggered", False))
    gold = bool(item.get("needs_round2"))
    if gold and triggered:
        cell = "TP"
    elif gold:
        cell = "FN"
    elif triggered:
        cell = "FP"
    else:
        cell = "TN"

    round_two = _round_two_entries(trace)
    round_two_usage = [
        entry.get("usage") or {}
        for entry in round_two
        if entry.get("usage")
    ]
    extra_calls = len(round_two_usage)
    extra_tokens = sum(
        int(usage.get("total_tokens") or 0) for usage in round_two_usage
    )
    usage = _sum_usage(calls)
    auto_grade, auto_reason = grade_answer(answer, item, error=error)
    model = trace.get("model") or {}
    timings = trace.get("timings") or {}
    stages = [
        event
        for event in events
        if not ("token" in event or "done" in event)
    ]
    return {
        "experiment": "E3",
        "condition": condition,
        "condition_config": config,
        "question_id": item["id"],
        "question": item["question"],
        "domain": item.get("domain", "unknown"),
        "type": item.get("type", "unknown"),
        "difficulty": item.get("difficulty"),
        "needs_round2_gold": gold,
        "e3_label": item.get("e3_label"),
        "reference_answer": item.get("reference_answer") or [],
        "required_all": item.get("required_all") or [],
        "answer_must_contain": item.get("answer_must_contain") or [],
        "answer": answer,
        "sources": sources,
        "stage_events": stages,
        "triggered_round2": triggered,
        "confusion_cell": cell,
        "trigger_decision": decision,
        "round_two_sub_questions": len(round_two),
        "round_two_pools": [
            entry.get("pool") for entry in round_two
        ],
        "round_two_answers": [
            {
                "id": entry.get("id"),
                "pool": entry.get("pool"),
                "query": entry.get("query"),
                "answer": entry.get("answer"),
                "coverage": entry.get("coverage"),
                "error": entry.get("error"),
                "usage": entry.get("usage") or {},
            }
            for entry in round_two
        ],
        "fallback": bool(trace.get("fallback")),
        "fallback_reason": trace.get("fallback_reason"),
        "single_hop": bool(trace.get("single_hop")),
        "rounds": trace.get("rounds"),
        "timings": {
            **timings,
            "wall_ms": round(wall_ms, 1),
        },
        "llm_calls": len(calls),
        "extra_llm_calls": extra_calls,
        "usage": usage,
        "extra_usage": {
            "total_tokens": extra_tokens,
            "calls": extra_calls,
        },
        "llm_call_log": calls,
        "retrieval_log": retrieval_events,
        "trace": trace,
        "model": model,
        "temperature": EXPERIMENT_TEMPERATURE,
        "grade_auto": auto_grade,
        "grade_reason_auto": auto_reason,
        "grade": auto_grade,
        "grade_reason": auto_reason,
        "grade_source": "auto_rubric_v1",
        "reviewed": False,
        "attempts": len(attempt_history) + 1,
        "attempt_history": attempt_history,
        "code_commit": metadata["code_commit"],
        "data_version": metadata["data_version"],
        "timestamp": datetime.now().astimezone().isoformat(),
        "error": error,
    }


def _transient_failure(
    *,
    error: str | None,
    calls: list[dict],
    retrieval_events: list[dict],
    trace: dict,
) -> bool:
    texts = [error or ""]
    texts.extend(call.get("error") or "" for call in calls)
    texts.extend(event.get("error") or "" for event in retrieval_events)
    texts.extend(
        entry.get("error") or "" for entry in trace.get("sub_questions") or []
    )
    return any(_looks_transient(text) for text in texts if text)


def run_question(
    item: dict,
    condition: str,
    *,
    metadata: dict,
    retrieval: RetrievalController,
    question_retries: int,
    retry_delay_seconds: float,
) -> dict:
    """真实运行一条条件；仅对明确的网络/限流类失败整题重试并保留尝试记录。"""
    config = CONDITIONS[condition]
    attempt_history: list[dict] = []
    last_record: dict | None = None
    for attempt in range(1, question_retries + 2):
        run_key = f"{condition}::{item['id']}::attempt-{attempt}"
        retrieval.set_run(run_key)
        trace: dict = {}
        events: list[dict] = []
        error = None
        wall_started = time.perf_counter()
        with LLMInstrumentation() as instrumentation:
            try:
                for raw_event in orchestrator.run_enhanced(
                    item["question"],
                    "admin",
                    None,
                    trace,
                    trigger_rule=config["trigger_rule"],
                    enable_chain_pool=config["enable_chain_pool"],
                    enable_gap_pool=config["enable_gap_pool"],
                    routing_policy=orchestrator.ROUTING_LEGACY_PARALLEL,
                ):
                    events.append(json.loads(raw_event))
            except Exception as exc:  # noqa: BLE001 - 实验必须落盘失败记录
                error = _safe_error(exc)
        calls = instrumentation.snapshot()
        retrieval_events = retrieval.events_for(run_key)
        wall_ms = (time.perf_counter() - wall_started) * 1000

        answer = "".join(event.get("token", "") for event in events if "token" in event)
        done = next(
            (event for event in reversed(events) if event.get("done")),
            {},
        )
        last_record = _record_from_run(
            item=item,
            condition=condition,
            config=config,
            answer=answer,
            sources=done.get("sources") or [],
            events=events,
            trace=trace,
            calls=calls,
            retrieval_events=retrieval_events,
            wall_ms=wall_ms,
            error=error,
            attempt_history=copy.deepcopy(attempt_history),
            metadata=metadata,
        )
        transient = _transient_failure(
            error=error,
            calls=calls,
            retrieval_events=retrieval_events,
            trace=trace,
        )
        if not transient or attempt > question_retries:
            return last_record
        attempt_history.append(
            {
                "attempt": attempt,
                "transient": True,
                "error": error,
                "call_errors": [
                    call.get("error") for call in calls if call.get("error")
                ],
                "retrieval_errors": [
                    event.get("error")
                    for event in retrieval_events
                    if event.get("error")
                ],
                "round": last_record["rounds"],
                "grade_auto": last_record["grade_auto"],
            }
        )
        print(
            f"[E3] question retry {condition}/{item['id']} "
            f"attempt={attempt}/{question_retries + 1}",
            flush=True,
        )
        time.sleep(retry_delay_seconds * attempt)
    assert last_record is not None
    return last_record


def _base_metadata(rows: list[dict], args, retrieval_stats: dict | None) -> dict:
    metadata = collect_metadata()
    provider = llm.get_active_provider()
    result_rows = [row for row in rows if "condition" in row]
    if result_rows:
        unique_questions = {}
        for row in result_rows:
            unique_questions.setdefault(row["question_id"], row)
        dataset_rows = list(unique_questions.values())
    else:
        dataset_rows = rows
    counts_by_type = Counter(row.get("type") for row in dataset_rows)
    counts_by_domain = Counter(row.get("domain") for row in dataset_rows)
    metadata.update(
        {
            "experiment": "E3",
            "title": "第二轮触发决策 Before/After 配对实验",
            "llm_called": True,
            "model_id": provider.id,
            "model": provider.model,
            "model_provider": {
                "id": provider.id,
                "name": provider.name,
                "platform": provider.platform,
                "model": provider.model,
                "base_url": provider.base_url,
                "agent_capable": provider.agent_capable,
            },
            "temperature": EXPERIMENT_TEMPERATURE,
            "temperature_note": "实验进程将 Config.LLM_TEMPERATURE 固定为 0.0；invoke_json 默认 0.0。",
            "dataset": args.dataset,
            "dataset_sha256": file_sha256(args.dataset),
            "manifest": MANIFEST_PATH,
            "manifest_sha256": file_sha256(MANIFEST_PATH),
            "dataset_counts": {
                "total": len(dataset_rows),
                "by_type": dict(sorted(counts_by_type.items())),
                "by_domain": dict(sorted(counts_by_domain.items())),
                "needs_round2_true": sum(
                    1
                    for row in dataset_rows
                    if row.get("needs_round2", row.get("needs_round2_gold")) is True
                ),
                "needs_round2_false": sum(
                    1
                    for row in dataset_rows
                    if row.get("needs_round2", row.get("needs_round2_gold")) is False
                ),
            },
            "query_role": "admin",
            "history": None,
            "conditions": [
                {"name": name, **CONDITIONS[name]} for name in CONDITION_ORDER
            ],
            "before_definition": (
                "trigger_rule=coverage_only；仅 coverage=partial/missing 进入缺口池，"
                "依赖型待定子问题被记录为 ignored，不进入链式池。"
            ),
            "after_definition": (
                "trigger_rule=explicit + enable_chain_pool + enable_gap_pool；"
                "显式 depends_on 与 coverage 缺口均可触发第二轮。"
            ),
            "protocol": (
                "同题 Before/After 配对；temperature=0；每题独立无历史；"
                "真实规划/子答案/合成 LLM 调用。"
            ),
            "run_command": getattr(args, "run_command", None),
            "retrieval_protocol": (
                "实验进程内串行限速；相同角色/配置/查询的检索结果跨条件复用，"
                "首次未命中才真实调用 Embedding + Reranker；限流/网络错误指数退避重试。"
            ),
            "grading_rubric_version": GRADING_RUBRIC_VERSION,
            "grading_rubric": {
                "4": "完全正确：required_all 归一化后完整出现且无实质错误",
                "3": "基本正确：关键数值/要点齐全，仅措辞或格式不同",
                "2": "部分正确：只答对部分要点或仅列出部分来源数值",
                "1": "错误：有实质作答但未命中正确要点",
                "0": "拒答、空答或系统错误（特殊状态，不属于 1~4 的实质质量档）",
            },
            "code_commit": (
                result_rows[0].get("code_commit")
                if result_rows and result_rows[0].get("code_commit")
                else metadata["code_commit"]
            ),
            "run": {
                "rows": len(result_rows),
                "conditions": dict(
                    Counter(row["condition"] for row in result_rows)
                ),
                "errors": sum(1 for row in result_rows if row.get("error")),
                "transient_retry_rows": sum(
                    1 for row in result_rows if row.get("attempts", 1) > 1
                ),
                "fallbacks": sum(
                    1 for row in result_rows if row.get("fallback")
                ),
                "single_hop_standard_paths": sum(
                    1
                    for row in result_rows
                    if row.get("single_hop") and not row.get("fallback")
                ),
                "llm_calls_total": sum(
                    int(row.get("llm_calls") or 0) for row in result_rows
                ),
                "tokens_total": sum(
                    int((row.get("usage") or {}).get("total_tokens") or 0)
                    for row in result_rows
                ),
                "usage_missing_calls": sum(
                    int((row.get("usage") or {}).get("usage_missing_calls") or 0)
                    for row in result_rows
                ),
                "trigger_pool_task_counts": dict(
                    Counter(
                        pool
                        for row in result_rows
                        for pool in ((row.get("trigger_decision") or {}).get("matched_pools") or [])
                    )
                ),
                "pending_dependencies_detected": sum(
                    bool((row.get("trigger_decision") or {}).get("pending_dependency_ids"))
                    for row in result_rows
                ),
            },
            "retrieval_cache": retrieval_stats or {},
        }
    )
    return metadata


def _judgment_map(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    payload = load_json(path)
    return {
        f"{entry['condition']}::{entry['question_id']}": entry
        for entry in payload.get("items") or []
    }


def _review_overrides(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {}
    return load_json(path)


def apply_judgments(
    records: list[dict],
    judgments_path: Path,
    review_overrides_path: Path | None = None,
) -> list[dict]:
    """把可审计的逐题复核结果写回内存记录；未复核项保留自动初判。

    review_overrides_path 存在时表示已完成全量助手复核：未单列覆盖的题沿用
    自动档并标记 reviewed；单列项给最终档与复核理由。自动档始终保留。
    """
    existing = _judgment_map(judgments_path)
    review = _review_overrides(review_overrides_path)
    overrides = review.get("overrides") or {}
    full_review = bool(review)
    default_reviewed_rationale = review.get(
        "default_rationale", "逐题逐答案复核，与自动初判一致。"
    )
    updated = []
    for row in records:
        key = f"{row['condition']}::{row['question_id']}"
        judgment = existing.get(key) or {}
        override = overrides.get(key) or {}
        if full_review:
            final_level = override.get(
                "final_level", row.get("grade_auto", 0)
            )
        else:
            final_level = judgment.get(
                "final_level", row.get("grade_auto", row.get("grade", 0))
            )
        if not isinstance(final_level, int) or not 0 <= final_level <= 4:
            raise ValueError(f"非法判分：{key} -> {final_level}")
        row = dict(row)
        row["grade"] = final_level
        row["reviewed"] = bool(
            full_review or judgment.get("reviewed", False)
        )
        row["grade_source"] = (
            "assistant_review" if row["reviewed"] else "auto_rubric_v1"
        )
        if full_review:
            row["grade_reason"] = override.get(
                "rationale", default_reviewed_rationale
            )
        else:
            row["grade_reason"] = judgment.get(
                "rationale", row.get("grade_reason_auto", "")
            )
        updated.append(row)
    return updated


def write_judgments(records: list[dict], path: Path) -> dict:
    existing = _judgment_map(path)
    items = []
    for row in records:
        key = f"{row['condition']}::{row['question_id']}"
        previous = existing.get(key) or {}
        reviewed = bool(
            row.get("reviewed", False) or previous.get("reviewed", False)
        )
        final_level = row.get(
            "grade", previous.get("final_level", row.get("grade_auto", 0))
        )
        items.append(
            {
                "condition": row["condition"],
                "question_id": row["question_id"],
                "auto_level": row["grade_auto"],
                "auto_reason": row["grade_reason_auto"],
                "final_level": final_level,
                "rationale": row.get(
                    "grade_reason",
                    previous.get("rationale", row["grade_reason_auto"]),
                ),
                "reviewed": reviewed,
            }
        )
    payload = {
        "rubric_version": GRADING_RUBRIC_VERSION,
        "review_status": (
            "all_reviewed"
            if items and all(item["reviewed"] for item in items)
            else "partially_reviewed"
        ),
        "reviewer_note": "0 为拒答/空/系统错误特殊状态；1~4 为实质答案质量档。",
        "items": items,
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return payload


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def summarize_e3(records: list[dict]) -> dict:
    summary: dict[str, dict] = {}
    for condition in CONDITION_ORDER:
        rows = [row for row in records if row["condition"] == condition]
        if not rows:
            continue
        tp = sum(row["confusion_cell"] == "TP" for row in rows)
        fn = sum(row["confusion_cell"] == "FN" for row in rows)
        fp = sum(row["confusion_cell"] == "FP" for row in rows)
        tn = sum(row["confusion_cell"] == "TN" for row in rows)
        precision = _rate(tp, tp + fp)
        recall = _rate(tp, tp + fn)
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision is not None and recall is not None and precision + recall
            else None
        )
        grades = Counter(int(row["grade"]) for row in rows)
        valid = [row for row in rows if not row.get("error")]
        round_two_entries = [
            entry
            for row in rows
            for entry in _round_two_entries(row.get("trace") or {})
        ]
        trigger_pool_tasks = Counter(
            pool
            for row in rows
            for pool in (
                (row.get("trigger_decision") or {}).get("matched_pools") or []
            )
        )

        def mean(key: str, source=valid) -> float | None:
            values = [float(row.get(key) or 0) for row in source]
            return sum(values) / len(values) if values else None

        def usage_mean(key: str) -> float | None:
            values = [
                float((row.get("usage") or {}).get(key) or 0) for row in valid
            ]
            return sum(values) / len(values) if values else None

        by_type = {}
        for kind in sorted({row["type"] for row in rows}):
            sub = [row for row in rows if row["type"] == kind]
            by_type[kind] = {
                "n": len(sub),
                "triggered": sum(bool(row["triggered_round2"]) for row in sub),
                "confusion": dict(
                    sorted(Counter(row["confusion_cell"] for row in sub).items())
                ),
                "grade_counts": {
                    str(level): sum(int(row["grade"]) == level for row in sub)
                    for level in (4, 3, 2, 1, 0)
                },
                "mean_grade": (
                    sum(int(row["grade"]) for row in sub) / len(sub) if sub else None
                ),
            }
        summary[condition] = {
            "total": len(rows),
            "valid": len(valid),
            "errors": len(rows) - len(valid),
            "confusion": {"TP": tp, "FN": fn, "FP": fp, "TN": tn},
            "miss_rate": _rate(fn, tp + fn),
            "over_trigger_rate": _rate(fp, fp + tn),
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "trigger_accuracy": _rate(tp + tn, len(rows)),
            "trigger_rate": _rate(tp + fp, len(rows)),
            "grade_counts": {
                str(level): grades.get(level, 0) for level in (4, 3, 2, 1, 0)
            },
            "complete_rate": _rate(grades.get(4, 0), len(rows)),
            "usable_rate": _rate(grades.get(4, 0) + grades.get(3, 0), len(rows)),
            "mean_grade": sum(int(row["grade"]) for row in rows) / len(rows),
            "avg_llm_calls": mean("llm_calls"),
            "avg_extra_llm_calls": mean("extra_llm_calls"),
            "avg_total_tokens": usage_mean("total_tokens"),
            "avg_prompt_tokens": usage_mean("prompt_tokens"),
            "avg_completion_tokens": usage_mean("completion_tokens"),
            "avg_extra_tokens": (
                sum((row.get("extra_usage") or {}).get("total_tokens", 0) for row in valid)
                / len(valid)
                if valid
                else None
            ),
            "total_tokens": sum(
                (row.get("usage") or {}).get("total_tokens", 0) for row in valid
            ),
            "extra_tokens": sum(
                (row.get("extra_usage") or {}).get("total_tokens", 0) for row in valid
            ),
            "avg_wall_ms": (
                sum(float((row.get("timings") or {}).get("wall_ms") or 0) for row in valid)
                / len(valid)
                if valid
                else None
            ),
            "fallbacks": sum(bool(row.get("fallback")) for row in rows),
            "single_hop_standard_paths": sum(
                bool(row.get("single_hop")) and not bool(row.get("fallback"))
                for row in rows
            ),
            "trigger_pool_task_counts": dict(trigger_pool_tasks),
            "round_two_scheduled_total": len(round_two_entries),
            "round_two_scheduled_by_pool": dict(
                Counter(entry.get("pool") for entry in round_two_entries)
            ),
            "round_two_with_usage_total": sum(
                bool(entry.get("usage")) for entry in round_two_entries
            ),
            "pending_dependencies_detected": sum(
                bool(
                    (row.get("trigger_decision") or {}).get(
                        "pending_dependency_ids"
                    )
                )
                for row in rows
            ),
            "ignored_dependencies_detected": sum(
                bool(
                    (row.get("trigger_decision") or {}).get(
                        "ignored_dependency_ids"
                    )
                )
                for row in rows
            ),
            "by_type": by_type,
        }
    return summary


def compare_conditions(records: list[dict]) -> dict:
    before = {row["question_id"]: row for row in records if row["condition"] == "Before"}
    after = {row["question_id"]: row for row in records if row["condition"] == "After"}
    ids = sorted(set(before) & set(after))
    if not ids:
        return {}

    def paired(values_before, values_after) -> tuple[dict, dict[str, float | None]]:
        pairs = list(zip(values_before, values_after))
        test = mcnemar_test(pairs)
        first = sum(a and not b for a, b in pairs)
        second = sum(b and not a for a, b in pairs)
        rates = {
            "before_rate": sum(1 for a, _ in pairs if a) / len(pairs),
            "after_rate": sum(1 for _, b in pairs if b) / len(pairs),
            "before_only": first,
            "after_only": second,
            "delta_pp": (
                sum(1 for _, b in pairs if b) - sum(1 for a, _ in pairs if a)
            )
            / len(pairs)
            * 100,
            **test,
        }
        return rates, {}

    complete, _ = paired(
        [before[q]["grade"] == 4 for q in ids],
        [after[q]["grade"] == 4 for q in ids],
    )
    usable, _ = paired(
        [before[q]["grade"] >= 3 for q in ids],
        [after[q]["grade"] >= 3 for q in ids],
    )
    trigger_correct, _ = paired(
        [
            bool(before[q]["triggered_round2"])
            == bool(before[q]["needs_round2_gold"])
            for q in ids
        ],
        [
            bool(after[q]["triggered_round2"])
            == bool(after[q]["needs_round2_gold"])
            for q in ids
        ],
    )
    score_diff = [after[q]["grade"] - before[q]["grade"] for q in ids]
    score_low, score_high = bootstrap_mean_ci(score_diff)
    token_diff = [
        int((after[q].get("usage") or {}).get("total_tokens") or 0)
        - int((before[q].get("usage") or {}).get("total_tokens") or 0)
        for q in ids
    ]
    token_low, token_high = bootstrap_mean_ci(token_diff)
    return {
        "paired": len(ids),
        "complete_correct": complete,
        "usable": usable,
        "trigger_correct": trigger_correct,
        "score_delta_after_minus_before": sum(score_diff) / len(score_diff),
        "score_delta_ci_low": score_low,
        "score_delta_ci_high": score_high,
        "token_delta_after_minus_before": sum(token_diff) / len(token_diff),
        "token_delta_ci_low": token_low,
        "token_delta_ci_high": token_high,
        "score_changed": sum(delta != 0 for delta in score_diff),
    }


def _pct(value) -> str:
    if value is None:
        return "—"
    return f"{float(value):.2%}"


def _num(value, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}"


def _answer_preview(value: str, limit: int = 180) -> str:
    clean = " ".join((value or "").split()).replace("|", "\\|")
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def build_e3_report(
    records: list[dict],
    metadata: dict,
    *,
    output_path: str,
    command: str,
) -> str:
    summary = summarize_e3(records)
    comparison = compare_conditions(records)
    anchor_condition = next(
        (name for name in CONDITION_ORDER if name in summary),
        CONDITION_ORDER[0],
    )
    positive_total = sum(
        bool(row["needs_round2_gold"])
        for row in records
        if row["condition"] == anchor_condition
    )
    evaluated_total = sum(
        row["condition"] == anchor_condition for row in records
    )
    negative_total = evaluated_total - positive_total
    lines = [
        "# E3 第二轮触发决策实验报告",
        "",
        "## 实验问题与受控条件",
        "",
        "研究问题：仅由 coverage 标签触发第二轮，与显式依赖 + 链式池 + 缺口池相比，"
        "漏触发、过度触发与最终答案质量如何变化。",
        "",
        "- Before：`trigger_rule=coverage_only`、`enable_chain_pool=false`、"
        "`enable_gap_pool=true`。依赖型待定子问题只审计、不触发链式延伸。",
        "- After：`trigger_rule=explicit`、`enable_chain_pool=true`、"
        "`enable_gap_pool=true`，即当前生产默认行为。",
        "- 两条件使用同一模型、提示词、温度、数据与检索实现；Before 不是旧 commit。",
        "",
        "## 数据与复现",
        "",
        f"- 数据：`{metadata['dataset']}`（冻结版本 qa_v2.1-clean；34 条："
        "24 条链式正例 + 10 条单跳负例）。",
        f"- 数据 SHA-256：`{metadata['dataset_sha256']}`。",
        f"- 分支：`{metadata['branch']}`；代码提交：`{metadata['code_commit']}`。",
        f"- 模型：`{metadata['model_id']}` / `{metadata['model']}`；"
        f"温度：`{metadata['temperature']}`；查询角色：`admin`；无历史。",
        f"- Embedding：`{metadata.get('embedding_model')}`；"
        f"Reranker：`{metadata.get('reranker_model')}`。",
        f"- 索引：{metadata['data_version']}。",
        f"- 运行命令：`{command}`。",
        f"- 检索协议：{metadata['retrieval_protocol']}",
        "",
        "## 表 E3-1 触发决策混淆矩阵",
        "",
        "| 条件 | 金标准需要第二轮 | 系统触发（TP） | 系统未触发（FN，漏触发） | 金标准不需要 | 系统触发（FP，过度触发） | 系统未触发（TN） |",
        "| --- | --- | ---: | ---: | --- | ---: | ---: |",
    ]
    for condition in CONDITION_ORDER:
        if condition not in summary:
            continue
        conf = summary[condition]["confusion"]
        lines.append(
            f"| {condition} | {positive_total} | {conf['TP']} | {conf['FN']} | {negative_total} | "
            f"{conf['FP']} | {conf['TN']} |"
        )

    lines += [
        "",
        "## 表 E3-2 触发效果、答案质量与成本",
        "",
        "| 条件 | 漏触发率 | 过度触发率 | Precision | Recall | F1 | 完全正确率(4) | 可用率(≥3) | 平均分(0~4) | 平均调用 | 其中二轮调用 | 平均 token | 平均二轮 token | 平均耗时 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition in CONDITION_ORDER:
        if condition not in summary:
            continue
        stats = summary[condition]
        lines.append(
            f"| {condition} | {_pct(stats['miss_rate'])} | "
            f"{_pct(stats['over_trigger_rate'])} | {_pct(stats['precision'])} | "
            f"{_pct(stats['recall'])} | {_pct(stats['f1'])} | "
            f"{_pct(stats['complete_rate'])} | {_pct(stats['usable_rate'])} | "
            f"{_num(stats['mean_grade'])} | {_num(stats['avg_llm_calls'])} | "
            f"{_num(stats['avg_extra_llm_calls'])} | "
            f"{_num(stats['avg_total_tokens'], 0)} | "
            f"{_num(stats['avg_extra_tokens'], 0)} | "
            f"{_num(stats['avg_wall_ms'], 0)} ms |"
        )

    lines += [
        "",
        "## 表 E3-2b 触发来源与操纵检查",
        "",
        "| 条件 | 触发题数（gap/chain） | gap 二轮子题 | chain 二轮子题 | 二轮子题中有 LLM usage | 规划产出的待定依赖题 | 被规则忽略的依赖题 | 规划为单跳标准模式 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition in CONDITION_ORDER:
        if condition not in summary:
            continue
        stats = summary[condition]
        pools = stats["trigger_pool_task_counts"]
        scheduled = stats["round_two_scheduled_by_pool"]
        lines.append(
            f"| {condition} | {pools.get('gap', 0)}/{pools.get('chain', 0)} | "
            f"{scheduled.get('gap', 0)} | {scheduled.get('chain', 0)} | "
            f"{stats['round_two_with_usage_total']} | "
            f"{stats['pending_dependencies_detected']} | "
            f"{stats['ignored_dependencies_detected']} | "
            f"{stats['single_hop_standard_paths']} |"
        )

    lines += [
        "",
        "## 表 E3-3 答案质量分档",
        "",
        "> 4~1 为四档实质质量；0 是拒答/空答/系统错误的特殊状态，单列以便审计。",
        "",
        "| 条件 | 4 完全正确 | 3 基本正确 | 2 部分正确 | 1 错误 | 0 拒答/空/异常 | 误差 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition in CONDITION_ORDER:
        if condition not in summary:
            continue
        stats = summary[condition]
        counts = stats["grade_counts"]
        lines.append(
            f"| {condition} | {counts['4']} | {counts['3']} | {counts['2']} | "
            f"{counts['1']} | {counts['0']} | {stats['errors']} |"
        )

    lines += [
        "",
        "## 表 E3-4 分类型触发与答案质量",
        "",
        "| 类型 | 条件 | n | 实际触发 | TP/FN/FP/TN | 完全正确 | 可用(≥3) | 平均分 |",
        "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: |",
    ]
    for kind in ("chain", "single_hop"):
        for condition in CONDITION_ORDER:
            if condition not in summary:
                continue
            block = summary[condition]["by_type"].get(kind)
            if not block:
                continue
            counts = block["grade_counts"]
            lines.append(
                f"| {kind} | {condition} | {block['n']} | {block['triggered']} | "
                f"{block['confusion'].get('TP', 0)}/{block['confusion'].get('FN', 0)}/"
                f"{block['confusion'].get('FP', 0)}/{block['confusion'].get('TN', 0)} | "
                f"{counts['4']} | {counts['4'] + counts['3']} | "
                f"{_num(block['mean_grade'])} |"
            )

    if comparison:
        lines += [
            "",
            "## 表 E3-5 配对统计（After − Before）",
            "",
            "| 指标 | Before | After | 仅 Before | 仅 After | 差值/效应 | McNemar p | bootstrap 95% CI |",
            "| --- | ---: | ---: | ---: | ---: | --- | ---: | --- |",
        ]
        for label, key in (
            ("完全正确（4 分）", "complete_correct"),
            ("可用（≥3 分）", "usable"),
            ("触发决策正确", "trigger_correct"),
        ):
            stat = comparison[key]
            lines.append(
                f"| {label} | {_pct(stat['before_rate'])} | "
                f"{_pct(stat['after_rate'])} | {stat['before_only']} | "
                f"{stat['after_only']} | {stat['delta_pp']:+.2f} pp | "
                f"{stat['p_value']:.6f} | — |"
            )
        lines.append(
            f"| 答案平均分差值 | — | — | — | — | "
            f"{comparison['score_delta_after_minus_before']:+.4f} | — | "
            f"[{comparison['score_delta_ci_low']:+.4f}, "
            f"{comparison['score_delta_ci_high']:+.4f}] |"
        )
        lines.append(
            f"| 平均 token 差值 | — | — | — | — | "
            f"{comparison['token_delta_after_minus_before']:+.1f} | — | "
            f"[{comparison['token_delta_ci_low']:+.1f}, "
            f"{comparison['token_delta_ci_high']:+.1f}] |"
        )

    by_key = {
        (row["condition"], row["question_id"]): row
        for row in records
    }
    ids = [
        row["question_id"]
        for row in records
        if row["condition"] == anchor_condition
    ]
    lines += [
        "",
        "## 表 E3-6 逐题对照",
        "",
        "| 题号 | 类型 | 金标准 | Before 触发/档位 | After 触发/档位 | Before 二轮 | After 二轮 |",
        "| --- | --- | --- | --- | --- | ---: | ---: |",
    ]
    for question_id in ids:
        before = by_key.get(("Before", question_id))
        after = by_key.get(("After", question_id))
        anchor = before or after
        gold = "是" if anchor["needs_round2_gold"] else "否"
        before_text = (
            f"{'是' if before['triggered_round2'] else '否'}/{before['grade']}"
            if before
            else "—"
        )
        after_text = (
            f"{'是' if after['triggered_round2'] else '否'}/{after['grade']}"
            if after
            else "—"
        )
        lines.append(
            f"| {question_id} | {anchor['type']} | {gold} | {before_text} | "
            f"{after_text} | {before['round_two_sub_questions'] if before else '—'} | "
            f"{after['round_two_sub_questions'] if after else '—'} |"
        )

    problem_rows = []
    for row in records:
        trigger_wrong = bool(row["triggered_round2"]) != bool(row["needs_round2_gold"])
        if trigger_wrong or int(row["grade"]) <= 2 or row.get("error"):
            problem_rows.append(row)
    problem_rows.sort(
        key=lambda row: (
            not (int(row["grade"]) <= 2 or bool(row.get("error"))),
            int(row["grade"]),
            not (row["confusion_cell"] in ("FN", "FP")),
            row["condition"],
            row["question_id"],
        )
    )
    lines += [
        "",
        "## 错误与边界案例",
        "",
        f"触发错误或答案档位≤2（含异常）的记录共 {len(problem_rows)} 条；"
        "下表最多展示 20 条，完整答案、调用与 trace 均保存在 `results.jsonl`。",
        "",
        "| 条件 | 题号 | 类型 | 金标→系统 | 档位 | 说明 | 答案摘录 |",
        "| --- | --- | --- | --- | ---: | --- | --- |",
    ]
    for row in problem_rows[:20]:
        lines.append(
            f"| {row['condition']} | {row['question_id']} | {row['type']} | "
            f"{'需二轮' if row['needs_round2_gold'] else '不需'}→"
            f"{'触发' if row['triggered_round2'] else '未触发'} | "
            f"{row['grade']} | {row.get('grade_reason') or row.get('error') or ''} | "
            f"{_answer_preview(row.get('answer', ''))} |"
        )

    lines += ["", "## 关键发现（按本次冻结结果生成）", ""]
    for condition in CONDITION_ORDER:
        if condition not in summary:
            continue
        stats = summary[condition]
        fn_rows = [
            row
            for row in records
            if row["condition"] == condition
            and row["confusion_cell"] == "FN"
        ]
        fn_correct = sum(int(row["grade"]) == 4 for row in fn_rows)
        pools = stats["trigger_pool_task_counts"]
        lines.append(
            f"- {condition}：漏触发率 {_pct(stats['miss_rate'])}、过度触发率 "
            f"{_pct(stats['over_trigger_rate'])}、F1 {_pct(stats['f1'])}；"
            f"触发 {pools.get('gap', 0) + pools.get('chain', 0)} 题，其中 gap 池 "
            f"{pools.get('gap', 0)} 题、chain 池 {pools.get('chain', 0)} 题。"
        )
        if fn_rows:
            lines.append(
                f"  - {condition} 的 {len(fn_rows)} 条标签漏触发中，{fn_correct} 条最终答案"
                "仍为 4 分；因此 `needs_round2=true` 的未触发不能直接等同于答错。"
            )
    chain_hits = sum(
        stats["trigger_pool_task_counts"].get("chain", 0)
        for stats in summary.values()
    )
    pending_detected = sum(
        stats["pending_dependencies_detected"] for stats in summary.values()
    )
    if chain_hits == 0 and pending_detected == 0:
        lines.append(
            "- 操纵检查：两条件均未检测到规划器产出的 `depends_on`，chain 池命中为 0；"
            "本次所有第二轮都由 coverage 缺口触发。故 Before/After 的观测差异不能归因于"
            "显式依赖或链式池，二者在本数据上实际都走了 coverage→gap 路径。"
        )
    if comparison:
        complete = comparison["complete_correct"]
        lines.append(
            f"- 配对答案：完全正确率 {complete['before_rate']:.2%}→"
            f"{complete['after_rate']:.2%}（{complete['delta_pp']:+.2f} pp，"
            f"McNemar p={complete['p_value']:.6f}）；平均分变化 "
            f"{comparison['score_delta_after_minus_before']:+.4f}，bootstrap 95% CI "
            f"[{comparison['score_delta_ci_low']:+.4f}, "
            f"{comparison['score_delta_ci_high']:+.4f}]。"
        )
        lines.append(
            f"- 成本：After 平均多 {comparison['token_delta_after_minus_before']:+.1f} "
            f"tokens（95% CI [{comparison['token_delta_ci_low']:+.1f}, "
            f"{comparison['token_delta_ci_high']:+.1f}]）；"
            "该开销包含两条件独立规划/coverage 波动，不只是链式池成本。"
        )

    lines += [
        "",
        "## 口径、风险与解释边界",
        "",
        "- `coverage` 是子答案 LLM 自报标签；本实验没有人工逐子问题标注，"
        "因此不计算所谓“裁决器误判率”，也不把它称为客观 coverage 准确率。",
        "- 漏触发率、过度触发率、Precision/Recall/F1 均以冻结的 `needs_round2` 为金标准；"
        "24 条链式题并不是都必然存在实体依赖，规划器可能把它们拆成第一轮并行子问题。"
        "这是被测系统的真实行为，不修改规划提示词去迎合标签。",
        "- 答案档位先按公开规则自动初判，再由助手逐题复核；单复核者且无人工双标，"
        "未报告标注者间一致性。`judgments.json` 保留自动档、最终档与理由。",
        "- 样本仅 34 题，分类型后 cell 更小；McNemar 与 bootstrap 只描述本次冻结测试的"
        "配对不确定性，不据此声称总体显著或跨语料泛化。",
        "- 同一查询/配置的检索结果跨条件复用，首次命中仍来自真实 Embedding/Reranker；"
        "LLM 调用均为真实请求。缓存用于控制配额与检索波动，不改变 orchestrator 决策逻辑。",
        "",
        "## 原始产物",
        "",
        f"- 逐题结果：`{output_path}`",
        "- 判分复核：`docs/experiments/e3/judgments.json`",
        "- 元数据：`docs/experiments/e3/metadata.json`",
    ]
    return "\n".join(lines) + "\n"


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _select_rows(rows: list[dict], args) -> list[dict]:
    selected = list(rows)
    if args.ids:
        wanted = {
            value.strip() for value in args.ids.split(",") if value.strip()
        }
        selected = [row for row in selected if row["id"] in wanted]
    if args.limit is not None:
        selected = selected[: args.limit]
    return selected


def _validate_dataset(rows: list[dict], manifest_sha: str) -> None:
    if manifest_sha != "dd760c03ec63aef7682c8c2bd3319f99eeb2bd3c6e3006f7581374addc7491d0":
        raise RuntimeError("manifest_clean.json 与交接冻结版本不一致")
    if len(rows) != 34:
        raise RuntimeError(f"E3 冻结视图应为 34 条，实际 {len(rows)}")
    counts = Counter(row.get("type") for row in rows)
    if counts != {"chain": 24, "single_hop": 10}:
        raise RuntimeError(f"E3 类型分布异常：{dict(counts)}")
    if any(
        bool(row.get("needs_round2")) != bool(row.get("e3_label"))
        for row in rows
    ):
        raise RuntimeError("E3 needs_round2 与 e3_label 不一致")


def main() -> None:
    parser = argparse.ArgumentParser(description="E3 第二轮触发 Before/After 实验")
    parser.add_argument("--dataset", default=DATASET_PATH)
    parser.add_argument("--out-dir", default=OUT_DIR)
    parser.add_argument("--conditions", default="Before,After")
    parser.add_argument("--limit", type=int, default=None, help="仅用于小流量冒烟")
    parser.add_argument("--ids", default=None, help="逗号分隔的题号，仅用于冒烟")
    parser.add_argument("--pace-seconds", type=float, default=0.8)
    parser.add_argument("--max-retries", type=int, default=6)
    parser.add_argument("--retry-backoff-seconds", type=float, default=10.0)
    parser.add_argument("--question-retries", type=int, default=2)
    parser.add_argument("--retry-delay-seconds", type=float, default=15.0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--reuse-results",
        action="store_true",
        help="不调用 API；复用 out-dir/results.jsonl 并按 judgments.json 重新汇总",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"
    judgments_path = out_dir / "judgments.json"
    review_overrides_path = out_dir / "manual_review.json"
    metadata_path = out_dir / "metadata.json"
    report_path = out_dir / "report.md"

    dataset_sha = file_sha256(args.dataset)
    manifest_sha = file_sha256(MANIFEST_PATH)
    all_rows = load_json(args.dataset)
    if args.dataset == DATASET_PATH:
        _validate_dataset(all_rows, manifest_sha)
    selected_rows = _select_rows(all_rows, args)
    requested_conditions = [
        value.strip()
        for value in args.conditions.split(",")
        if value.strip()
    ]
    unknown = [value for value in requested_conditions if value not in CONDITIONS]
    if unknown:
        raise ValueError(f"未知条件：{unknown}")

    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e3.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    args.run_command = command

    if args.reuse_results:
        if not results_path.exists():
            raise FileNotFoundError(results_path)
        records = load_jsonl(results_path)
        records = apply_judgments(
            records, judgments_path, review_overrides_path
        )
        write_jsonl(results_path, records)
        write_judgments(records, judgments_path)
        existing_metadata = load_json(metadata_path) if metadata_path.exists() else {}
        metadata = _base_metadata(
            records,
            args,
            existing_metadata.get("retrieval_cache") or {},
        )
        for key in (
            "generated_at",
            "code_commit",
            "model_provider",
            "retrieval_cache",
            "run_command",
        ):
            if key in existing_metadata:
                metadata[key] = existing_metadata[key]
        metadata["analysis_generated_at"] = datetime.now().astimezone().isoformat()
        metadata["grading_review"] = {
            "reviewed": sum(bool(row.get("reviewed")) for row in records),
            "total": len(records),
            "status": (
                "all_reviewed"
                if records and all(row.get("reviewed") for row in records)
                else "partially_reviewed"
            ),
        }
        _write_json(metadata_path, metadata)
        report = build_e3_report(
            records,
            metadata,
            output_path=results_path.as_posix(),
            command=metadata.get("run_command") or command,
        )
        report_path.write_text(report, encoding="utf-8")
        print(
            json.dumps(
                {
                    "rows": len(records),
                    "summary": summarize_e3(records),
                    "report": report_path.as_posix(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
        return

    provider = llm.get_active_provider()
    if not provider.configured or not provider.agent_capable:
        raise RuntimeError("当前模型未配置或不是 agent_capable，不能运行 E3")

    existing: list[dict] = []
    if results_path.exists():
        if not args.resume:
            raise FileExistsError(
                f"{results_path} 已存在；续跑请加 --resume，重新分析请加 --reuse-results"
            )
        existing = load_jsonl(results_path)
        commits = {row.get("code_commit") for row in existing}
        if commits and commits != {existing[0].get("code_commit")}:
            raise RuntimeError("已有结果混有多个 code_commit，拒绝续跑")
    metadata = _base_metadata(
        existing or selected_rows,
        args,
        {},
    )
    if existing and any(row.get("code_commit") != metadata["code_commit"] for row in existing):
        raise RuntimeError("已有结果的 code_commit 与当前代码不一致，拒绝续跑")

    prior_metadata = load_json(metadata_path) if args.resume and metadata_path.exists() else {}
    if prior_metadata:
        for key in ("generated_at", "code_commit", "model_provider", "retrieval_cache"):
            if key in prior_metadata:
                metadata[key] = prior_metadata[key]

    previous_temperature = Config.LLM_TEMPERATURE
    Config.LLM_TEMPERATURE = EXPERIMENT_TEMPERATURE
    done_keys = {
        (row["condition"], row["question_id"]) for row in existing
    }
    all_records = list(existing)
    handle = results_path.open("a", encoding="utf-8")
    try:
        with RetrievalController(
            pace_seconds=args.pace_seconds,
            max_retries=args.max_retries,
            retry_backoff_seconds=args.retry_backoff_seconds,
        ) as retrieval:
            for index, item in enumerate(selected_rows, start=1):
                order = (
                    ("Before", "After")
                    if index % 2
                    else ("After", "Before")
                )
                order = tuple(name for name in order if name in requested_conditions)
                for condition in order:
                    key = (condition, item["id"])
                    if key in done_keys:
                        continue
                    record = run_question(
                        item,
                        condition,
                        metadata=metadata,
                        retrieval=retrieval,
                        question_retries=max(0, args.question_retries),
                        retry_delay_seconds=max(0.0, args.retry_delay_seconds),
                    )
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                    handle.flush()
                    done_keys.add(key)
                    all_records.append(record)
                    decision = record["trigger_decision"]
                    print(
                        f"[E3] {index}/{len(selected_rows)} {item['id']} "
                        f"{condition}: trigger={'Y' if record['triggered_round2'] else 'N'} "
                        f"cell={record['confusion_cell']} grade={record['grade']} "
                        f"rounds={record['rounds']} calls={record['llm_calls']} "
                        f"tokens={(record['usage'] or {}).get('total_tokens', 0)} "
                        f"ms={record['timings']['wall_ms']:.0f} "
                        f"pools={','.join(decision.get('matched_pools') or []) or '-'} "
                        f"error={record.get('error') or '-'}",
                        flush=True,
                    )
            retrieval_stats = retrieval.stats()
    finally:
        handle.close()
        Config.LLM_TEMPERATURE = previous_temperature

    # 按冻结题库与条件顺序重排，确保续跑后的文件稳定、可 diff。
    order_index = {row["id"]: index for index, row in enumerate(all_rows)}
    condition_index = {name: index for index, name in enumerate(CONDITION_ORDER)}
    all_records.sort(
        key=lambda row: (
            order_index.get(row["question_id"], 10**9),
            condition_index.get(row["condition"], 10**9),
        )
    )
    all_records = apply_judgments(
        all_records, judgments_path, review_overrides_path
    )
    write_jsonl(results_path, all_records)
    judgments = write_judgments(all_records, judgments_path)
    metadata = _base_metadata(all_records, args, retrieval_stats)
    if prior_metadata.get("generated_at"):
        metadata["generated_at"] = prior_metadata["generated_at"]
    if prior_metadata.get("model_provider"):
        metadata["model_provider"] = prior_metadata["model_provider"]
    metadata["grading_review"] = {
        "reviewed": sum(bool(item.get("reviewed")) for item in judgments["items"]),
        "total": len(judgments["items"]),
        "status": judgments["review_status"],
    }
    _write_json(metadata_path, metadata)
    report = build_e3_report(
        all_records,
        metadata,
        output_path=results_path.as_posix(),
        command=metadata.get("run_command") or command,
    )
    report_path.write_text(report, encoding="utf-8")
    print(
        json.dumps(
            {
                "rows": len(all_records),
                "errors": metadata["run"]["errors"],
                "retrieval": retrieval_stats,
                "summary": summarize_e3(all_records),
                "report": report_path.as_posix(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
if __name__ == "__main__":
    main()
