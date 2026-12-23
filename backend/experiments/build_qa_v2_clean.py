"""从冻结的 qa_v2.0 生成 qa_v2.1-clean 派生视图（不改原始文件）。"""

from __future__ import annotations

import copy
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = PROJECT_ROOT / "docs" / "experiments" / "datasets"

EXCLUDED_DEV_OVERLAP = [
    ("v2-fin-s01", "营业收入"),
    ("v2-fin-s02", "归母净利润"),
    ("v2-fin-s03", "基本每股收益"),
    ("v2-fin-s04", "研发投入占比"),
    ("v2-fin-s05", "动力电池全球使用量市占率"),
    ("v2-fin-s06", "每 10 股派发现金分红"),
    ("v2-pro-s01", "SC-100 循环寿命"),
    ("v2-aft-s01", "全国统一服务热线"),
    ("v2-aft-s02", "客服远程诊断时限"),
    ("v2-aft-s03", "停产后备件供应年限"),
    ("v2-aft-s05", "家用储能主要部件三包有效期"),
    ("v2-com-s01", "公司成立时间"),
    ("v2-com-s02", "公司 A 股股票代码"),
    ("v2-com-s03", "香港大埔火灾救援捐赠金额"),
    ("v2-com-s04", "废旧电池回收企业"),
    ("v2-com-s06", "公司核心价值观"),
    ("v2-reg-s01", "密码更新周期"),
    ("v2-reg-s02", "离开工位锁屏快捷键"),
    ("v2-reg-s04", "工作日加班费倍数"),
    ("v2-reg-s05", "直属上级申诉书面答复时限"),
]
EXCLUDED_IDS = [item[0] for item in EXCLUDED_DEV_OVERLAP]
PROMPT_LEAKAGE_ID = "v2-pro-c01"
RETAINED_NON_OVERLAP_ID = "v2-aft-s04"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, payload) -> str:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    return sha256_file(path)


