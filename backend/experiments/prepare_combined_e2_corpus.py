"""生成 combined-e2-v1 的归一化扩展语料（不改主库、不改 hard-multihop-v1）。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE = PROJECT_ROOT / "docs/experiments/hard-multihop-v1/corpus"
OUT = PROJECT_ROOT / "docs/experiments/combined-e2-v1/corpus"
MANIFEST = PROJECT_ROOT / "docs/experiments/combined-e2-v1/manifest.json"

EXCLUDE = {"04a_policy_current.md", "09_policy_archive_old_versions.md"}


def normalize(text: str) -> str:
    text = text.replace("星穹科技", "星辰科技集团").replace("星穹", "星辰")
    text = text.replace("SC-400", "SC-450")
    lines = []
    for line in text.splitlines():
        if "2025（旧口径）" in line:
            continue
        lines.append(line)
    return "\n".join(lines) + "\n"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = []
    for path in sorted(SOURCE.glob("*.md")):
        if path.name in EXCLUDE:
            continue
        content = normalize(path.read_text(encoding="utf-8"))
        target = OUT / path.name
        target.write_text(content, encoding="utf-8")
        files.append({"filename": path.name, "sha256": sha(content)})
    if len(files) != 12:
        raise RuntimeError(f"归一化扩展语料应为 12 篇，实际 {len(files)}")
    all_text = "\n".join((OUT / item["filename"]).read_text(encoding="utf-8") for item in files)
    checks = {
        "star_dome_left": "星穹" in all_text,
        "sc400_left": "SC-400" in all_text,
        "old_2025_left": "2025（旧口径）" in all_text,
    }
    if any(checks.values()):
        raise RuntimeError(f"归一化残留：{checks}")
    manifest = {
        "version": "combined-e2-v1-corpus",
        "source": "hard-multihop-v1/corpus",
        "output": "docs/experiments/combined-e2-v1/corpus",
        "documents": len(files),
        "files": files,
        "resolutions": {
            "company_name": "星穹科技/星穹 -> 星辰科技集团/星辰",
            "sc400_conflict": "扩展语料 SC-400 -> SC-450，保留主库 SC-400 固态电池",
            "policy_conflict": "排除 04a_policy_current.md 与 09_policy_archive_old_versions.md，主库政策文档为唯一版本",
            "finance_conflict": "删除 2025（旧口径）行，仅保留 2023/2024 历史数据",
        },
        "checks": checks,
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
