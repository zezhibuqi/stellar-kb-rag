"""E3 受控回放：对完全相同的 LLM 请求复用第一次真实输出与 usage。

它只用于实验进程，不改变生产 ``llm`` 模块。规划、coverage、合成等提示词只要
逐字相同，就回放同一个模型结果，避免 Before/After 的随机波动混入规则效应；
任何不同提示词仍会发起真实请求。
"""

from __future__ import annotations

import copy
import inspect
import threading
import time

import llm
from config import Config
from experiments.run_e3 import _safe_error, _usage_copy


class LLMResponseCache:
    """按请求类型、提示词、温度与 max_tokens 缓存成功响应。"""

    def __init__(self):
        self._entries: dict[tuple, dict] = {}
        self._lock = threading.RLock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(kind: str, prompt: str, temperature, max_tokens) -> tuple:
        return (kind, prompt, temperature, max_tokens)

    def get(self, key: tuple) -> dict | None:
        with self._lock:
            value = self._entries.get(key)
            if value is None:
                self.misses += 1
                return None
            self.hits += 1
            return copy.deepcopy(value)

    def put(self, key: tuple, value: dict) -> None:
        with self._lock:
            self._entries[key] = copy.deepcopy(value)

    def stats(self) -> dict:
        with self._lock:
            return {
                "entries": len(self._entries),
                "hits": self.hits,
                "misses": self.misses,
            }


class ReplayInstrumentation:
    """记录逻辑调用与真实网络调用；重复请求回放首次结果。"""

    def __init__(self, cache: LLMResponseCache, *, cache_stream: bool = True):
        self.cache = cache
        self.cache_stream = cache_stream
        self.calls: list[dict] = []
        self._lock = threading.Lock()
        self._originals: dict[str, object] = {}

    def __enter__(self):
        for name in ("invoke", "invoke_json", "stream"):
            original = getattr(llm, name)
            self._originals[name] = original
        llm.invoke = self._wrap_sync(
            "invoke", self._originals["invoke"]
        )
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
            record = {
                "kind": name,
                "status": "ok",
                "usage": {},
                "cache_hit": False,
                "synthetic": False,
            }
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                temperature = bound.arguments.get("temperature")
                if temperature is None:
                    temperature = Config.LLM_TEMPERATURE
                max_tokens = bound.arguments.get("max_tokens")
                record["temperature"] = temperature
                record["max_tokens"] = max_tokens
                cache_key = self.cache.key(
                    name,
                    bound.arguments["prompt"],
                    temperature,
                    max_tokens,
                )
                cached = self.cache.get(cache_key)
                if cached is not None:
                    record["cache_hit"] = True
                    record["synthetic"] = True
                    return copy.deepcopy(cached["value"])
                value = original(*bound.args, **bound.kwargs)
                self.cache.put(cache_key, {"value": value})
                return value
            except Exception as exc:  # noqa: BLE001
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
            record = {
                "kind": "invoke_json",
                "status": "ok",
                "usage": {},
                "cache_hit": False,
                "synthetic": False,
            }
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                caller_usage = bound.arguments.get("usage")
                bound.arguments["usage"] = local_usage
                record["temperature"] = bound.arguments.get("temperature")
                record["max_tokens"] = bound.arguments.get("max_tokens")
                cache_key = self.cache.key(
                    "invoke_json",
                    bound.arguments["prompt"],
                    bound.arguments.get("temperature"),
                    bound.arguments.get("max_tokens"),
                )
                cached = self.cache.get(cache_key)
                if cached is not None:
                    record["cache_hit"] = True
                    record["synthetic"] = True
                    local_usage.update(cached.get("usage") or {})
                    return copy.deepcopy(cached["value"])
                value = original(*bound.args, **bound.kwargs)
                self.cache.put(
                    cache_key,
                    {"value": value, "usage": _usage_copy(local_usage)},
                )
                return value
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
            record = {
                "kind": "stream",
                "status": "ok",
                "usage": {},
                "cache_hit": False,
                "synthetic": False,
            }
            if not self.cache_stream:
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
                return
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                caller_usage = bound.arguments.get("usage")
                bound.arguments["usage"] = local_usage
                temperature = bound.arguments.get("temperature")
                if temperature is None:
                    temperature = Config.LLM_TEMPERATURE
                max_tokens = bound.arguments.get("max_tokens")
                record["temperature"] = temperature
                record["max_tokens"] = max_tokens
                cache_key = self.cache.key(
                    "stream",
                    bound.arguments["prompt"],
                    temperature,
                    max_tokens,
                )
                cached = self.cache.get(cache_key)
                if cached is not None:
                    record["cache_hit"] = True
                    record["synthetic"] = True
                    local_usage.update(cached.get("usage") or {})
                    for token in cached["tokens"]:
                        yield token
                    return
                tokens: list[str] = []
                for token in original(*bound.args, **bound.kwargs):
                    tokens.append(token)
                    yield token
                self.cache.put(
                    cache_key,
                    {"tokens": tokens, "usage": _usage_copy(local_usage)},
                )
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
