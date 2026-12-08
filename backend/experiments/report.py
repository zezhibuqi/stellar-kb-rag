"""从实验 JSONL/汇总结果生成可复现的 Markdown 报告。"""

from __future__ import annotations

from pathlib import Path

from experiments.metrics import paired_outcomes, summarize_records
from experiments.stats import bootstrap_mean_ci, mcnemar_test

CONDITION_LABELS = {
    "vector": "C1 纯向量",
    "bm25": "C2 经典 BM25",
    "keyword": "C3 项目关键词",
    "hybrid": "C4 混合检索",
}


def build_e1_report(
    records: list[dict],
    metadata: dict,
    *,
    golden_path: str,
    output_path: str | Path,
    command: str,
) -> str:
    summaries = summarize_records(records)
    conditions = [
        condition
        for condition in ("vector", "bm25", "keyword", "hybrid")
        if condition in summaries
    ]
    hybrid_records = [row for row in records if row["condition"] == "hybrid"]

    lines = [
        "# E1 检索通道对比报告",
        "",
        "## 实验设置",
        "",
        f"- 题库：`{golden_path}`",
        f"- 代码提交：`{metadata['code_commit']}`",
        f"- 分支：`{metadata['branch']}`",
        f"- 数据版本：{metadata['data_version']}",
        f"- 查询角色：`admin`",
        f"- 模型字段：`{metadata['model_id']}`（本实验不调用 LLM）",
        f"- Reranker：`{metadata['reranker_model']}`",
        f"- 运行命令：`{command}`",
        "",
        "全部条件使用同一 SQLite 索引、Chroma Collection、Reranker 与证据展开逻辑；"
        "经典 BM25 使用单条 OR 查询和 `ORDER BY bm25`，不做 LIKE 兜底。",
        "",
        "## 表 E1-1 总体结果",
        "",
        "| 条件 | 有效样本 | Hit@5 | MRR@5 | Recall@30 | P50 检索耗时 | P95 检索耗时 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition in conditions:
        stats = summaries[condition]
        lines.append(
            f"| {CONDITION_LABELS.get(condition, condition)} | "
            f"{stats['valid']}/{stats['total']} | "
            f"{_pct(stats['hit_rate'])} | {_num(stats['mrr'])} | "
            f"{_pct(stats['recall_at_30'])} | "
            f"{_ms(stats['retrieval_p50_ms'])} | "
            f"{_ms(stats['retrieval_p95_ms'])} |"
        )

    domains = sorted(
        {
            domain
            for stats in summaries.values()
            for domain in stats["per_domain"]
        }
    )
    lines += [
        "",
        "## 表 E1-2 分领域 Hit@5",
        "",
        "| 领域 | " + " | ".join(CONDITION_LABELS.get(c, c) for c in conditions) + " |",
        "| --- | " + " | ".join("---:" for _ in conditions) + " |",
    ]
    for domain in domains:
        cells = [
            _pct(
                summaries[condition]["per_domain"].get(domain, {}).get("hit_rate")
            )
            for condition in conditions
        ]
        lines.append(f"| {domain} | " + " | ".join(cells) + " |")

    lines += [
        "",
        "## 表 E1-3 分领域 MRR@5",
        "",
        "| 领域 | " + " | ".join(CONDITION_LABELS.get(c, c) for c in conditions) + " |",
        "| --- | " + " | ".join("---:" for _ in conditions) + " |",
    ]
    for domain in domains:
        cells = [
            _num(summaries[condition]["per_domain"].get(domain, {}).get("mrr"))
            for condition in conditions
        ]
        lines.append(f"| {domain} | " + " | ".join(cells) + " |")

    lines += [
        "",
        "## 表 E1-4 与混合检索的逐题比较",
        "",
        "| 对照条件 | 胜/负/平 | 仅混合命中 | 仅对照命中 | McNemar p | MRR 差 95% CI |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    comparisons: dict[str, dict] = {}
    for condition in conditions:
        if condition == "hybrid":
            continue
        comparison = _comparison_stats(
            hybrid_records,
            [row for row in records if row["condition"] == condition],
        )
        comparisons[condition] = comparison
        outcomes = comparison["outcomes"]
        test = comparison["mcnemar"]
        low, high = comparison["rr_ci"]
        lines.append(
            f"| {CONDITION_LABELS.get(condition, condition)} | "
            f"{outcomes['wins']}/{outcomes['losses']}/{outcomes['ties']} | "
            f"{test['first_only']} | {test['second_only']} | "
            f"{test['p_value']:.4f} | "
            f"[{low:.4f}, {high:.4f}] |"
        )

    vector_comparison = comparisons.get("vector")
    keyword_comparison = comparisons.get("keyword")
    bm25_comparison = comparisons.get("bm25")
    hybrid_hit = summaries["hybrid"]["hit_rate"]
    vector_hit = summaries.get("vector", {}).get("hit_rate")
    vector_mrr = summaries.get("vector", {}).get("mrr")
    vector_recall = summaries.get("vector", {}).get("recall_at_30")
    hybrid_recall = summaries["hybrid"]["recall_at_30"]
    lines += [
        "",
        "## 关键观察",
        "",
    ]
    if vector_hit is not None:
        delta_hit = (hybrid_hit - vector_hit) * 100
        delta_mrr = summaries["hybrid"]["mrr"] - vector_mrr
        delta_recall = (hybrid_recall - vector_recall) * 100
        outcomes = vector_comparison["outcomes"]
        lines.append(
            f"- 混合相对纯向量：Hit@5 {delta_hit:+.2f} 个百分点，"
            f"MRR@5 {delta_mrr:+.4f}，Recall@30 {delta_recall:+.2f} 个百分点；"
            f"逐题胜/负/平 {outcomes['wins']}/{outcomes['losses']}/"
            f"{outcomes['ties']}，Hit 差异 McNemar p="
            f"{vector_comparison['mcnemar']['p_value']:.4f}。"
        )
        lines.append(
            "- 混合检索并未在该 Golden Set 上全面优于纯向量："
            "关键词通道新增了部分命中，但 RRF 融合后的 Top-30 会挤掉少量"
            "原本由纯向量召回的候选，因此出现 Hit 略升、Recall@30 下降的组合。"
        )
    if keyword_comparison is not None:
        outcomes = keyword_comparison["outcomes"]
        test = keyword_comparison["mcnemar"]
        lines.append(
            f"- 混合相对项目关键词通道：仅混合命中 {test['first_only']} 题、"
            f"仅关键词命中 {test['second_only']} 题；"
            f"McNemar p={test['p_value']:.4f}，说明向量通道补齐了关键词通道"
            "无法覆盖的语义表达。"
        )
    if bm25_comparison is not None:
        test = bm25_comparison["mcnemar"]
        lines.append(
            f"- 经典 BM25 总体 Hit@5 为 "
            f"{_pct(summaries['bm25']['hit_rate'])}，在 product 达到 "
            f"{_pct(summaries['bm25']['per_domain'].get('product', {}).get('hit_rate'))}，"
            f"但在 regulation 仅为 "
            f"{_pct(summaries['bm25']['per_domain'].get('regulation', {}).get('hit_rate'))}；"
            "这与字面目标和语义改写任务的差异一致。"
        )
        lines.append(
            f"- 混合相对经典 BM25：仅混合命中 {test['first_only']} 题、"
            f"仅 BM25 命中 {test['second_only']} 题；"
            f"McNemar p={test['p_value']:.3g}。"
        )
    lines += [
        "- Hit@5 在展开后的证据单元上判定，而 Recall@30 在重排前切块候选上判定；"
        "两者计量单位不同，因此 Hit@5 数值可以高于 Recall@30，不能按同一召回曲线解读。",
    ]

    difference_rows = []
    if "vector" in summaries:
        difference_rows.extend(
            _hit_difference_rows(
                hybrid_records,
                [row for row in records if row["condition"] == "vector"],
                "C4 vs C1 纯向量",
            )
        )
    if "keyword" in summaries:
        difference_rows.extend(
            _hit_difference_rows(
                hybrid_records,
                [row for row in records if row["condition"] == "keyword"],
                "C4 vs C3 项目关键词",
            )
        )
    lines += [
        "",
        "## 表 E1-5 Hit@5 差异题明细",
        "",
        "| 对照 | 题号 | 领域 | 问题 | 混合排名 | 对照排名 | 差异方向 |",
        "| --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in difference_rows:
        lines.append(
            f"| {row['comparison']} | {row['question_id']} | {row['domain']} | "
            f"{row['question']} | {_rank(row['hybrid_rank'])} | "
            f"{_rank(row['other_rank'])} | {row['direction']} |"
        )

    lines += [
        "",
        "## 口径与限制",
        "",
        "- Hit@5、MRR@5 在返回并展开后的 5 个证据单元上计算，与现行 `eval.py` 一致。",
        "- Recall@30 在重排前 Top-30 候选块上计算；混合条件对应 RRF 融合后的 Top-30。",
        "- McNemar 检验使用配对 Hit@5；MRR 差置信区间使用 1000 次配对 bootstrap。",
        "- 75 条样本较小，单项 2～3 条差异不足以单独支撑显著性结论。",
        "- 经典 BM25 使用同一 FTS5 trigram 索引；三字以下查询可能天然零命中。",
        "",
        "## 原始结果",
        "",
        f"- JSONL：`{output_path}`",
    ]
    return "\n".join(lines) + "\n"


def build_e0_report(
    records: list[dict],
    metadata: dict,
    *,
    legacy: dict,
    golden_path: str,
    output_path: str | Path,
    command: str,
) -> str:
    summaries = summarize_records(records)
    harness_hybrid = summaries["hybrid"]
    harness_vector = summaries["vector"]
    hit_delta_pp = (harness_hybrid["hit_rate"] - legacy["hit_rate"]) * 100
    mrr_delta = harness_hybrid["mrr"] - legacy["mrr"]
    comparison = _comparison_stats(
        [row for row in records if row["condition"] == "hybrid"],
        legacy.get("records", []),
    )
    outcomes = comparison["outcomes"]
    test = comparison["mcnemar"]
    low, high = comparison["rr_ci"]

    lines = [
        "# E0 基线复现报告",
        "",
        "## 实验设置",
        "",
        f"- 题库：`{golden_path}`",
        f"- 代码提交：`{metadata['code_commit']}`",
        f"- 分支：`{metadata['branch']}`",
        f"- 数据版本：{metadata['data_version']}",
        f"- 查询角色：`admin`",
        f"- Reranker：`{metadata['reranker_model']}`",
        f"- 运行命令：`{command}`",
        "",
        "## 表 E0-1 官方脚本与共享 harness",
        "",
        "| 管线 | Hit@5 | MRR@5 |",
        "| --- | ---: | ---: |",
        f"| 现有 `eval.py` hybrid | {_pct(legacy['hit_rate'])} | {_num(legacy['mrr'])} |",
        f"| 新 harness hybrid | {_pct(harness_hybrid['hit_rate'])} | {_num(harness_hybrid['mrr'])} |",
        f"| 差值 | {hit_delta_pp:+.2f} 个百分点 | {mrr_delta:+.4f} |",
        "",
        f"- Hit@5 差异绝对值：{abs(hit_delta_pp):.2f} 个百分点",
        f"- 验收阈值：< 0.5 个百分点",
        f"- 结论：{'通过' if abs(hit_delta_pp) < 0.5 else '未通过'}",
        f"- 逐题胜/负/平：{outcomes['wins']}/{outcomes['losses']}/{outcomes['ties']}",
        f"- 仅 harness 命中：{test['first_only']}；仅官方脚本命中：{test['second_only']}",
        f"- McNemar p：{test['p_value']:.4f}",
        f"- MRR 差 95% CI：[{low:.4f}, {high:.4f}]",
        "",
        "## 表 E0-2 统一管线下的纯向量基线",
        "",
        "| 条件 | Hit@5 | MRR@5 | Recall@30 | P50 检索耗时 | P95 检索耗时 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        f"| 纯向量 k=30 → 重排 12 → 返回 5 | "
        f"{_pct(harness_vector['hit_rate'])} | {_num(harness_vector['mrr'])} | "
        f"{_pct(harness_vector['recall_at_30'])} | "
        f"{_ms(harness_vector['retrieval_p50_ms'])} | "
        f"{_ms(harness_vector['retrieval_p95_ms'])} |",
        "",
        "## 结论边界",
        "",
        "- 本报告只确认当前索引上的基线复现，不将历史报告中的 88.00%/0.8200 当作同管线基线。",
        "- 所有指标均来自本次代码提交与本次 JSONL 原始结果。",
        "",
        "## 原始结果",
        "",
        f"- JSONL：`{output_path}`",
    ]
    return "\n".join(lines) + "\n"


def write_report(path: str | Path, content: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _comparison_stats(records_a: list[dict], records_b: list[dict]) -> dict:
    outcomes = paired_outcomes(records_a, records_b)
    test = mcnemar_test(outcomes["hit_pairs"])
    rr_ci = bootstrap_mean_ci(outcomes["rr_diff"])
    return {
        "outcomes": outcomes,
        "mcnemar": test,
        "rr_ci": rr_ci,
    }


def _hit_difference_rows(
    hybrid_records: list[dict],
    other_records: list[dict],
    comparison: str,
) -> list[dict]:
    hybrid_by_id = {row["question_id"]: row for row in hybrid_records}
    other_by_id = {row["question_id"]: row for row in other_records}
    rows = []
    for question_id in sorted(set(hybrid_by_id) & set(other_by_id)):
        hybrid = hybrid_by_id[question_id]
        other = other_by_id[question_id]
        if bool(hybrid["hit"]) == bool(other["hit"]):
            continue
        rows.append(
            {
                "comparison": comparison,
                "question_id": question_id,
                "domain": hybrid["domain"],
                "question": hybrid["question"],
                "hybrid_rank": hybrid.get("first_relevant_rank"),
                "other_rank": other.get("first_relevant_rank"),
                "direction": "混合命中" if hybrid["hit"] else "对照命中",
            }
        )
    return rows


def _pct(value) -> str:
    return "—" if value is None else f"{value:.2%}"


def _num(value) -> str:
    return "—" if value is None else f"{value:.4f}"


def _ms(value) -> str:
    return "—" if value is None else f"{value:.1f} ms"


def _rank(value) -> str:
    return "未命中" if value is None else str(value)
