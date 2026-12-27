"""生成 hard-multihop-v1 的 E3/E2 视图与 manifest。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT = PROJECT_ROOT / "docs/experiments/hard-multihop-v1"
ENRICHED = ROOT / "questions_enriched.json"
E3_OUT = ROOT / "questions_e3.json"
E2_OUT = ROOT / "questions_e2.json"
MANIFEST = ROOT / "manifest.json"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    payload = json.loads(ENRICHED.read_text(encoding="utf-8"))
    questions = payload["questions"]
    e3 = []
    e2 = []
    for q in questions:
        e3.append(
            {
                "id": q["id"],
                "type": q["type"],
                "domain": q["domain"],
                "difficulty": q["difficulty"],
                "question": q["question"],
                "requires_sequential_dependency": q["type"] == "sequential_dependency",
                "expected_intermediate": q.get("expected_intermediate"),
                "first_hop_query": q.get("first_hop_query"),
                "target_document": q.get("target_document"),
                "reference_answer": q["reference_answer"],
                "required_all": q["required_all"],
                "gold_chunks": q["gold_chunks"],
                "notes": q.get("notes"),
            }
        )
        e2.append(
            {
                "id": q["id"],
                "type": q["type"],
                "domain": q["domain"],
                "difficulty": q["difficulty"],
                "question": q["question"],
                "reference_answer": q["reference_answer"],
                "required_all": q["required_all"],
                "answer_must_contain": q["answer_must_contain"],
                "gold_chunks": q["gold_chunks"],
                "expected_behavior": "answer",
                "e2_eligible": True,
                "notes": q.get("notes"),
            }
        )
    E3_OUT.write_text(
        json.dumps({"version": "hard-multihop-v1-e3", "questions": e3}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    E2_OUT.write_text(
        json.dumps({"version": "hard-multihop-v1-e2", "questions": e2}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    dev_summary = json.loads((ROOT / "dev/summary.json").read_text(encoding="utf-8"))
    manifest = {
        "version": "hard-multihop-v1",
        "status": "frozen_for_second_e3_e2",
        "diagnostic_only": True,
        "frozen_at": datetime.now().astimezone().isoformat(),
        "corpus": {
            "source": "pilot1 + pilot2 merged",
            "collection": "hard_multihop_v1",
            "root": "backend/data/hard-multihop-v1",
            "documents": 14,
            "chunks": 110,
            "keyword_rows": 110,
            "changes": [
                "供应商目录与供应商证书清单拆分",
                "当前制度与旧版制度归档拆分",
            ],
        },
        "questions": {
            "total": len(questions),
            "sequential_dependency": sum(q["type"] == "sequential_dependency" for q in questions),
            "multi_fact_parallel": sum(q["type"] == "multi_fact_parallel" for q in questions),
            "single_hop": sum(q["type"] == "single_hop" for q in questions),
            "e3_view": "questions_e3.json",
            "e2_view": "questions_e2.json",
        },
        "dev_gate": dev_summary,
        "hashes": {
            "questions_json": sha(ROOT / "questions.json"),
            "questions_enriched_json": sha(ENRICHED),
            "questions_e3_json": sha(E3_OUT),
            "questions_e2_json": sha(E2_OUT),
        },
        "usage": {
            "E3": "8 sequential_dependency + 7 multi_fact_parallel + 4 single_hop；先跑 dev 规划，再做 Before/After。",
            "E2": "19 道高难度多跳/多事实题，按 required_all 判完整正确。",
        },
        "limitations": [
            "8 条链式题都是供应商-证书二跳模板，难度中等，不代表所有链式类型。",
            "语料为 pilot1+pilot2 合并后的人工诊断语料，不是生产主库。",
            "E3/E2 尚未正式运行；本 manifest 只冻结题集和 dev gate。",
        ],
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "total": len(questions),
                "e3": len(e3),
                "e2": len(e2),
                "dev_gate": dev_summary,
                "hashes": manifest["hashes"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
