"""combined-e2 E2 runner（一次重复的配对准确率；不覆盖旧 E2）。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
DATA_ROOT = (BACKEND_DIR / "data/combined-e2-v1").resolve()
DATASET = PROJECT_ROOT / "docs/experiments/combined-e2-v1/questions_e2.json"
OUT_DIR = PROJECT_ROOT / "docs/experiments/combined-e2-v1/e2"
os.environ["DATABASE_URL"] = str(DATA_ROOT / "app.db")
os.environ["CHROMA_PERSIST_DIR"] = str(DATA_ROOT / "chroma")
os.environ["JWT_SECRET_KEY"] = "combined-e2-only-not-production"
sys.path.insert(0, str(BACKEND_DIR))

import orchestrator  # noqa: E402
import rag  # noqa: E402
from experiments.run_e2 import grade_answer  # noqa: E402


def payload(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            return {"token": raw}
    return {}


def ask(condition: str, question: str):
    started = time.perf_counter()
    trace = {}
    if condition == "standard":
        result = rag.answer_question(question, history=None, user_role="admin", stream=False)
        return result.get("answer") or "", trace, (time.perf_counter() - started) * 1000
    parts = []
    events = orchestrator.run_enhanced(question, "admin", None, trace)
    for raw in events:
        item = payload(raw)
        if "token" in item:
            parts.append(str(item.get("token") or ""))
    return "".join(parts), trace, (time.perf_counter() - started) * 1000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--condition", choices=("standard", "enhanced"), required=True)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    items = json.loads(DATASET.read_text(encoding="utf-8"))
    chunk = items[args.start : args.start + args.limit] if args.limit else items[args.start :]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{args.condition}-{args.start:03d}.jsonl"
    with out.open("w", encoding="utf-8") as fh:
        for item in chunk:
            answer, trace, elapsed = ask(args.condition, item["question"])
            level, reason = grade_answer(answer, item)
            record = {
                "id": item["id"], "source": item.get("source"), "type": item.get("type"),
                "condition": args.condition, "level": level, "reason": reason,
                "elapsed_ms": round(elapsed, 1), "answer": answer,
                "fallback": trace.get("fallback"), "single_hop": trace.get("single_hop"),
                "trigger": trace.get("trigger_decision"),
            }
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()
            print(f"[{args.condition}] {item['id']} level={level} {reason} {round(elapsed)}ms", flush=True)
    print(f"WROTE {out}", flush=True)


if __name__ == "__main__":
    main()
