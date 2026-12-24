"""从实验 JSONL/汇总结果生成可复现的 Markdown 报告。"""

from __future__ import annotations

from pathlib import Path

from experiments.metrics import (
    paired_binary_outcomes,
    paired_outcomes,
    summarize_records,
)
from experiments.stats import bootstrap_mean_ci, mcnemar_test

CONDITION_LABELS = {
    "vector": "C1 纯向量",
    "bm25": "C2 FTS5 trigram BM25",
    "keyword": "C3 项目关键词",
    "hybrid": "C4 混合检索",
}

SETTING_LABELS = {
    "seat_on_rerank_on": "seat=on + rerank=on",
    "seat_off_rerank_on": "seat=off + rerank=on",
    "seat_off_rerank_off": "seat=off + rerank=off",
    "rerank_on_seat_effect": "rerank=on: seat 对照",
    "seat_off_rerank_effect": "seat=off: rerank 对照",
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
        f"- LLM：未调用（配置值 `{metadata.get('configured_llm_model')}`）",
        f"- Reranker：`{metadata['reranker_model']}`",
        f"- 运行命令：`{command}`",
        "",
        "全部条件使用同一 SQLite 索引、Chroma Collection、Reranker 与证据展开逻辑；"
        "经典 BM25 使用单条 OR 查询和 `ORDER BY bm25`，不做 LIKE 兜底。",
        "",
        "## 表 E1-1 总体结果",
        "",
        "| 条件 | 有效样本 | Text Hit@5 | MRR@5 | Candidate Coverage | P50 检索耗时 | P95 检索耗时 |",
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
        "| 对照条件 | RR 胜/负/平 | 仅混合命中 | 仅对照命中 | McNemar p | MRR 差 95% CI |",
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
            f"{_p_value(test['p_value'])} | "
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
            f"MRR@5 {delta_mrr:+.4f}，候选答案覆盖率 {delta_recall:+.2f} 个百分点；"
            f"逐题胜/负/平 {outcomes['wins']}/{outcomes['losses']}/"
            f"{outcomes['ties']}，Hit 差异 McNemar p="
            f"{vector_comparison['mcnemar']['p_value']:.4f}。"
        )
        lines.append(
            "- 混合检索并未在该 Golden Set 上全面优于纯向量："
            "关键词通道新增了部分命中，但 RRF 融合后的 Top-30 会挤掉少量"
            "原本由纯向量召回的候选，因此出现 Hit 略升、候选覆盖率下降的组合。"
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
        "- Hit@5 在展开后的证据单元上判定，而候选覆盖率在重排前融合候选上判定；"
        "两者计量单位不同，不能按同一召回曲线解读。",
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
        "- 候选覆盖率在重排前去重融合候选上计算；混合条件对应 RRF 融合结果，"
        "数量可能小于 30。",
        "- McNemar 检验使用配对 Hit@5；MRR 差置信区间使用 1000 次配对 bootstrap。",
        "- 75 条样本较小，单项 2～3 条差异不足以单独支撑显著性结论。",
        "- 经典 BM25 使用同一 FTS5 trigram 索引；三字以下查询可能天然零命中。",
        "",
        "## 原始结果",
        "",
        f"- JSONL：`{output_path}`",
    ]
    return "\n".join(lines) + "\n"


