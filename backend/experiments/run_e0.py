"""E0：复现官方基线，并用统一 harness 生成纯向量基线。"""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from experiments.report import build_e0_report, write_report
from experiments.runner import (
    collect_metadata,
    legacy_summary,
    load_json,
    load_jsonl,
    run_condition,
    write_jsonl,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="E0 基线复现")
    parser.add_argument("--golden", default="docs/golden_set.json")
    parser.add_argument(
        "--legacy-results",
        default="docs/experiments/e0/legacy_eval_results.jsonl",
        help="现有 backend/eval.py --out 生成的逐题结果",
    )
    parser.add_argument("--out-dir", default="docs/experiments/e0")
    parser.add_argument("--rerank", choices=("on", "off"), default="on")
    parser.add_argument("--limit", type=int, default=None, help="仅运行前 N 题（冒烟）")
    args = parser.parse_args()

    legacy_path = Path(args.legacy_results)
    if not legacy_path.exists():
        parser.error(
            f"缺少官方逐题结果 {legacy_path}；请先运行 "
            "backend/eval.py --retrieval-mode hybrid --rerank on --out <path>"
        )
    legacy_records = load_jsonl(legacy_path)
    golden = load_json(args.golden)
    if args.limit:
        golden = golden[: args.limit]
        legacy_records = legacy_records[: args.limit]

    metadata = collect_metadata()
    rerank = args.rerank == "on"
    all_records: list[dict] = []
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"

    for condition in ("hybrid", "vector"):
        records = run_condition(
            golden,
            experiment="E0",
            condition=condition,
            rerank=rerank,
            metadata=metadata,
        )
        all_records.extend(records)
        write_jsonl(results_path, all_records)

    legacy = legacy_summary(legacy_records)
    legacy["records"] = legacy_records
    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e0.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    report = build_e0_report(
        all_records,
        metadata,
        legacy=legacy,
        golden_path=args.golden,
        output_path=results_path.as_posix(),
        command=command,
    )
    report_path = out_dir / "report.md"
    write_report(report_path, report)
    print(f"E0 完成：{results_path}；{report_path}", flush=True)


if __name__ == "__main__":
    main()
