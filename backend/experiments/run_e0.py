"""E0（qa_v2.1-clean）：复现官方 Gold Chunk 基线并生成纯向量基线。"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from experiments.report import build_clean_e0_report, write_report
from experiments.runner import (
    collect_metadata,
    legacy_summary,
    load_json,
    load_jsonl,
    run_condition,
    stratified_limit,
    write_jsonl,
)

DEFAULT_DATASET = "docs/experiments/datasets/qa_v2_clean_e1.json"
DEFAULT_OUT_DIR = "docs/experiments/e0"
REPORT_FILENAME = "实验报告.md"


def main() -> None:
    parser = argparse.ArgumentParser(description="E0 clean test 基线复现")
    parser.add_argument("--golden", default=DEFAULT_DATASET)
    parser.add_argument(
        "--legacy-results",
        default=f"{DEFAULT_OUT_DIR}/legacy_eval_results.jsonl",
        help="backend/eval.py --scoring gold_chunk --out 生成的逐题结果",
    )
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--limit", type=int, default=None, help="按领域分层冒烟抽样")
    args = parser.parse_args()

    legacy_path = Path(args.legacy_results)
    if not legacy_path.exists():
        parser.error(
            f"缺少官方逐题结果 {legacy_path}；请先用 "
            "backend/eval.py --scoring gold_chunk --out <path> 生成"
        )
    legacy_records = load_jsonl(legacy_path)
    if not legacy_records or any(
        row.get("scoring") != "gold_chunk" for row in legacy_records
    ):
        parser.error("官方逐题结果不是 gold_chunk 判分，请重新运行 eval.py")

    golden_all = load_json(args.golden)
    golden = stratified_limit(golden_all, args.limit)
    wanted_ids = {item["_experiment_id"] for item in golden}
    legacy_records = [
        row for row in legacy_records if row["question_id"] in wanted_ids
    ]
    if len(legacy_records) != len(golden):
        parser.error(
            f"官方结果题数 {len(legacy_records)} 与 harness 抽样题数 {len(golden)} 不一致"
        )

    metadata = collect_metadata()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"
    all_records: list[dict] = []

    for condition in ("hybrid", "vector"):
        records = run_condition(
            golden,
            experiment="E0",
            condition=condition,
            rerank=True,
            keyword_seat=False,
            seat_strategy="off",
            metadata=metadata,
        )
        all_records.extend(records)
        write_jsonl(results_path, all_records)

    (out_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    legacy = legacy_summary(legacy_records)
    legacy["records"] = legacy_records
    legacy["path"] = legacy_path.as_posix()
    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e0.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    report = build_clean_e0_report(
        all_records,
        metadata,
        legacy=legacy,
        golden_path=args.golden,
        output_path=results_path.as_posix(),
        command=command,
    )
    report_path = out_dir / REPORT_FILENAME
    write_report(report_path, report)
    print(f"E0 clean 完成：{results_path}；{report_path}", flush=True)


if __name__ == "__main__":
    main()