def main() -> None:
    manifest_path = DATASET_DIR / "manifest.json"
    source_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    source_files = [
        "qa_v2.json",
        "qa_v2_e1.json",
        "qa_v2_e3.json",
        "qa_v2_e4.json",
        "permission_v1.json",
    ]
    # 先校验原始冻结文件未发生变化。
    for filename in source_files:
        if filename not in source_manifest["sha256"]:
            continue
        path = DATASET_DIR / filename
        assert sha256_file(path) == source_manifest["sha256"][filename], (
            f"冻结源文件哈希不匹配：{filename}"
        )

    source_core = json.loads(
        (DATASET_DIR / "qa_v2.json").read_text(encoding="utf-8")
    )
    source_by_id = {item["id"]: item for item in source_core}
    assert len(source_core) == 120
    assert len(source_by_id) == 120
    assert len(EXCLUDED_IDS) == 20 and len(set(EXCLUDED_IDS)) == 20
    missing_excluded = [item_id for item_id in EXCLUDED_IDS if item_id not in source_by_id]
    assert not missing_excluded, f"排除题号不在 qa_v2.0 中：{missing_excluded}"
    assert all(source_by_id[item_id]["type"] == "single_hop" for item_id in EXCLUDED_IDS)
    assert RETAINED_NON_OVERLAP_ID not in EXCLUDED_IDS
    assert source_by_id[RETAINED_NON_OVERLAP_ID]["type"] == "single_hop"

    clean_core = [
        copy.deepcopy(item)
        for item in source_core
        if item["id"] not in set(EXCLUDED_IDS)
    ]
    assert len(clean_core) == 100

    unanswerable_ids = []
    for item in clean_core:
        if item["type"] != "unanswerable":
            continue
        unanswerable_ids.append(item["id"])
        item["expected_behavior"] = "refuse"
        item["required_all"] = []
        item["answer_must_contain"] = []
        item["gold_chunks"] = []
        item["source_file_role"] = "scope_only"
        item["gold_files_role"] = "scope_only"
        item["e1_eligible"] = False
        item["e2_eligible"] = True
        item["judge_rule"] = "must_refuse"
        assert item["reference_answer"] == ["无法从现有资料回答"]
        assert item["gold_chunks"] == []
        assert item["source_file"] and item["gold_files"]
    assert len(unanswerable_ids) == 10

    clean_e1 = [
        copy.deepcopy(item) for item in clean_core if item["e1_eligible"]
    ]
    assert len(clean_e1) == 90
    c01_e1 = next(item for item in clean_e1 if item["id"] == PROMPT_LEAKAGE_ID)
    c01_e1["prompt_leakage_risk"] = True
    c01_e1["llm_eligible"] = False

    clean_e2 = [
        copy.deepcopy(item)
        for item in clean_core
        if item["id"] != PROMPT_LEAKAGE_ID
    ]
    assert len(clean_e2) == 99

    clean_chain = [
        copy.deepcopy(item)
        for item in clean_core
        if item["type"] == "chain" and item["id"] != PROMPT_LEAKAGE_ID
    ]
    clean_single_hop = [
        copy.deepcopy(item)
        for item in clean_core
        if item["type"] == "single_hop"
    ]
    clean_e3 = clean_chain + clean_single_hop
    assert len(clean_chain) == 24
    assert len(clean_single_hop) == 10
    assert len(clean_e3) == 34
    assert all(
        item["needs_round2"] is True and item["e3_label"] is True
        for item in clean_chain
    )
    assert all(
        item["needs_round2"] is False and item["e3_label"] is False
        for item in clean_single_hop
    )
    assert PROMPT_LEAKAGE_ID not in {item["id"] for item in clean_e3}

    clean_e4 = [
        copy.deepcopy(item) for item in clean_core if item["e4_eligible"]
    ]
    assert len(clean_e4) == 15

    views = {
        "qa_v2_clean.json": clean_core,
        "qa_v2_clean_e1.json": clean_e1,
        "qa_v2_clean_e2.json": clean_e2,
        "qa_v2_clean_e3.json": clean_e3,
        "qa_v2_clean_e4.json": clean_e4,
    }
    all_clean_ids = {item["id"] for item in clean_core}
    assert not (set(EXCLUDED_IDS) & all_clean_ids)
    assert RETAINED_NON_OVERLAP_ID in all_clean_ids
    assert PROMPT_LEAKAGE_ID in {item["id"] for item in clean_core}
    assert PROMPT_LEAKAGE_ID in {item["id"] for item in clean_e1}
    assert PROMPT_LEAKAGE_ID not in {item["id"] for item in clean_e2}
    assert PROMPT_LEAKAGE_ID not in {item["id"] for item in clean_e3}
    unanswerable_clean = [
        item for item in clean_core if item["type"] == "unanswerable"
    ]
    assert len(unanswerable_clean) == 10
    assert all(
        item["expected_behavior"] == "refuse"
        and item["judge_rule"] == "must_refuse"
        and item["required_all"] == []
        and item["answer_must_contain"] == []
        and item["gold_chunks"] == []
        and item["source_file_role"] == "scope_only"
        and item["gold_files_role"] == "scope_only"
        and item["e1_eligible"] is False
        and item["e2_eligible"] is True
        for item in unanswerable_clean
    )

    hashes = {}
    for filename, payload in views.items():
        hashes[filename] = write_json(DATASET_DIR / filename, payload)

    permission_hash = sha256_file(DATASET_DIR / "permission_v1.json")
    assert permission_hash == source_manifest["sha256"]["permission_v1.json"]

    clean_by_domain = Counter(item["domain"] for item in clean_core)
    clean_by_type = Counter(item["type"] for item in clean_core)
    clean_by_difficulty = Counter(item["difficulty"] for item in clean_core)
    clean_by_style = Counter(item["style"] for item in clean_core)
    excluded_entries = []
    for item_id, fact in EXCLUDED_DEV_OVERLAP:
        source = source_by_id[item_id]
        excluded_entries.append(
            {
                "id": item_id,
                "domain": source["domain"],
                "type": source["type"],
                "question": source["question"],
                "fact": fact,
                "reason": "该 single_hop 答案事实已被旧 75 题 dev/regression 集覆盖",
            }
        )

    clean_manifest = {
        "version": "qa_v2.1-clean",
        "status": "frozen",
        "created_at": date.today().isoformat(),
        "frozen_version": "qa_v2.1-clean",
        "frozen_note": "冻结后不得修改；如需调整，新增 qa_v2.2。",
        "derived_from": {
            "version": source_manifest.get(
                "frozen_version", source_manifest["version"]
            ),
            "manifest": "manifest.json",
            "manifest_sha256": sha256_file(manifest_path),
            "source_sha256": {
                name: source_manifest["sha256"][name]
                for name in source_files
                if name in source_manifest["sha256"]
            },
        },
        "corpus": source_manifest["corpus"],
        "files": {
            "core": "qa_v2_clean.json",
            "e1_view": "qa_v2_clean_e1.json",
            "e2_view": "qa_v2_clean_e2.json",
            "e3_view": "qa_v2_clean_e3.json",
            "e4_view": "qa_v2_clean_e4.json",
            "permission": "permission_v1.json",
        },
        "view_counts": {
            "core": len(clean_core),
            "e1": len(clean_e1),
            "e2": len(clean_e2),
            "e3": {
                "total": len(clean_e3),
                "chain": len(clean_chain),
                "single_hop": len(clean_single_hop),
            },
            "e4": len(clean_e4),
            "permission": len(
                json.loads(
                    (DATASET_DIR / "permission_v1.json").read_text(encoding="utf-8")
                )
            ),
        },
        "core_counts": {
            "total": len(clean_core),
            "by_domain": dict(sorted(clean_by_domain.items())),
            "by_type": dict(sorted(clean_by_type.items())),
            "by_difficulty": dict(sorted(clean_by_difficulty.items())),
            "by_style": dict(sorted(clean_by_style.items())),
            "unanswerable": len(unanswerable_clean),
            "e1_eligible": len(clean_e1),
            "e4_eligible": len(clean_e4),
        },
        "excluded_dev_overlap_count": len(excluded_entries),
        "excluded_dev_overlap_ids": EXCLUDED_IDS,
        "excluded_dev_overlap": excluded_entries,
        "retained_non_overlap": [
            {
                "id": RETAINED_NON_OVERLAP_ID,
                "question": source_by_id[RETAINED_NON_OVERLAP_ID]["question"],
                "reason": "仅与旧题共享“5 年”数值；维修记录保存期限与备件供应期限是不同事实，保留。",
            }
        ],
        "prompt_leakage": {
            "id": PROMPT_LEAKAGE_ID,
            "question": source_by_id[PROMPT_LEAKAGE_ID]["question"],
            "prompt_leakage_excluded_in": ["e2", "e3"],
            "e1_retained": True,
            "e1_flags": {
                "prompt_leakage_risk": True,
                "llm_eligible": False,
            },
            "reason": "与增强模式规划提示词示例 2 使用同一 SC-500 → 电芯 → 25℃ 循环寿命实体链和目标属性；E1 仅检索不受影响。",
        },
        "unanswerable_policy": {
            "count": len(unanswerable_clean),
            "expected_behavior": "refuse",
            "judge_rule": "must_refuse",
            "required_all": [],
            "answer_must_contain": [],
            "gold_chunks": [],
            "source_file_role": "scope_only",
            "gold_files_role": "scope_only",
            "e1_eligible": False,
            "e2_eligible": True,
            "reference_answer_note": "保留“无法从现有资料回答”，判定以 expected_behavior 和 judge_rule 为准。",
        },
        "permission_counts": source_manifest["permission_counts"],
        "sha256": {
            **hashes,
            "permission_v1.json": permission_hash,
        },
    }
    manifest_clean_hash = write_json(
        DATASET_DIR / "manifest_clean.json", clean_manifest
    )

    # 写完后再次确认 qa_v2.0 源文件完全未变。
    for filename in source_files:
        if filename in source_manifest["sha256"]:
            assert sha256_file(DATASET_DIR / filename) == source_manifest["sha256"][filename]

    print(json.dumps(
        {
            "version": clean_manifest["version"],
            "view_counts": clean_manifest["view_counts"],
            "excluded_dev_overlap_count": clean_manifest["excluded_dev_overlap_count"],
            "e3_single_hop_negatives": len(clean_single_hop),
            "manifest_clean_sha256": manifest_clean_hash,
            "sha256": clean_manifest["sha256"],
        },
        ensure_ascii=False,
        indent=2,
    ))


if __name__ == "__main__":
    main()