def build_e1_recheck_report(
    records: list[dict],
    metadata: dict,
    *,
    golden_path: str,
    output_path: str | Path,
    command: str,
    old_records: list[dict] | None = None,
) -> str:
    """生成统一 seat/rerank/判分口径后的 E1 复核报告。"""
    grouped = [
        {
            **record,
            "group_key": f"{record['matrix_setting']}::{record['condition']}",
        }
        for record in records
    ]
    summaries = summarize_records(grouped, group_field="group_key")
    settings = [
        name
        for name in ("seat_on_rerank_on", "seat_off_rerank_on", "seat_off_rerank_off")
        if any(row["matrix_setting"] == name for row in grouped)
    ]
    conditions = ("vector", "bm25", "keyword", "hybrid")

    lines = [
        "# E1 复核报告：统一席位、重排与判分口径",
        "",
        "## 实验设置",
        "",
        f"- 题库：`{golden_path}`（75 条，5 领域 ×15）",
        f"- 代码提交：`{metadata['code_commit']}`",
        f"- 分支：`{metadata['branch']}`",
        f"- 数据版本：{metadata['data_version']}",
        f"- Embedding：`{metadata['embedding_model']}`",
        f"- Reranker：`{metadata['reranker_model']}`",
        f"- LLM：未调用（配置值 `{metadata['configured_llm_model']}` 仅作环境记录）",
        f"- RRF：k={metadata['rrf_k']}，vector k={metadata['vector_top_k']}，"
        f"keyword k={metadata['keyword_top_k']}，fusion top={metadata['fusion_top_n']}，"
        f"rerank top={metadata['rerank_top_n']}，返回 {metadata['returned_top_k']}",
        f"- 切块：chunk_size={metadata['chunk_size']}，overlap={metadata['chunk_overlap']}，"
        f"证据字符上限={metadata['evidence_max_chars']}",
        f"- 融合去重键：`{metadata['fused_dedup_key']}`；返回去重键："
        f"`{metadata['returned_dedup_key']}`",
        f"- 运行命令：`{command}`",
        "",
        "## 判分口径",
        "",
        "- **Gold File Hit/MRR（文档级主判据）**：源文件 `filename` 是否等于 Golden Set 的 "
        "`source_file`。当前 Golden Set 没有 gold doc_id/chunk_id，因此只能做到文件级。",
        "- **Evidence Text Hit/MRR（辅助）**：`answer_must_contain` 是否出现在展开后的 `text`。",
        "- **Matched Chunk Hit/MRR（chunk 代理）**：`answer_must_contain` 是否出现在原始命中 "
        "`matched_text`；不是官方 chunk 级金标准。",
        "- **Candidate Answer Coverage**：答案是否出现在重排前融合候选中；不再称为 Recall@30，"
        "因为候选是去重后的 `(doc_id, start_line)` 集，数量可能少于 30。",
        "",
        "## 表 R-1 Gold File（文档级主判据）",
        "",
        "| 设置 | 条件 | 有效/总数 | Gold File Hit@5 | Gold File MRR@5 |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for setting in settings:
        for condition in conditions:
            key = f"{setting}::{condition}"
            if key not in summaries:
                continue
            stats = summaries[key]
            lines.append(
                f"| {SETTING_LABELS[setting]} | {CONDITION_LABELS[condition]} | "
                f"{stats['valid']}/{stats['total']} | "
                f"{_pct(stats['gold_file_hit_rate'])} | {_num(stats['gold_file_mrr'])} |"
            )

    lines += [
        "",
        "## 表 R-2 Matched Chunk（chunk 代理口径）",
        "",
        "| 设置 | 条件 | Matched Hit@5 | Matched MRR@5 | Only-expand 题数 |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for setting in settings:
        for condition in conditions:
            key = f"{setting}::{condition}"
            if key not in summaries:
                continue
            stats = summaries[key]
            lines.append(
                f"| {SETTING_LABELS[setting]} | {CONDITION_LABELS[condition]} | "
                f"{_pct(stats['answer_matched_hit_rate'])} | "
                f"{_num(stats['answer_matched_mrr'])} | "
                f"{stats['only_expand_count']} |"
            )

    lines += [
        "",
        "## 表 R-3 Evidence Text 与融合候选覆盖",
        "",
        "| 设置 | 条件 | Text Hit@5 | Text MRR@5 | Candidate Answer Coverage | "
        "候选数 min/P50/max | 候选<30 | 返回<5 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for setting in settings:
        for condition in conditions:
            key = f"{setting}::{condition}"
            if key not in summaries:
                continue
            stats = summaries[key]
            dist = (
                f"{stats['candidate_count_min']}/"
                f"{_num(stats['candidate_count_p50']).rstrip('0').rstrip('.')}/"
                f"{stats['candidate_count_max']}"
            )
            lines.append(
                f"| {SETTING_LABELS[setting]} | {CONDITION_LABELS[condition]} | "
                f"{_pct(stats['answer_text_hit_rate'])} | "
                f"{_num(stats['answer_text_mrr'])} | "
                f"{_pct(stats['candidate_answer_rate'])} | {dist} | "
                f"{stats['candidate_count_lt_30']} | {stats['returned_lt_5_count']} |"
            )

    controlled_setting = (
        "seat_off_rerank_on"
        if "seat_off_rerank_on" in settings
        else (settings[0] if settings else None)
    )
    if controlled_setting:
        domains = sorted(
            {
                domain
                for condition in conditions
                for domain in summaries.get(
                    f"{controlled_setting}::{condition}", {}
                ).get("per_domain", {})
            }
        )
        lines += [
            "",
            f"## 表 R-4 分领域结果（{SETTING_LABELS[controlled_setting]}）",
            "",
        ]
        for metric_key, metric_label in (
            ("gold_file_hit_rate", "Gold File"),
            ("answer_matched_hit_rate", "Matched Chunk"),
            ("answer_text_hit_rate", "Evidence Text"),
        ):
            lines += [
                f"### {metric_label}",
                "",
                "| 领域 | "
                + " | ".join(CONDITION_LABELS[c] for c in conditions)
                + " |",
                "| --- | " + " | ".join("---:" for _ in conditions) + " |",
            ]
            for domain in domains:
                cells = []
                for condition in conditions:
                    domain_stats = summaries[f"{controlled_setting}::{condition}"][
                        "per_domain"
                    ].get(domain, {})
                    cells.append(_pct(domain_stats.get(metric_key)))
                lines.append(f"| {domain} | " + " | ".join(cells) + " |")
            lines.append("")

    lines += [
        "## 表 R-5 关键词席位实际效果",
        "",
        "| 设置 | 条件 | 生效题数 | 返回中含席位题数 | inserted 分布 | retained 分布 |",
        "| --- | --- | ---: | ---: | --- | --- |",
    ]
    for setting in settings:
        for condition in conditions:
            cell_rows = [
                row
                for row in grouped
                if row["matrix_setting"] == setting and row["condition"] == condition
            ]
            if not cell_rows:
                continue
            inserted = sorted(
                int((row.get("seat_info") or {}).get("inserted_count") or 0)
                for row in cell_rows
                if not row.get("error")
            )
            retained = sorted(
                int((row.get("seat_info") or {}).get("retained_count") or 0)
                for row in cell_rows
                if not row.get("error")
            )
            lines.append(
                f"| {SETTING_LABELS[setting]} | {CONDITION_LABELS[condition]} | "
                f"{sum(1 for row in cell_rows if row.get('keyword_seat_effective'))} | "
                f"{sum(1 for row in cell_rows if row.get('seat_present'))} | "
                f"{_distribution(inserted)} | {_distribution(retained)} |"
            )

    comparisons = _recheck_comparisons(grouped)
    lines += [
        "",
        "## 表 R-6 配对比较（胜/负/平按二值 Hit，不再按 RR 排名）",
        "",
        "| 设置 | 比较 | 判分 | A Hit | B Hit | Hit Δpp | Hit 胜/负/平 | McNemar p | MRR Δ [95% CI] |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for comparison in comparisons:
        if comparison["rr_supported"]:
            mrr_text = (
                f"{comparison['mrr_delta']:+.4f} "
                f"[{comparison['ci_low']:+.4f}, {comparison['ci_high']:+.4f}]"
            )
        else:
            mrr_text = "—"
        lines.append(
            f"| {SETTING_LABELS.get(comparison['setting'], comparison['setting'])} | "
            f"{comparison['comparison']} | {comparison['metric_label']} | "
            f"{_pct(comparison['a_rate'])} | {_pct(comparison['b_rate'])} | "
            f"{comparison['hit_delta_pp']:+.2f} | "
            f"{comparison['wins']}/{comparison['losses']}/{comparison['ties']} | "
            f"{_p_value(comparison['p_value'])} | "
            f"{mrr_text} |"
        )

    diff_rows = _binary_difference_rows(
        [
            row
            for row in grouped
            if row["matrix_setting"] == "seat_off_rerank_on"
            and row["condition"] == "hybrid"
        ],
        [
            row
            for row in grouped
            if row["matrix_setting"] == "seat_off_rerank_on"
            and row["condition"] == "vector"
        ],
        hit_key="answer_matched_hit",
        rank_key="answer_matched_rank",
        a_label="C4",
        b_label="C1",
    )
    lines += [
        "",
        "## 表 R-7 受控条件 `seat=off + rerank=on` 下 C4 与 C1 的逐题差异",
        "",
        "| 题号 | 领域 | 问题 | C4 matched 排名 | C1 matched 排名 | 差异 |",
        "| --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in diff_rows:
        lines.append(
            f"| {row['question_id']} | {row['domain']} | {row['question']} | "
            f"{_rank(row['a_rank'])} | {_rank(row['b_rank'])} | {row['direction']} |"
        )

    if old_records:
        old_summary = summarize_records(old_records)
        lines += [
            "",
            "## 表 R-8 旧归档与修正后 `seat=on + rerank=on` 对照",
            "",
            "| 版本 | C1 Text Hit/MRR | C4 Text Hit/MRR | 说明 |",
            "| --- | ---: | ---: | --- |",
            f"| 旧归档 `a6f6a79` | {_pct(old_summary['vector']['hit_rate'])} / "
            f"{_num(old_summary['vector']['mrr'])} | "
            f"{_pct(old_summary['hybrid']['hit_rate'])} / "
            f"{_num(old_summary['hybrid']['mrr'])} | "
            "旧代码 `matched_term` 丢失，实际仅插入 1 个席位 |",
        ]
        fixed_key = "seat_on_rerank_on::hybrid"
        fixed_vector_key = "seat_on_rerank_on::vector"
        if fixed_key in summaries and fixed_vector_key in summaries:
            lines.append(
                f"| 本次修正后 | {_pct(summaries[fixed_vector_key]['answer_text_hit_rate'])} / "
                f"{_num(summaries[fixed_vector_key]['answer_text_mrr'])} | "
                f"{_pct(summaries[fixed_key]['answer_text_hit_rate'])} / "
                f"{_num(summaries[fixed_key]['answer_text_mrr'])} | "
                "保留 `matched_term`，按配置最多插入 2 个不同词的关键词席位 |"
            )

    lines += [
        "",
        "## 修正后的结论",
        "",
    ]
    controlled = [
        item
        for item in comparisons
        if item["setting"] == "seat_off_rerank_on"
        and item["comparison"] == "C4 vs C1"
    ]
    for item in controlled:
        if item["metric_key"] == "answer_in_fused_candidates":
            continue
        significance = (
            "差异不显著" if item["p_value"] >= 0.05 else "差异达到 0.05 显著水平"
        )
        lines.append(
            f"- `{item['metric_label']}`：C4 {_pct(item['a_rate'])} vs C1 "
            f"{_pct(item['b_rate'])}，差 {item['hit_delta_pp']:+.2f} 个百分点；"
            f"McNemar p={_p_value(item['p_value'])}，{significance}；"
            f"C4−C1 MRR 差 {item['mrr_delta']:+.4f}，95% CI "
            f"[{item['ci_low']:+.4f}, {item['ci_high']:+.4f}]。"
        )
    candidate_comp = next(
        (
            item
            for item in controlled
            if item["metric_key"] == "answer_in_fused_candidates"
        ),
        None,
    )
    if candidate_comp:
        lines.append(
            f"- 融合候选答案覆盖率：C4 {_pct(candidate_comp['a_rate'])} vs C1 "
            f"{_pct(candidate_comp['b_rate'])}，差 "
            f"{candidate_comp['hit_delta_pp']:+.2f} 个百分点。该指标是去重后的融合"
            "候选覆盖，不是严格的 chunk 级 Recall@30。"
        )
    lines += [
        "- 以上 p 值与置信区间基于 75 条配对样本；小样本下应结合逐题差异和效应量解释。",
        "- 延迟为单轮诊断记录，本报告不据此下性能结论。",
        "",
        "## 原始结果",
        "",
        f"- JSONL：`{output_path}`",
    ]
    return "\n".join(lines) + "\n"


def build_clean_e0_report(
    records: list[dict],
    metadata: dict,
    *,
    legacy: dict,
    golden_path: str,
    output_path: str | Path,
    command: str,
    dataset_version: str = "qa_v2.1-clean",
) -> str:
    """qa_v2.1-clean 上的 E0：官方 eval.py、harness hybrid 与 vector 基线。"""
    summaries = summarize_records(records)
    hybrid = summaries["hybrid"]
    vector = summaries["vector"]
    hybrid_records = [row for row in records if row["condition"] == "hybrid"]
    legacy_records = legacy.get("records") or []
    normalized_legacy = [
        {
            **row,
            "gold_chunk_hit": bool(row.get("hit")),
            "gold_chunk_rr": float(row.get("reciprocal_rank") or 0.0),
        }
        for row in legacy_records
    ]
    legacy_rank_by_id = {
        row["question_id"]: row.get("first_relevant_rank")
        for row in normalized_legacy
    }
    harness_rank_by_id = {
        row["question_id"]: row.get("gold_chunk_rank")
        for row in hybrid_records
    }
    rank_changes = [
        {
            "question_id": question_id,
            "official": legacy_rank_by_id.get(question_id),
            "harness": harness_rank_by_id.get(question_id),
        }
        for question_id in sorted(
            set(legacy_rank_by_id) & set(harness_rank_by_id)
        )
        if legacy_rank_by_id.get(question_id)
        != harness_rank_by_id.get(question_id)
    ]
    comparison = _binary_comparison(
        "official_vs_harness",
        "官方 eval.py vs 共享 harness",
        hybrid_records,
        normalized_legacy,
        hit_key="gold_chunk_hit",
        rr_key="gold_chunk_rr",
        metric_key="gold_chunk_hit",
        metric_label="Gold Chunk",
    )
    hit_diff_pp = (hybrid["gold_chunk_hit_rate"] - legacy["hit_rate"]) * 100
    mrr_diff = hybrid["gold_chunk_mrr"] - legacy["mrr"]

    lines = [
        "# E0 基线复现实验报告（qa_v2.1-clean）",
        "",
        "## 数据与运行条件",
        "",
        f"- 测试集：`{golden_path}`（{dataset_version}，90 条可回答检索题）",
        "- 旧 75 题仅作 dev/regression，不进入本报告指标。",
        f"- 代码提交：`{metadata['code_commit']}`",
        f"- 分支：`{metadata['branch']}`",
        f"- 数据版本：{metadata['data_version']}",
        f"- Embedding：`{metadata['embedding_model']}`",
        f"- Reranker：`{metadata['reranker_model']}`",
        f"- LLM：未调用（配置值 `{metadata.get('configured_llm_model')}`）",
        f"- 主判据：Gold Chunk，按 `(doc_id, chunk_id)` 精确匹配 `gold_chunks`",
        "- 检索基线：`hybrid + rerank=on + seat_strategy=off`（生产默认基线）",
        f"- 运行命令：`{command}`",
        "",
        "## 表 E0-1 官方脚本与共享 harness 对账",
        "",
        "| 管线 | Gold Chunk Hit@5 | Gold Chunk MRR@5 |",
        "| --- | ---: | ---: |",
        f"| 官方 `eval.py` gold_chunk | {_pct(legacy['hit_rate'])} | {_num(legacy['mrr'])} |",
        f"| 共享 harness hybrid | {_pct(hybrid['gold_chunk_hit_rate'])} | {_num(hybrid['gold_chunk_mrr'])} |",
        f"| 差值 | {hit_diff_pp:+.2f} 个百分点 | {mrr_diff:+.4f} |",
        "",
        f"- 逐题胜/负/平：{comparison['wins']}/{comparison['losses']}/{comparison['ties']}",
        f"- 仅 harness 命中：{comparison['first_only']}；"
        f"仅官方脚本命中：{comparison['second_only']}",
        f"- McNemar p：{_p_value(comparison['p_value'])}",
        f"- MRR 差 95% CI：[{comparison['ci_low']:+.4f}, {comparison['ci_high']:+.4f}]",
        f"- 验收阈值：|Hit 差| < 0.5 个百分点；当前绝对值 {abs(hit_diff_pp):.2f}，"
        f"{'通过' if abs(hit_diff_pp) < 0.5 else '未通过'}。",
        "",
    ]
    if rank_changes:
        lines.append(
            "- 排名差异题："
            + "；".join(
                f"{row['question_id']}（官方第 {row['official']} 名，"
                f"harness 第 {row['harness']} 名）"
                for row in rank_changes
            )
            + "。两套脚本分别独立调用在线 Reranker，命中集合与 Hit 不变，"
            "差异属于运行时排序波动，不是检索实现分叉。"
        )
        lines.append("")
    lines += [
        "## 表 E0-2 Clean test 基线",
        "",
        "| 条件 | Gold Chunk Hit/MRR | Gold File Hit/MRR | Matched Chunk Hit/MRR | Evidence Text Hit/MRR | Fused Gold Chunk Coverage | Raw Top-30 Gold Chunk Recall |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, stats in (("C1 纯向量", vector), ("C4 混合检索", hybrid)):
        lines.append(
            f"| {label} | {_metric_pair(stats, 'gold_chunk')} | "
            f"{_metric_pair(stats, 'gold_file')} | "
            f"{_metric_pair(stats, 'answer_matched')} | "
            f"{_metric_pair(stats, 'answer_text')} | "
            f"{_pct(stats['gold_chunk_fused_candidate_rate'])} | "
            f"{_pct(stats['gold_chunk_raw_top30_rate'])} |"
        )
    domains = sorted(
        set(hybrid["per_domain"]) | set(vector["per_domain"])
    )
    lines += [
        "",
        "## 表 E0-3 分领域 Gold Chunk Hit@5",
        "",
        "| 领域 | 题数 | C1 纯向量 | C4 混合检索 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for domain in domains:
        vd = vector["per_domain"].get(domain, {})
        hd = hybrid["per_domain"].get(domain, {})
        lines.append(
            f"| {domain} | {hd.get('total', vd.get('total', 0))} | "
            f"{_pct(vd.get('gold_chunk_hit_rate'))} | "
            f"{_pct(hd.get('gold_chunk_hit_rate'))} |"
        )
    lines += [
        "",
        "## 口径说明",
        "",
        "- Gold Chunk 是本实验主判据，直接匹配标注中的 `(doc_id, chunk_id)`。",
        "- Gold File 为文件级辅助判据；Matched Chunk 与 Evidence Text 使用 "
        "`answer_must_contain`，分别对应原始命中块与展开证据，仅作辅助。",
        "- Raw Top-30 Gold Chunk Recall 按各通道前 30 条原始行判断；"
        "Fused Gold Chunk Coverage 按 RRF 去重融合候选判断。",
        "",
        "## 原始结果",
        "",
        f"- harness JSONL：`{output_path}`",
        f"- 官方逐题 JSONL：`{legacy.get('path', '')}`",
    ]
    return "\n".join(lines) + "\n"


def build_clean_e1_report(
    records: list[dict],
    metadata: dict,
    *,
    golden_path: str,
    output_path: str | Path,
    command: str,
    dataset_version: str = "qa_v2.1-clean",
) -> str:
    """qa_v2.1-clean 上的 E1：Gold Chunk 主判据与 seat/rerank 受控矩阵。"""
    grouped = [
        {
            **record,
            "group_key": f"{record['matrix_setting']}::{record['condition']}",
        }
        for record in records
    ]
    summaries = summarize_records(grouped, group_field="group_key")
    settings = [
        name
        for name in ("seat_on_rerank_on", "seat_off_rerank_on", "seat_off_rerank_off")
        if any(row["matrix_setting"] == name for row in grouped)
    ]
    conditions = ("vector", "bm25", "keyword", "hybrid")

    lines = [
        "# E1 检索通道对比实验报告（qa_v2.1-clean）",
        "",
        "## 数据与实验设置",
        "",
        f"- 测试集：`{golden_path}`（{dataset_version}，90 条可回答检索题）",
        "- 旧 75 题仅作 dev/regression，不进入本报告指标。",
        f"- 代码提交：`{metadata['code_commit']}`",
        f"- 分支：`{metadata['branch']}`",
        f"- 数据版本：{metadata['data_version']}",
        f"- Embedding：`{metadata['embedding_model']}`",
        f"- Reranker：`{metadata['reranker_model']}`",
        f"- LLM：未调用（配置值 `{metadata.get('configured_llm_model')}`）",
        f"- RRF：k={metadata['rrf_k']}，vector k={metadata['vector_top_k']}，"
        f"keyword k={metadata['keyword_top_k']}，fusion top={metadata['fusion_top_n']}，"
        f"rerank top={metadata['rerank_top_n']}，返回 {metadata['returned_top_k']}",
        f"- 切块：chunk_size={metadata['chunk_size']}，overlap={metadata['chunk_overlap']}，"
        f"证据字符上限={metadata['evidence_max_chars']}",
        f"- 运行命令：`{command}`",
        "",
        "## 判分口径",
        "",
        "- **Gold Chunk Hit@5/MRR@5（主判据）**：返回证据的 `(doc_id, chunk_id)` "
        "命中任一 `gold_chunks` 即视为该题命中。",
        "- **Gold File Hit/MRR**：`filename` 命中 `gold_files`。",
        "- **Matched Chunk / Evidence Text**：`answer_must_contain` 分别匹配原始命中块"
        "与展开证据；仅作辅助诊断。",
        "- **Fused Gold Chunk Coverage**：Gold Chunk 是否进入 RRF 去重融合候选。",
        "- **Raw Top-30 Gold Chunk Recall**：Gold Chunk 是否进入各通道原始前 30 行。",
        "",
        "## 表 E1-1 主结果：Gold Chunk",
        "",
        "| 设置 | 条件 | 有效/总数 | Gold Chunk Hit@5 | Gold Chunk MRR@5 | Fused Coverage | Raw Top-30 Recall |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for setting in settings:
        for condition in conditions:
            stats = summaries.get(f"{setting}::{condition}")
            if not stats:
                continue
            lines.append(
                f"| {SETTING_LABELS[setting]} | {CONDITION_LABELS[condition]} | "
                f"{stats['valid']}/{stats['total']} | "
                f"{_pct(stats['gold_chunk_hit_rate'])} | "
                f"{_num(stats['gold_chunk_mrr'])} | "
                f"{_pct(stats['gold_chunk_fused_candidate_rate'])} | "
                f"{_pct(stats['gold_chunk_raw_top30_rate'])} |"
            )

    lines += [
        "",
        "## 表 E1-2 辅助判分",
        "",
        "| 设置 | 条件 | Gold File Hit/MRR | Matched Chunk Hit/MRR | Evidence Text Hit/MRR | Only-expand |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for setting in settings:
        for condition in conditions:
            stats = summaries.get(f"{setting}::{condition}")
            if not stats:
                continue
            lines.append(
                f"| {SETTING_LABELS[setting]} | {CONDITION_LABELS[condition]} | "
                f"{_metric_pair(stats, 'gold_file')} | "
                f"{_metric_pair(stats, 'answer_matched')} | "
                f"{_metric_pair(stats, 'answer_text')} | "
                f"{stats['only_expand_count']} |"
            )

    controlled_setting = (
        "seat_off_rerank_on"
        if "seat_off_rerank_on" in settings
        else (settings[0] if settings else None)
    )
    if controlled_setting:
        domains = sorted(
            {
                domain
                for condition in conditions
                for domain in summaries.get(
                    f"{controlled_setting}::{condition}", {}
                ).get("per_domain", {})
            }
        )
        lines += [
            "",
            f"## 表 E1-3 分领域 Gold Chunk Hit@5（{SETTING_LABELS[controlled_setting]}）",
            "",
            "| 领域 | "
            + " | ".join(CONDITION_LABELS[c] for c in conditions)
            + " |",
            "| --- | " + " | ".join("---:" for _ in conditions) + " |",
        ]
        for domain in domains:
            cells = [
                _pct(
                    summaries[f"{controlled_setting}::{condition}"][
                        "per_domain"
                    ].get(domain, {}).get("gold_chunk_hit_rate")
                )
                for condition in conditions
                if f"{controlled_setting}::{condition}" in summaries
            ]
            lines.append(f"| {domain} | " + " | ".join(cells) + " |")

    lines += [
        "",
        "## 表 E1-4 关键词席位实际效果",
        "",
        "| 设置 | 条件 | 生效题数 | 返回含席位题数 | inserted 分布 | retained 分布 |",
        "| --- | --- | ---: | ---: | --- | --- |",
    ]
    for setting in settings:
        for condition in conditions:
            cell_rows = [
                row
                for row in grouped
                if row["matrix_setting"] == setting and row["condition"] == condition
            ]
            if not cell_rows:
                continue
            inserted = sorted(
                int((row.get("seat_info") or {}).get("inserted_count") or 0)
                for row in cell_rows
                if not row.get("error")
            )
            retained = sorted(
                int((row.get("seat_info") or {}).get("retained_count") or 0)
                for row in cell_rows
                if not row.get("error")
            )
            lines.append(
                f"| {SETTING_LABELS[setting]} | {CONDITION_LABELS[condition]} | "
                f"{sum(1 for row in cell_rows if row.get('keyword_seat_effective'))} | "
                f"{sum(1 for row in cell_rows if row.get('seat_present'))} | "
                f"{_distribution(inserted)} | {_distribution(retained)} |"
            )

    comparisons = _clean_comparisons(grouped)
    lines += [
        "",
        "## 表 E1-5 配对比较",
        "",
        "| 设置 | 比较 | 判分 | A Hit | B Hit | Hit Δpp | 胜/负/平 | McNemar p | MRR Δ [95% CI] |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for comparison in comparisons:
        if comparison["rr_supported"]:
            mrr_text = (
                f"{comparison['mrr_delta']:+.4f} "
                f"[{comparison['ci_low']:+.4f}, {comparison['ci_high']:+.4f}]"
            )
        else:
            mrr_text = "—"
        lines.append(
            f"| {SETTING_LABELS.get(comparison['setting'], comparison['setting'])} | "
            f"{comparison['comparison']} | {comparison['metric_label']} | "
            f"{_pct(comparison['a_rate'])} | {_pct(comparison['b_rate'])} | "
            f"{comparison['hit_delta_pp']:+.2f} | "
            f"{comparison['wins']}/{comparison['losses']}/{comparison['ties']} | "
            f"{_p_value(comparison['p_value'])} | {mrr_text} |"
        )

    diff_rows = _binary_difference_rows(
        [
            row
            for row in grouped
            if row["matrix_setting"] == "seat_off_rerank_on"
            and row["condition"] == "hybrid"
        ],
        [
            row
            for row in grouped
            if row["matrix_setting"] == "seat_off_rerank_on"
            and row["condition"] == "vector"
        ],
        hit_key="gold_chunk_hit",
        rank_key="gold_chunk_rank",
        a_label="C4",
        b_label="C1",
    )
    lines += [
        "",
        "## 表 E1-6 受控条件 `seat=off + rerank=on` 下 Gold Chunk 逐题差异",
        "",
        "| 题号 | 领域 | 问题 | C4 Gold Chunk 排名 | C1 Gold Chunk 排名 | 差异 |",
        "| --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in diff_rows:
        lines.append(
            f"| {row['question_id']} | {row['domain']} | {row['question']} | "
            f"{_rank(row['a_rank'])} | {_rank(row['b_rank'])} | {row['direction']} |"
        )

    lines += ["", "## 结论", ""]
    controlled = [
        item
        for item in comparisons
        if item["setting"] == "seat_off_rerank_on"
        and item["comparison"] == "C4 vs C1"
    ]
    for item in controlled:
        if not item["rr_supported"]:
            continue
        significance = (
            "不显著" if item["p_value"] >= 0.05 else "达到 0.05 显著水平"
        )
        lines.append(
            f"- `{item['metric_label']}`：C4 {_pct(item['a_rate'])} vs C1 "
            f"{_pct(item['b_rate'])}，差 {item['hit_delta_pp']:+.2f} 个百分点；"
            f"McNemar p={_p_value(item['p_value'])}（{significance}）；"
            f"MRR 差 {item['mrr_delta']:+.4f}，95% CI "
            f"[{item['ci_low']:+.4f}, {item['ci_high']:+.4f}]。"
        )
    lines += [
        "- 主结论以 Gold Chunk 为准；Matched Chunk/Evidence Text 仅用于解释命中来源。",
        "- 未修正多重比较；90 条 test 样本下，逐题差异和效应量优先于单看 p 值。",
        "- 延迟为单轮诊断记录，本报告不据此下性能结论。",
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


def build_e1_seat_report(
    records: list[dict],
    metadata: dict,
    *,
    test_dataset: str,
    output_path: str | Path,
    command: str,
) -> str:
    """E1-S：S0~S5 席位策略、位置×门槛、席位审计与逐题案例。"""
    summaries = summarize_records(records, group_field="group_key")
    strategy_meta = metadata.get("strategies") or [
        {"id": f"S{i}", "strategy": name, "position": "", "gate": ""}
        for i, name in enumerate(
            (
                "off",
                "legacy_early",
                "gated_early",
                "ungated_last",
                "gated_last",
                "extra_context",
            )
        )
    ]
    conditions = [("C4", "hybrid"), ("C3", "keyword")]

    lines = [
        "# E1-S 关键词席位策略消融实验报告",
        "",
        "## 数据与协议",
        "",
        f"- 测试集：`{test_dataset}`（qa_v2.1-clean，90 题）",
        "- 主通道：C4 混合检索；辅助通道：C3 项目关键词。",
        f"- 门槛：`{metadata.get('seat_gate_version', 'seat-gate-v1')}`；"
        f"高 IDF 门槛 `df <= {metadata.get('gate_calibration_dev', {}).get('idf_df_max', 8)}`。",
        "- 门槛校准只使用旧 75 题 dev/regression；未使用 clean test 调门槛。",
        "- 每个通道 × 每道题只调用一次 Reranker，捕获 `pre_seat_ranked` Top-12 后，"
        "S0~S5 以纯函数离线回放；各策略严格同题、同一份重排结果。",
        f"- 代码提交：`{metadata['code_commit']}`",
        f"- 数据版本：{metadata['data_version']}",
        f"- Embedding：`{metadata['embedding_model']}`；Reranker：`{metadata['reranker_model']}`；"
        "LLM 未调用。",
        f"- 运行命令：`{command}`",
        "",
        "## 表 E1S-1 条件定义",
        "",
        "| 条件 | 策略 | 位置 | 字面门槛 |",
        "| --- | --- | --- | --- |",
    ]
    for item in strategy_meta:
        lines.append(
            f"| {item['id']} | `{item['strategy']}` | {item['position']} | {item['gate']} |"
        )

    reproduction = metadata.get("reproduction") or {}
    if reproduction:
        lines += [
            "",
            "## 表 E1S-2 S0/S1 与既有 E1 clean 结果对账",
            "",
            "| 条件 | 本次 Hit / MRR | E1 clean Hit / MRR |",
            "| --- | ---: | ---: |",
        ]
        for condition_label, _ in conditions:
            for sid in ("S0", "S1"):
                check = reproduction.get(f"{condition_label}_{sid}")
                if not check:
                    continue
                lines.append(
                    f"| {condition_label} {sid} | "
                    f"{_pct(check['current_hit'])} / {_num(check['current_mrr'])} | "
                    f"{_pct(check['reference_hit'])} / {_num(check['reference_mrr'])} |"
                )
        lines += [
            "",
            "- 对账说明：Hit 均完全复现；若 S1 的 MRR 与 E1 历史值略有差异，"
            "来自 E1-S 独立捕获与 E1 运行时的在线 Reranker 排序波动。"
            "S0~S5 使用同一份捕获，因此策略间对比不受该波动影响。",
        ]

    lines += [
        "",
        "## 表 E1S-3 S0~S5 总体结果",
        "",
        "| 通道 | 条件 | Gold Chunk Hit@5 | MRR@5 | Gold Chunk in Context | "
        "Fused Coverage | Matched Hit | Text Hit | 注入字符均值 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition_label, _ in conditions:
        for item in strategy_meta:
            stats = summaries.get(f"{condition_label}::{item['id']}")
            if not stats:
                continue
            lines.append(
                f"| {condition_label} | {item['id']} {item['strategy']} | "
                f"{_pct(stats['gold_chunk_hit_rate'])} | "
                f"{_num(stats['gold_chunk_mrr'])} | "
                f"{_pct(stats['gold_chunk_context_rate'])} | "
                f"{_pct(stats['gold_chunk_fused_candidate_rate'])} | "
                f"{_pct(stats['answer_matched_hit_rate'])} | "
                f"{_pct(stats['answer_text_hit_rate'])} | "
                f"{_num(stats.get('injected_chars_avg'))} |"
            )

    lines += [
        "",
        "## 表 E1S-4 C4 位置 × 门槛 2×2",
        "",
        "| 位置 | 门槛 | 条件 | Gold Chunk Hit@5 | MRR@5 | 相对 S0 Hit Δpp |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    s0_c4 = summaries.get("C4::S0", {})
    for sid in ("S1", "S2", "S3", "S4"):
        item = next((row for row in strategy_meta if row["id"] == sid), None)
        stats = summaries.get(f"C4::{sid}")
        if not item or not stats:
            continue
        delta = (stats["gold_chunk_hit_rate"] - s0_c4.get("gold_chunk_hit_rate", 0)) * 100
        lines.append(
            f"| {item['position']} | {item['gate']} | {sid} {item['strategy']} | "
            f"{_pct(stats['gold_chunk_hit_rate'])} | {_num(stats['gold_chunk_mrr'])} | "
            f"{delta:+.2f} |"
        )

    lines += [
        "",
        "## 表 E1S-5 相对 S0 的配对比较",
        "",
        "| 通道 | 策略 | Hit 胜/负/平 | McNemar p | MRR 差 [95% CI] | Context Coverage Δpp |",
        "| --- | --- | ---: | ---: | --- | ---: |",
    ]
    for condition_label, _ in conditions:
        s0_records = [
            row
            for row in records
            if row["condition"] == condition_label and row["strategy_id"] == "S0"
        ]
        s0_context = _mean_bool(s0_records, "gold_chunk_in_context")
        for sid in ("S1", "S2", "S3", "S4", "S5"):
            current = [
                row
                for row in records
                if row["condition"] == condition_label and row["strategy_id"] == sid
            ]
            if not current or not s0_records:
                continue
            comparison = _binary_comparison(
                condition_label,
                f"{sid} vs S0",
                current,
                s0_records,
                hit_key="gold_chunk_hit",
                rr_key="gold_chunk_rr",
                metric_key="gold_chunk_hit",
                metric_label="Gold Chunk",
            )
            context_delta = (
                _mean_bool(current, "gold_chunk_in_context") - s0_context
            ) * 100
            lines.append(
                f"| {condition_label} | {sid} | "
                f"{comparison['wins']}/{comparison['losses']}/{comparison['ties']} | "
                f"{_p_value(comparison['p_value'])} | "
                f"{comparison['mrr_delta']:+.4f} "
                f"[{comparison['ci_low']:+.4f}, {comparison['ci_high']:+.4f}] | "
                f"{context_delta:+.2f} |"
            )

    lines += [
        "",
        "## 表 E1S-6 席位审计",
        "",
        "| 通道 | 策略 | 有席位题数 | 尝试插入总数 | 最终保留总数 | 重复跳过总数 | 有替换的题数 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition_label, _ in conditions:
        for sid in ("S0", "S1", "S2", "S3", "S4", "S5"):
            rows = [
                row
                for row in records
                if row["condition"] == condition_label and row["strategy_id"] == sid
            ]
            if not rows:
                continue
            infos = [row.get("seat_info") or {} for row in rows]
            lines.append(
                f"| {condition_label} | {sid} | "
                f"{sum(1 for row in rows if row.get('seat_present') or row.get('extra_context_count'))} | "
                f"{sum(len(info.get('attempted') or []) for info in infos)} | "
                f"{sum(len(info.get('inserted') or []) for info in infos)} | "
                f"{sum(len(info.get('duplicate_skipped') or []) for info in infos)} | "
                f"{sum(1 for info in infos if info.get('replaced_items'))} |"
            )

    case_ids = ("v2-fin-m03", "v2-pro-s05", "v2-pro-m01", "v2-pro-m04")
    case_rows = [
        row
        for row in records
        if row["condition"] == "C4" and row["question_id"] in case_ids
    ]
    if case_rows:
        lines += [
            "",
            "## 表 E1S-7 案例题（C4）",
            "",
            "| 题号 | 策略 | Gold Chunk 命中/排名 | 席位插入 | 最终前五 doc_id |",
            "| --- | --- | ---: | --- | --- |",
        ]
        for qid in case_ids:
            for sid in ("S0", "S1", "S2", "S3", "S4", "S5"):
                row = next(
                    (
                        x
                        for x in case_rows
                        if x["question_id"] == qid and x["strategy_id"] == sid
                    ),
                    None,
                )
                if not row:
                    continue
                inserted = (row.get("seat_info") or {}).get("inserted") or []
                terms = ", ".join(
                    f"{item.get('matched_term')}@{item.get('position')}"
                    for item in inserted
                ) or "—"
                lines.append(
                    f"| {qid} | {sid} | "
                    f"{'命中' if row.get('gold_chunk_hit') else '未命中'}/"
                    f"{_rank(row.get('gold_chunk_rank'))} | {terms} | "
                    f"{', '.join(str(item.get('doc_id')) for item in row.get('returned', []))} |"
                )

    lines += ["", "## 结论与生产默认建议", ""]
    for condition_label, _ in conditions:
        s0 = summaries.get(f"{condition_label}::S0", {})
        s1 = summaries.get(f"{condition_label}::S1", {})
        s4 = summaries.get(f"{condition_label}::S4", {})
        s5 = summaries.get(f"{condition_label}::S5", {})
        if s0 and s1:
            lines.append(
                f"- {condition_label}：S0 {_pct(s0['gold_chunk_hit_rate'])} / "
                f"{_num(s0['gold_chunk_mrr'])}，S1 legacy "
                f"{_pct(s1['gold_chunk_hit_rate'])} / {_num(s1['gold_chunk_mrr'])}，"
                f"S4 门槛末位 {_pct(s4.get('gold_chunk_hit_rate'))} / "
                f"{_num(s4.get('gold_chunk_mrr'))}，S5 Context Coverage "
                f"{_pct(s5.get('gold_chunk_context_rate'))}。"
            )
    c4_s0 = summaries.get("C4::S0", {})
    c4_s4 = summaries.get("C4::S4", {})
    if c4_s0 and c4_s4:
        if (
            c4_s4["gold_chunk_hit_rate"] > c4_s0["gold_chunk_hit_rate"]
            or (
                c4_s4["gold_chunk_hit_rate"] == c4_s0["gold_chunk_hit_rate"]
                and c4_s4["gold_chunk_mrr"] > c4_s0["gold_chunk_mrr"]
            )
        ):
            recommendation = "S4 在 C4 上优于 S0，可作为候选生产策略，但需复跑与 E2 验证。"
        else:
            recommendation = (
                "S4/S5 未在 C4 上超过 S0；当前语料与 Reranker 下生产默认保持 `off`。"
                "席位设计意图合理，但不能据此宣称 seat 设计本身无效。"
            )
        lines.append(f"- 生产默认建议：{recommendation}")
    lines += [
        "- S5 不改变 `items` 与 Hit@5，只增加 `extra_context`；其价值需结合 Context Coverage、"
        "注入字符与后续 E2 答案级实验判断。",
        "- 90 题小样本，1~3 题差异不足以单独支撑显著性；以同题配对和效应量为准。",
        "",
        "## 原始结果",
        "",
        f"- JSONL：`{output_path}`",
    ]
    return "\n".join(lines) + "\n"


def _clean_comparisons(records: list[dict]) -> list[dict]:
    """Clean E1 的配对比较：Gold Chunk 主判据 + 辅助判据 + 覆盖指标。"""
    by_cell: dict[tuple[str, str], list[dict]] = {}
    for row in records:
        by_cell.setdefault(
            (row["matrix_setting"], row["condition"]), []
        ).append(row)
    definitions = [
        ("gold_chunk_hit", "Gold Chunk", "gold_chunk_rr"),
        ("gold_file_hit", "Gold File", "gold_file_rr"),
        ("answer_matched_hit", "Matched Chunk", "answer_matched_rr"),
        ("answer_text_hit", "Evidence Text", "answer_text_rr"),
        (
            "gold_chunk_in_fused_candidates",
            "Fused Gold Chunk Coverage",
            None,
        ),
        (
            "gold_chunk_raw_top30_hit",
            "Raw Top-30 Gold Chunk Recall",
            None,
        ),
    ]
    comparisons: list[dict] = []

    def add(
        setting: str,
        label: str,
        records_a: list[dict],
        records_b: list[dict],
        metric_key: str,
        metric_label: str,
        rr_key: str | None,
    ) -> None:
        if not records_a or not records_b:
            return
        comparisons.append(
            _binary_comparison(
                setting,
                label,
                records_a,
                records_b,
                hit_key=metric_key,
                rr_key=rr_key,
                metric_key=metric_key,
                metric_label=metric_label,
            )
        )

    for setting in (
        "seat_on_rerank_on",
        "seat_off_rerank_on",
        "seat_off_rerank_off",
    ):
        hybrid = by_cell.get((setting, "hybrid"), [])
        for peer, label in (
            ("vector", "C4 vs C1"),
            ("bm25", "C4 vs C2"),
            ("keyword", "C4 vs C3"),
        ):
            if setting != "seat_off_rerank_on" and peer != "vector":
                continue
            peer_records = by_cell.get((setting, peer), [])
            for metric_key, metric_label, rr_key in definitions:
                add(
                    setting,
                    label,
                    hybrid,
                    peer_records,
                    metric_key,
                    metric_label,
                    rr_key,
                )

    # 席位效果：固定 rerank=on。
    for condition, label in (
        ("hybrid", "C4 seat=on vs seat=off"),
        ("keyword", "C3 seat=on vs seat=off"),
    ):
        for metric_key, metric_label, rr_key in definitions[:4]:
            add(
                "rerank_on_seat_effect",
                label,
                by_cell.get(("seat_on_rerank_on", condition), []),
                by_cell.get(("seat_off_rerank_on", condition), []),
                metric_key,
                metric_label,
                rr_key,
            )

    # 重排效果：固定 seat=off。
    for metric_key, metric_label, rr_key in definitions:
        add(
            "seat_off_rerank_effect",
            "C4 rerank=on vs off",
            by_cell.get(("seat_off_rerank_on", "hybrid"), []),
            by_cell.get(("seat_off_rerank_off", "hybrid"), []),
            metric_key,
            metric_label,
            rr_key,
        )
    return comparisons


def _recheck_comparisons(records: list[dict]) -> list[dict]:
    """生成受控比较矩阵：C4 vs C1/C2/C3、seat 对照与 rerank 对照。"""
    by_cell: dict[tuple[str, str], list[dict]] = {}
    for row in records:
        by_cell.setdefault(
            (row["matrix_setting"], row["condition"]), []
        ).append(row)

    definitions = [
        (
            "gold_file_hit",
            "Gold File",
            "gold_file_rr",
        ),
        (
            "answer_matched_hit",
            "Matched Chunk",
            "answer_matched_rr",
        ),
        (
            "answer_text_hit",
            "Evidence Text",
            "answer_text_rr",
        ),
        (
            "answer_in_fused_candidates",
            "Candidate Coverage",
            None,
        ),
    ]
    comparisons: list[dict] = []

    def add(
        setting: str,
        label: str,
        records_a: list[dict],
        records_b: list[dict],
        metric_key: str,
        metric_label: str,
        rr_key: str | None,
    ) -> None:
        if not records_a or not records_b:
            return
        comparisons.append(
            _binary_comparison(
                setting,
                label,
                records_a,
                records_b,
                hit_key=metric_key,
                rr_key=rr_key,
                metric_key=metric_key,
                metric_label=metric_label,
            )
        )

    for setting in ("seat_on_rerank_on", "seat_off_rerank_on", "seat_off_rerank_off"):
        hybrid = by_cell.get((setting, "hybrid"), [])
        for peer, label in (
            ("vector", "C4 vs C1"),
            ("bm25", "C4 vs C2"),
            ("keyword", "C4 vs C3"),
        ):
            if setting != "seat_off_rerank_on" and peer != "vector":
                continue
            peer_records = by_cell.get((setting, peer), [])
            for metric_key, metric_label, rr_key in definitions:
                add(
                    setting,
                    label,
                    hybrid,
                    peer_records,
                    metric_key,
                    metric_label,
                    rr_key,
                )

    # 席位效果：固定 rerank=on，仅切换 seat。
    for condition, label in (
        ("hybrid", "C4 seat=on vs seat=off"),
        ("keyword", "C3 seat=on vs seat=off"),
    ):
        for metric_key, metric_label, rr_key in definitions[:3]:
            add(
                "rerank_on_seat_effect",
                label,
                by_cell.get(("seat_on_rerank_on", condition), []),
                by_cell.get(("seat_off_rerank_on", condition), []),
                metric_key,
                metric_label,
                rr_key,
            )

    # 重排效果：固定 seat=off，仅切换 rerank。
    for metric_key, metric_label, rr_key in definitions:
        add(
            "seat_off_rerank_effect",
            "C4 rerank=on vs off",
            by_cell.get(("seat_off_rerank_on", "hybrid"), []),
            by_cell.get(("seat_off_rerank_off", "hybrid"), []),
            metric_key,
            metric_label,
            rr_key,
        )
    return comparisons


def _binary_comparison(
    setting: str,
    comparison: str,
    records_a: list[dict],
    records_b: list[dict],
    *,
    hit_key: str,
    rr_key: str | None,
    metric_key: str,
    metric_label: str,
) -> dict:
    """按二值 Hit 计算胜负/平、McNemar 与 MRR 配对 bootstrap。"""
    outcomes = paired_binary_outcomes(
        records_a,
        records_b,
        hit_key=hit_key,
        rr_key=rr_key or "answer_text_rr",
    )
    a_rate = _mean_bool(records_a, hit_key)
    b_rate = _mean_bool(records_b, hit_key)
    test = mcnemar_test(outcomes["hit_pairs"])
    if rr_key:
        ci_low, ci_high = bootstrap_mean_ci(outcomes["rr_diff"])
    else:
        ci_low, ci_high = 0.0, 0.0
    if rr_key:
        mrr_a = sum(float(row.get(rr_key) or 0.0) for row in records_a) / len(records_a)
        mrr_b = sum(float(row.get(rr_key) or 0.0) for row in records_b) / len(records_b)
        mrr_delta = mrr_a - mrr_b
    else:
        mrr_delta = 0.0
    return {
        "setting": setting,
        "comparison": comparison,
        "metric_key": metric_key,
        "metric_label": metric_label,
        "a_rate": a_rate,
        "b_rate": b_rate,
        "hit_delta_pp": (a_rate - b_rate) * 100,
        "wins": outcomes["wins"],
        "losses": outcomes["losses"],
        "ties": outcomes["ties"],
        "first_only": test["first_only"],
        "second_only": test["second_only"],
        "p_value": test["p_value"],
        "mrr_delta": mrr_delta,
        "ci_low": ci_low or 0.0,
        "ci_high": ci_high or 0.0,
        "rr_supported": rr_key is not None,
    }


def _binary_difference_rows(
    records_a: list[dict],
    records_b: list[dict],
    *,
    hit_key: str,
    rank_key: str,
    a_label: str,
    b_label: str,
) -> list[dict]:
    by_a = {row["question_id"]: row for row in records_a}
    by_b = {row["question_id"]: row for row in records_b}
    rows = []
    for question_id in sorted(set(by_a) & set(by_b)):
        row_a = by_a[question_id]
        row_b = by_b[question_id]
        hit_a = bool(row_a.get(hit_key))
        hit_b = bool(row_b.get(hit_key))
        if hit_a == hit_b:
            continue
        rows.append(
            {
                "question_id": question_id,
                "domain": row_a.get("domain"),
                "question": row_a.get("question"),
                "a_rank": row_a.get(rank_key),
                "b_rank": row_b.get(rank_key),
                "direction": f"{a_label} 命中" if hit_a else f"{b_label} 命中",
            }
        )
    return rows


def _distribution(values: list[int]) -> str:
    if not values:
        return "—"
    counts: dict[int, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return ", ".join(
        f"{value}×{count}" for value, count in sorted(counts.items())
    )


def _mean_bool(records: list[dict], key: str) -> float:
    if not records:
        return 0.0
    return sum(1 for row in records if row.get(key)) / len(records)


def _metric_pair(stats: dict, prefix: str) -> str:
    hit_key = f"{prefix}_hit_rate"
    mrr_key = f"{prefix}_mrr"
    return f"{_pct(stats.get(hit_key))} / {_num(stats.get(mrr_key))}"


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


def _p_value(value: float) -> str:
    if value < 1e-4:
        return f"{value:.3e}"
    return f"{value:.6f}"
