"""E1：在同一索引与重排器下比较四种检索通道。"""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from experiments.report import build_e1_report, write_report
from experiments.runner import (
    collect_metadata,
    load_json,
    run_condition,
    write_jsonl,
)

ALLOWED_CONDITIONS = ("vector", "bm25", "keyword", "hybrid")


def main() -> None:
    parser = argparse.ArgumentParser(description="E1 检索通道对比")
    parser.add_argument("--golden", default="docs/golden_set.json")
    parser.add_argument("--out-dir", default="docs/experiments/e1")
    parser.add_argument(
        "--conditions",
        default="vector,bm25,keyword,hybrid",
        help="逗号分隔的检索条件",
    )
    parser.add_argument("--rerank", choices=("on", "off"), default="on")
    parser.add_argument("--keyword-seat", choices=("on", "off"), default="on")
    parser.add_argument("--limit", type=int, default=None, help="仅运行前 N 题（冒烟）")
    args = parser.parse_args()

    conditions = [value.strip() for value in args.conditions.split(",") if value.strip()]
    invalid = [value for value in conditions if value not in ALLOWED_CONDITIONS]
    if invalid:
        parser.error(f"未知检索条件：{', '.join(invalid)}")
    if "hybrid" not in conditions:
        parser.error("E1 报告需要 hybrid 条件作为主对照")

    golden = load_json(args.golden)
    metadata = collect_metadata()
    rerank = args.rerank == "on"
    keyword_seat = args.keyword_seat == "on"
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"

    all_records: list[dict] = []
    for condition in conditions:
        records = run_condition(
            golden,
            experiment="E1",
            condition=condition,
            rerank=rerank,
            keyword_seat=keyword_seat,
            limit=args.limit,
            metadata=metadata,
        )
        all_records.extend(records)
        write_jsonl(results_path, all_records)

    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e1.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    report = build_e1_report(
        all_records,
        metadata,
        golden_path=args.golden,
        output_path=results_path.as_posix(),
        command=command,
    )
    report_path = out_dir / "report.md"
    write_report(report_path, report)
    print(f"E1 完成：{results_path}；{report_path}", flush=True)


if __name__ == "__main__":
    main()
