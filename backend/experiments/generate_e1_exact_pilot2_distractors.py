"""生成 E1 精确匹配 pilot2 的干扰文档。

只用于独立 pilot collection，不写入主库。文档包含大量相似型号/编码/旧版本，
用于制造 lexical competition，但不复制 pilot 题目的 gold_anchor 原句。
"""

from __future__ import annotations

from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "docs/experiments/e1-exact-pilot2/corpus"


def write(name: str, lines: list[str]) -> None:
    (OUT / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def regional_products() -> None:
    regions = ["N", "E", "S", "W", "C"]
    lines = [
        "# 星穹科技区域项目选型补充册（2025 历史版）",
        "",
        "> 说明：本册为区域项目历史选型记录，型号后缀 -N/-E/-S/-W/-C 表示区域项目版本，"
        "与总部标准型号不是同一 BOM。当前项目请以《星穹科技储能产品兼容性矩阵（V2.3）》为准。",
        "",
    ]
    for region in regions:
        lines += [
            f"## {region} 区域项目选型表",
            "",
            "| 项目型号 | 功率 | 容量 | PCS | BMS | EMS | 状态 |",
            "|---|---:|---:|---|---|---|---|",
        ]
        for i in range(1, 9):
            lines.append(
                f"| SC-500-{region}{i} | 100 kW | {210 + i} kWh | PCS-100-{region}{i} | "
                f"BMS-500-{region}{i} | EMS-PRO-2-{region}{i} | 历史项目 |"
            )
        lines += [
            "",
            f"区域备注：{region} 区域项目使用 PCS-100-{region} 系列，不能直接替换总部 PCS-100；"
            f"BMS-500-{region} 系列与总部 BMS-500 的通信协议不同。",
            "",
            "### 区域替代关系",
            "",
            "| 区域 | 历史 PCS | 历史 BMS | 历史 EMS | 替代限制 |",
            "|---|---|---|---|---|",
        ]
        for i in range(1, 6):
            lines.append(
                f"| {region} | PCS-100-{region}{i} | BMS-500-{region}{i} | "
                f"EMS-PRO-2-{region}{i} | 仅限历史项目，不得写入新 BOM |"
            )
        lines += ["", "### 区域变更记录", ""]
        for i in range(1, 7):
            lines.append(
                f"- 2025-{i:02d}-15：{region} 区域第 {i} 批项目完成选型复核，"
                f"PCS-100-{region}{i} 与 BMS-500-{region}{i} 配套使用。"
            )
        lines += [""]
    write("06_product_compatibility_regional.md", lines)


def legacy_parts() -> None:
    lines = [
        "# 星穹科技历史备件与替代编码册（2024—2025）",
        "",
        "> 说明：本册收录历史备件与区域替代编码，编码后缀 -Bxx 表示历史批次，"
        "不代表当前量产备件。当前维修请以《星穹科技备件与物料编码目录（V1.6）》为准。",
        "",
        "## 历史电芯备件",
        "",
        "| 编码 | 规格 | 电压 | 循环寿命 | 适用区域 | 状态 |",
        "|---|---:|---:|---:|---|---|",
    ]
    for i in range(1, 21):
        lines.append(
            f"| SP-CELL-587-B{i:02d} | {585 + i % 3} Ah | 3.20 V | {9000 + i * 100} 次 | "
            f"区域 {i % 5 + 1} | 历史批次 |"
        )
    lines += [
        "",
        "## 历史 PCS 备件",
        "",
        "| 编码 | 对应 PCS | 功率 | 适用区域 | 状态 |",
        "|---|---|---:|---|---|",
    ]
    for i in range(1, 16):
        lines.append(
            f"| SP-PCS-100-B{i:02d} | PCS-100-B{i:02d} | 100 kW | 区域 {i % 5 + 1} | 历史批次 |"
        )
    lines += [
        "",
        "## 历史 BMS 备件",
        "",
        "| 编码 | 对应 BMS | 均衡方式 | 适用区域 | 状态 |",
        "|---|---|---|---|---|",
    ]
    for i in range(1, 16):
        lines.append(
            f"| SP-BMS-500-B{i:02d} | BMS-500-B{i:02d} | 主动 | 区域 {i % 5 + 1} | 历史批次 |"
        )
    lines += [
        "",
        "## 替代规则",
        "",
        "1. 历史批次备件不得直接替代当前批次；必须核对当前 BOM 与通信协议。",
        "2. `-Bxx` 后缀只表示历史批次，不代表性能等级。",
        "3. 区域备件编码与总部标准编码不互通，跨区域调拨需重新验证。",
        "4. 历史电芯备件只能用于同区域历史项目维修，不得用于新项目。",
        "",
        "## 历史维修记录摘录",
        "",
        "| 日期 | 区域 | 旧件 | 新件 | 结果 |",
        "|---|---|---|---|---|",
    ]
    for i in range(1, 16):
        lines.append(
            f"| 2025-{i:02d}-10 | 区域 {i % 5 + 1} | SP-CELL-587-B{i:02d} | "
            f"SP-CELL-587-B{(i % 20) + 1:02d} | 已完成 |"
        )
    write("07_spare_parts_legacy.md", lines)


def supplier_archive(prefix: str, start: int, count: int, title: str) -> None:
    lines = [
        f"# {title}",
        "",
        "> 说明：本档案为历史供应商与证书归档，证书编号与当前有效证书不同；"
        "当前准入请以《星穹科技供应商与认证台账（2026 年第一季度）》为准。",
        "",
        "## 供应商证书归档",
        "",
        "| 供应商编码 | 供应商名称 | 证书类型 | 证书编号 | 覆盖产品 | 状态 |",
        "|---|---|---|---|---|---|",
    ]
    for i in range(count):
        n = start + i
        lines.append(
            f"| SUP-{prefix}-{n:03d} | {prefix} 区域供应商 {n:03d} | ISO 14001 | "
            f"{prefix}-EMS-2028-{n:03d} | 区域液冷板 | 历史归档 |"
        )
    lines += [
        "",
        "## 合同归档",
        "",
        "| 合同号 | 供应商编码 | 合同类型 | 有效期 | 备注 |",
        "|---|---|---|---|---|",
    ]
    for i in range(count):
        n = start + i
        lines.append(
            f"| {prefix}-HT-2025-{n:03d} | SUP-{prefix}-{n:03d} | 区域采购 | "
            f"2025-01-01 至 2025-12-31 | 已关闭 |"
        )
    lines += [
        "",
        "## 归档说明",
        "",
        "1. 历史证书编号只用于追溯，不得作为当前投标或量产依据。",
        "2. 同一供应商不同区域的证书编号不同，不能跨区域引用。",
        "3. 历史合同到期后自动关闭；续签需重新走准入流程。",
        "",
    ]
    write(f"08_supplier_archive_{prefix.lower()}.md", lines)


def policy_archive() -> None:
    lines = [
        "# 星穹科技旧版制度汇编（2024—2025 历史归档）",
        "",
        "> 说明：本汇编仅用于历史追溯，所有条款均已被当前版本替代。",
        "当前业务请以《星穹科技制度条款与版本登记表（2026）》为准。",
        "",
        "## 员工手册历史版本",
        "",
        "| 版本 | 生效日期 | 月加班上限 | 年休假 1—10 年 | 状态 |",
        "|---|---|---:|---:|---|",
        "| V2.8 | 2024-01-01 | 48 小时 | 5 天 | 已废止 |",
        "| V3.0 | 2025-01-01 | 44 小时 | 5 天 | 已废止 |",
        "| V3.1 | 2025-07-01 | 40 小时 | 5 天 | 已废止 |",
        "",
        "## 差旅报销历史版本",
        "",
        "| 版本 | 生效日期 | 一线城市住宿 | 其他城市住宿 | 状态 |",
        "|---|---|---:|---:|---|",
        "| V1.8 | 2024-01-01 | 280 元/天 | 220 元/天 | 已废止 |",
        "| V2.0 | 2025-01-01 | 300 元/天 | 250 元/天 | 已废止 |",
        "",
        "## 信息安全历史版本",
        "",
        "| 版本 | 生效日期 | 密码更换周期 | USB 管理 | 状态 |",
        "|---|---|---:|---|---|",
        "| V3.5 | 2024-01-01 | 365 天 | 登记使用 | 已废止 |",
        "| V3.9 | 2025-01-01 | 180 天 | 审批使用 | 已废止 |",
        "",
        "## 申诉制度历史版本",
        "",
        "| 版本 | 生效日期 | 第一步提出时限 | 上级答复时限 | 状态 |",
        "|---|---|---:|---:|---|",
        "| V1.0 | 2024-01-01 | 15 个工作日 | 10 个工作日 | 已废止 |",
        "| V1.2 | 2025-01-01 | 10 个工作日 | 5 个工作日 | 已废止 |",
        "",
        "## 版本引用规则",
        "",
        "1. 旧版制度只用于历史审计，不得用于当前业务。",
        "2. 版本号、生效日期、条款号和数值必须同时核对。",
        "3. 如果只写制度名称，默认引用当前有效版本。",
        "",
    ]
    write("09_policy_archive_old_versions.md", lines)


def glossary_extended() -> None:
    lines = [
        "# 星穹科技术语与型号别名扩展表（历史版）",
        "",
        "> 说明：本表为历史别名与区域术语，不代表当前标准术语。",
        "",
        "## 型号别名",
        "",
        "| 别名 | 对应型号 | 区域 | 状态 |",
        "|---|---|---|---|",
    ]
    for i in range(1, 21):
        lines.append(f"| SC-500-{i:02d} 旧称 | SC-500-N{i % 5 + 1} | 区域 {i % 5 + 1} | 历史别名 |")
    lines += [
        "",
        "## 缩略语扩展",
        "",
        "| 缩略语 | 历史含义 | 当前含义 | 备注 |",
        "|---|---|---|---|",
        "| RTE | Round-Trip Energy | Round-Trip Efficiency | 旧写法已废弃 |",
        "| SOH | State of Health | State of Health | 一致 |",
        "| BMS | Battery Monitor System | Battery Management System | 旧写法已废弃 |",
        "| PCS | Power Control System | Power Conversion System | 旧写法已废弃 |",
        "| EMS | Energy Monitor System | Energy Management System | 旧写法已废弃 |",
        "| SOC | State of Capacity | State of Charge | 旧写法已废弃 |",
        "| VOC | Volatile Organic Compound | Volatile Organic Compounds | 单复数差异 |",
        "",
        "## 区域叫法",
        "",
        "| 区域叫法 | 标准术语 | 说明 |",
        "|---|---|---|",
        "| 大柜 | 工商业储能一体柜 | 销售口语 |",
        "| 小柜 | 工商业储能柜 | 销售口语 |",
        "| 电箱 | 电池簇 | 工程口语 |",
        "| 变流柜 | PCS 柜 | 工程口语 |",
        "",
    ]
    write("10_glossary_extended.md", lines)


def project_archive() -> None:
    lines = [
        "# 星穹科技区域项目合同台账（2025 历史）",
        "",
        "> 说明：本台账为历史项目合同，合同号与当前项目不同。",
        "",
        "## 合同总表",
        "",
        "| 合同号 | 客户 | 项目型号 | PCS | BMS | 金额 | 状态 |",
        "|---|---|---|---|---|---:|---|",
    ]
    for i in range(1, 31):
        lines.append(
            f"| XQ-2025-{i:03d} | 区域客户 {i:02d} | SC-500-N{i % 5 + 1} | "
            f"PCS-100-N{i % 5 + 1} | BMS-500-N{i % 5 + 1} | {800000 + i * 12000} 元 | 已关闭 |"
        )
    lines += [
        "",
        "## 项目变更记录",
        "",
        "| 日期 | 合同号 | 变更内容 | 审批人 |",
        "|---|---|---|---|",
    ]
    for i in range(1, 21):
        lines.append(
            f"| 2025-{i:02d}-20 | XQ-2025-{i:03d} | PCS-100-N{i % 5 + 1} 改为 "
            f"PCS-100-N{(i % 5) + 2} | 区域经理 |"
        )
    lines += [
        "",
        "## 归档规则",
        "",
        "1. 历史合同不参与当前项目选型。",
        "2. 合同号、项目型号、PCS/BMS 型号必须逐项核对。",
        "3. 区域项目型号与总部标准型号不可混用。",
        "",
    ]
    write("11_project_contract_archive.md", lines)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    regional_products()
    legacy_parts()
    supplier_archive("HC", 101, 12, "瀚川区域供应商历史档案")
    supplier_archive("XH", 201, 12, "星海区域供应商历史档案")
    policy_archive()
    glossary_extended()
    project_archive()
    print("pilot2 distractor docs written", len(list(OUT.glob("*.md"))))


if __name__ == "__main__":
    main()
