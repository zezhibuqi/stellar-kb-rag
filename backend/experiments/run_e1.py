"""E1（qa_v2.1-clean）：四通道 + seat/rerank 受控矩阵，Gold Chunk 主判据。"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from experiments.report import build_clean_e1_report, write_report
from experiments.runner import (
    collect_metadata,
    load_json,
    run_condition,
    write_jsonl,
)

DEFAULT_DATASET = "docs/experiments/datasets/qa_v2_clean_e1.json"
DEFAULT_OUT_DIR = "docs/experiments/e1"
REPORT_FILENAME = "实验报告.md"
CONDITIONS = ("vector", "bm25", "keyword", "hybrid")
MATRIX = (
    ("seat_on_rerank_on", True, True),
    ("seat_off_rerank_on", False, True),
    ("seat_off_rerank_off", False, False),
)


def main() -> None:
    parser = argparse.ArgumentParser(description="E1 clean test 检索通道对比")
    parser.add_argument("--golden", default=DEFAULT_DATASET)
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--limit", type=int, default=None, help="按领域分层冒烟抽样")
    args = parser.parse_args()

    golden = load_json(args.golden)
    metadata = collect_metadata()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"
    all_records: list[dict] = []

    for setting, keyword_seat, rerank in MATRIX:
        for condition in CONDITIONS:
            print(f"[E1] start {setting}/{condition}", flush=True)
            records = run_condition(
                golden,
                experiment="E1",
                condition=condition,
                rerank=rerank,
                keyword_seat=keyword_seat,
                limit=args.limit,
                metadata=metadata,
            )
            for record in records:
                record["matrix_setting"] = setting
                record["group_key"] = f"{setting}::{condition}"
            all_records.extend(records)
            write_jsonl(results_path, all_records)
            errors = sum(1 for record in records if record.get("error"))
            if errors:
                print(
                    f"[E1] {setting}/{condition} stopped with {errors} error(s); "
                    "partial records persisted",
                    flush=True,
                )

    (out_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    command = (
        f"{Path(sys.executable).name} backend/experiments/run_e1.py "
        + " ".join(shlex.quote(arg) for arg in sys.argv[1:])
    )
    report = build_clean_e1_report(
        all_records,
        metadata,
        golden_path=args.golden,
        output_path=results_path.as_posix(),
        command=command,
    )
    report_path = out_dir / REPORT_FILENAME
    write_report(report_path, report)
    print(f"E1 clean 完成：{results_path}；{report_path}", flush=True)


if __name__ == "__main__":
    main()
