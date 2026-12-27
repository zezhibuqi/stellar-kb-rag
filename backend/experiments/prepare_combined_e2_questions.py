"""构建 combined-e2-v1 的 E2 题集：原 E2 99 题 + 可用 hard/chain 25 题。

排除在 combined-e2 上失效的 HM-02、HM-04、HM-07、HC-03。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import unicodedata
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
ROOT = (BACKEND_DIR / "data/combined-e2-v1").resolve()
OUT_DIR = PROJECT_ROOT / "docs/experiments/combined-e2-v1"
ORIGINAL = PROJECT_ROOT / "docs/experiments/datasets/qa_v2_clean_e2.json"
HARD = PROJECT_ROOT / "docs/experiments/hard-multihop-v1/questions_enriched.json"
OUT = OUT_DIR / "questions_e2.json"
MANIFEST = OUT_DIR / "manifest_e2.json"

os.environ["DATABASE_URL"] = str(ROOT / "app.db")
os.environ["CHROMA_PERSIST_DIR"] = str(ROOT / "chroma")
os.environ["JWT_SECRET_KEY"] = "combined-e2-only-not-production"
sys.path.insert(0, str(BACKEND_DIR))

import chroma_store  # noqa: E402

VALID_HARD = {
    "HS-01", "HS-02", "HS-03", "HS-04", "HS-05", "HS-06", "HS-07", "HS-08",
    "HM-01", "HM-03", "HM-05", "HM-06", "HC-01", "HC-02", "HC-04",
}

CM = [
    {
        "id": "CM-01", "type": "chain", "domain": "product",
        "question": "主库 SC-500 规格书采用的电芯，在新备件目录中的备件编码是什么？",
        "reference_answer": ["SP-CELL-587"], "required_all": ["SP-CELL-587"],
        "answer_must_contain": ["SP-CELL-587"],
        "gold_anchors": [
            "采用公司自研 SC-300 587 Ah 大容量电芯",
            "| SP-CELL-587 | 587 Ah | 3.20 V | 11.2 kg | ≥12000 次 @25℃ | SC-300、SC-500 | 量产 |",
        ],
    },
    {
        "id": "CM-02", "type": "multi_attribute", "domain": "product",
        "question": "主库 SC-500 规格书的系统质保，与新兼容矩阵中 SC-500 的系统质保是否一致？",
        "reference_answer": ["一致：10 年或 8000 次循环"], "required_all": ["一致", "10 年", "8000"],
        "answer_must_contain": ["一致", "10 年", "8000"],
        "gold_anchors": [
            "系统质保：10 年或 8000 次循环（以先到为准），SOH ≥ 70%",
            "系统质保 10 年或 8000 次循环（以先到为准）",
        ],
    },
    {
        "id": "CM-03", "type": "chain", "domain": "product",
        "question": "主库 SC-500 规格书的 BMS 最大均衡电流，对应新兼容矩阵中的标准 BMS 型号是什么？",
        "reference_answer": ["BMS-500"], "required_all": ["BMS-500", "2.0 A"],
        "answer_must_contain": ["BMS-500", "2.0 A"],
        "gold_anchors": [
            "| 均衡方式 | 主动均衡，最大 2 A |",
            "| BMS-500 | SC-500 | 主动 | 2.0 A | 标准 |",
        ],
    },
    {
        "id": "CM-04", "type": "multi_attribute", "domain": "product",
        "question": "主库 SC-500 规格书采用的电芯，与新兼容矩阵中 SC-500 的电芯容量是否一致？",
        "reference_answer": ["一致：587 Ah"], "required_all": ["一致", "587 Ah"],
        "answer_must_contain": ["一致", "587 Ah"],
        "gold_anchors": [
            "采用公司自研 SC-300 587 Ah 大容量电芯",
            "| SC-500 | 100 kW | 215 kWh | PCS-100 | BMS-500 | EMS-PRO-2 | 587 Ah |",
        ],
    },
    {
        "id": "CM-05", "type": "table_numeric", "domain": "finance",
        "question": "2025 年储能电池系统营收（主库摘要）比 2024 年储能电池系统收入（新历史附表）增加多少千元？",
        "reference_answer": ["7,019,820 千元"], "required_all": ["7,019,820"],
        "answer_must_contain": ["7,019,820"],
        "gold_anchors": [
            "| 储能电池系统 | 62,439,820 | 14.74% | 45,763,689 | 26.71% | 8.99% |",
            "| 储能电池系统 | 48,760,000 | 55,420,000 | 24.80% | 25.60% |",
        ],
    },
    {
        "id": "CM-06", "type": "table_numeric", "domain": "finance",
        "question": "2025 年储能电池系统毛利率（主库摘要）比 2024 年储能毛利率（新历史附表）高多少个百分点？",
        "reference_answer": ["1.11 个百分点"], "required_all": ["1.11"],
        "answer_must_contain": ["1.11"],
        "gold_anchors": [
            "| 储能电池系统 | 62,439,820 | 14.74% | 45,763,689 | 26.71% | 8.99% |",
            "| 储能电池系统 | 48,760,000 | 55,420,000 | 24.80% | 25.60% |",
        ],
    },
    {
        "id": "CM-07", "type": "chain", "domain": "product",
        "question": "主库 SC-300 规格书的 25℃ 循环寿命，与新备件目录 SP-CELL-587 的循环寿命是否一致？",
        "reference_answer": ["一致：≥12000 次"], "required_all": ["一致", "12000"],
        "answer_must_contain": ["一致", "12000"],
        "gold_anchors": [
            "| 循环寿命 | 0.5C/0.5C，25 ℃，SOH≥70% | ≥ 12000 次 |",
            "| SP-CELL-587 | 587 Ah | 3.20 V | 11.2 kg | ≥12000 次 @25℃ | SC-300、SC-500 | 量产 |",
        ],
    },
    {
        "id": "CM-08", "type": "table_numeric", "domain": "finance",
        "question": "主库 2025 摘要中的研发投入，比新历史附表 2024 研发投入增加多少千元？",
        "reference_answer": ["3,539,825 千元"], "required_all": ["3,539,825"],
        "answer_must_contain": ["3,539,825"],
        "gold_anchors": [
            "| 研发投入金额（千元） | 22,146,581 | 18,606,756 | 18,356,108 |",
            "| 2024 | 18,606,756 | 5.14% | 21,440 | 14.10% |",
        ],
    },
    {
        "id": "CM-09", "type": "table_numeric", "domain": "finance",
        "question": "主库 2025 摘要中的归母净利润，比新历史附表 2024 归母净利润增加多少千元？",
        "reference_answer": ["21,456,600 千元"], "required_all": ["21,456,600"],
        "answer_must_contain": ["21,456,600"],
        "gold_anchors": [
            "| 归属于上市公司股东的净利润 | 72,201,282 | 50,744,682 | 44,121,248 | 42.28% |",
            "| 2024 | 362,012,554 | 10.18% | 50,744,682 | 23.10% |",
        ],
    },
    {
        "id": "CM-10", "type": "multi_attribute", "domain": "product",
        "question": "主库 SC-500 规格书中的循环寿命，与新兼容矩阵中 SC-500 的系统质保循环次数是否一致？",
        "reference_answer": ["一致：8000 次"], "required_all": ["一致", "8000"],
        "answer_must_contain": ["一致", "8000"],
        "gold_anchors": [
            "| 循环寿命 | ≥ 8000 次（0.5C/0.5C，SOH≥70%） |",
            "系统质保 10 年或 8000 次循环（以先到为准）",
        ],
    },
]


def norm(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "").lower()
    for token in ("**", "`", " ", "\n", "\t", ","):
        value = value.replace(token, "")
    return value


def main() -> None:
    chroma_store.COLLECTION_NAME = "combined_e2_v1"
    data = chroma_store.get_collection().get(include=["documents", "metadatas"])
    rows = [
        {"text": doc or "", "norm": norm(doc or ""), "meta": meta}
        for doc, meta in zip(data["documents"], data["metadatas"])
    ]
    by_file_start = {(r["meta"]["filename"], r["meta"].get("start_line")): r for r in rows}

    def map_anchor(anchor: str) -> dict:
        needle = norm(anchor)
        hits = [r for r in rows if needle and needle in r["norm"]]
        if not hits:
            raise RuntimeError(f"anchor 未命中：{anchor}")
        hits.sort(key=lambda r: len(r["text"]))
        hit = hits[0]
        return {
            "doc_id": hit["meta"]["doc_id"],
            "filename": hit["meta"]["filename"],
            "chunk_id": hit["meta"]["chunk_id"],
            "start_line": hit["meta"].get("start_line"),
            "parent_type": hit["meta"].get("chunk_type"),
            "anchor": anchor,
        }

    questions = []
    original = json.loads(ORIGINAL.read_text(encoding="utf-8"))
    for item in original:
        remapped = []
        for gold in item.get("gold_chunks") or []:
            key = (gold.get("filename"), gold.get("start_line"))
            hit = by_file_start.get(key)
            if hit is None:
                evidence = gold.get("evidence") or ""
                hits = [r for r in rows if norm(evidence) and norm(evidence) in r["norm"]]
                if not hits:
                    raise RuntimeError(f"{item['id']} gold 无法重映射：{key}")
                hit = hits[0]
            meta = hit["meta"]
            remapped.append({
                "doc_id": meta["doc_id"],
                "filename": meta["filename"],
                "chunk_id": meta["chunk_id"],
                "start_line": meta.get("start_line"),
                "parent_type": meta.get("chunk_type"),
                "evidence": gold.get("evidence"),
            })
        new_item = dict(item)
        new_item["gold_chunks"] = remapped
        new_item["source"] = "original_e2"
        questions.append(new_item)

    hard = json.loads(HARD.read_text(encoding="utf-8"))["questions"]
    for item in hard:
        if item["id"] not in VALID_HARD:
            continue
        chunks = [map_anchor(a) for a in item.get("gold_anchors") or []]
        questions.append({
            "id": item["id"],
            "split": "test",
            "domain": item["domain"],
            "type": "chain" if item["type"] == "sequential_dependency" else (
                "multi_attribute" if item["type"] == "multi_fact_parallel" else "single_hop"
            ),
            "difficulty": item["difficulty"],
            "style": "mixed",
            "question": item["question"],
            "reference_answer": item["reference_answer"],
            "required_all": item["required_all"],
            "answer_must_contain": item["answer_must_contain"],
            "source_file": chunks[0]["filename"],
            "gold_files": sorted({c["filename"] for c in chunks}),
            "gold_chunks": chunks,
            "needs_round2": item["type"] == "sequential_dependency",
            "allowed_roles": ["admin"],
            "expected_behavior": "answer",
            "e1_eligible": False,
            "e2_eligible": True,
            "e4_eligible": False,
            "e3_label": item["type"] == "sequential_dependency",
            "notes": item.get("notes", ""),
            "source": "hard_multihop",
        })

    for item in CM:
        chunks = [map_anchor(a) for a in item["gold_anchors"]]
        questions.append({
            "id": item["id"],
            "split": "test",
            "domain": item["domain"],
            "type": item["type"],
            "difficulty": "L4",
            "style": "mixed",
            "question": item["question"],
            "reference_answer": item["reference_answer"],
            "required_all": item["required_all"],
            "answer_must_contain": item["answer_must_contain"],
            "source_file": chunks[0]["filename"],
            "gold_files": sorted({c["filename"] for c in chunks}),
            "gold_chunks": chunks,
            "needs_round2": item["type"] == "chain",
            "allowed_roles": ["admin"],
            "expected_behavior": "answer",
            "e1_eligible": False,
            "e2_eligible": True,
            "e4_eligible": False,
            "e3_label": item["type"] == "chain",
            "notes": "跨主库与扩展语料的 combined 题。",
            "source": "combined_cm",
        })

    seen = set()
    for item in questions:
        key = norm(item["question"])
        if key in seen:
            raise RuntimeError(f"重复题：{item['id']} {item['question']}")
        seen.add(key)
    counts = Counter(item["type"] for item in questions)
    if len(questions) != 124:
        raise RuntimeError(f"combined E2 题数应为 124，实际 {len(questions)}")
    OUT.write_text(json.dumps(questions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "version": "combined-e2-v1-e2",
        "questions": len(questions),
        "types": dict(counts),
        "sources": dict(Counter(item["source"] for item in questions)),
        "excluded_hard": ["HM-02", "HM-04", "HM-07", "HC-03"],
        "exclusion_reason": "combined-e2 中 SC-400 改为 SC-450、制度当前/旧版文档已排除、员工手册主版本为 V3.1",
        "sha256": hashlib.sha256(OUT.read_bytes()).hexdigest(),
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
