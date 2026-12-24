"""RAG 评测脚本：与标准模式共用混合检索，以 admin 查询角色覆盖全部领域。"""

import argparse
import json
from datetime import date
from pathlib import Path

from langchain_core.documents import Document

import rag

TARGET_HIT_RATE = 0.8
TARGET_MRR = 0.5
# 报告头部的「数据版本」标注。这行无法从库里推导，写硬了就会谎报：数据清洗、重灌或
# 设计/开发文档升版后，记得同步这个默认值，或在命令行用 --data-version 当场覆盖。
DEFAULT_DATA_VERSION = "项目设计文档 V2.2 / 项目开发文档 V2.0"
SCORING_MODES = ("answer_keyword", "gold_file", "gold_chunk")
SCORING_LABELS = {
    "answer_keyword": "答案关键词",
    "gold_file": "Gold File",
    "gold_chunk": "Gold Chunk",
}


class RAGPipelineForEval:
    """评测专用 RAG 管线：与标准模式共用混合检索，admin 覆盖全部领域。"""

    def __init__(
        self,
        retrieval_mode: str = "hybrid",
        rerank: bool = True,
        keyword_seat: bool = False,
        seat_strategy: str | None = None,
    ):
        """使用 admin 查询角色，等价于不做领域限制的全领域评测。

        retrieval_mode / rerank 仅供对照实验；默认值保持现行混合检索管线。
        """
        self.retrieval_mode = retrieval_mode
        self.rerank = rerank
        self.keyword_seat = keyword_seat
        self.seat_strategy = seat_strategy

    def retrieve(self, question: str) -> list[Document]:
        """调用标准模式同一检索入口，并把证据单元转成评测所需 Document。"""
        if (
            self.retrieval_mode == "hybrid"
            and self.rerank
            and not self.keyword_seat
            and self.seat_strategy is None
        ):
            items = rag.hybrid_search_with_permission(question, "admin")
        else:
            kwargs = {
                "retrieval_mode": self.retrieval_mode,
                "rerank": self.rerank,
                "keyword_seat": self.keyword_seat,
            }
            if self.seat_strategy is not None:
                kwargs["seat_strategy"] = self.seat_strategy
            items = rag.hybrid_search_with_permission(
                question,
                "admin",
                **kwargs,
            )
        return [
            Document(
                page_content=item.get("text", ""),
                metadata={
                    "doc_id": item.get("doc_id"),
                    "chunk_id": item.get("chunk_id"),
                    "filename": item.get("filename"),
                    "domain": item.get("domain"),
                    "start_line": item.get("start_line"),
                    "parent_start_line": item.get("parent_start_line"),
                    "parent_end_line": item.get("parent_end_line"),
                },
            )
            for item in items
        ]


def evaluate_detailed(
    golden_set: list[dict],
    rag_pipeline,
    scoring: str = "answer_keyword",
) -> tuple[dict, dict, list[dict]]:
    """计算总体与分领域 Hit Rate / MRR，并返回逐题记录。"""
    if scoring not in SCORING_MODES:
        raise ValueError(f"未知判分方式：{scoring}")
    total = len(golden_set)
    hit = 0
    mrr_sum = 0.0
    per_domain: dict[str, dict] = {}
    records: list[dict] = []

    for index, item in enumerate(golden_set, start=1):
        results = rag_pipeline.retrieve(item["question"])
        rank = 0
        found = False
        for rank, doc in enumerate(results, 1):
            if _is_relevant(doc, item, scoring):
                hit += 1
                mrr_sum += 1 / rank
                found = True
                break
        domain = item.get("domain", "unknown")
        stats = per_domain.setdefault(domain, {"hit": 0, "mrr": 0.0, "total": 0})
        stats["total"] += 1
        if found:
            stats["hit"] += 1
            stats["mrr"] += 1 / rank
        records.append(
            {
                "question_id": item.get("id") or f"gs-{index:03d}",
                "domain": domain,
                "question": item["question"],
                "scoring": scoring,
                "answer_must_contain": item["answer_must_contain"],
                "gold_files": item.get("gold_files") or [],
                "gold_chunks": item.get("gold_chunks") or [],
                "returned": [
                    {
                        "doc_id": document.metadata.get("doc_id"),
                        "chunk_id": document.metadata.get("chunk_id"),
                        "filename": document.metadata.get("filename"),
                        "start_line": document.metadata.get("start_line"),
                        "text": document.page_content,
                    }
                    for document in results
                ],
                "hit": found,
                "first_relevant_rank": rank if found else None,
                "reciprocal_rank": (1 / rank) if found else 0.0,
            }
        )

    overall = {"hit_rate": hit / total, "mrr": mrr_sum / total}
    domain_stats = {
        domain: {
            "hit_rate": stats["hit"] / stats["total"],
            "mrr": stats["mrr"] / stats["total"],
            "total": stats["total"],
        }
        for domain, stats in sorted(per_domain.items())
    }
    return overall, domain_stats, records


def evaluate(
    golden_set: list[dict],
    rag_pipeline,
    scoring: str = "answer_keyword",
) -> tuple[dict, dict]:
    """计算总体与分领域的 Hit Rate / MRR（保留既有返回契约）。"""
    overall, domain_stats, _ = evaluate_detailed(
        golden_set, rag_pipeline, scoring=scoring
    )
    return overall, domain_stats


def generate_report(
    overall: dict,
    domain_stats: dict,
    golden_path: str,
    report_path: str,
    data_version: str = DEFAULT_DATA_VERSION,
    retrieval_mode: str = "hybrid",
    rerank: bool = True,
    scoring: str = "answer_keyword",
) -> None:
    """渲染 Markdown 评测报告：总体指标 + 分领域 + 未达标领域的改进计划。

    data_version 只负责标注评测时的文档与数据版本，不参与任何计算。
    """
    total_questions = sum(stats["total"] for stats in domain_stats.values())
    lines = [
        "# RAG 评测报告",
        "",
        f"- 评测日期：{date.today().isoformat()}",
        f"- 数据版本：{data_version}",
        f"- 判分口径：{SCORING_LABELS.get(scoring, scoring)}",
        f"- 检索模式：{retrieval_mode}",
        f"- 重排：{'开启' if rerank else '关闭'}",
        f"- Golden Set：{total_questions} 条（{golden_path}）",
        f"- 目标：Hit Rate ≥ {TARGET_HIT_RATE:.0%}，MRR ≥ {TARGET_MRR:.2f}",
        "",
        "## 总体指标",
        "",
        "| 指标 | 数值 | 目标 | 是否达标 |",
        "| --- | --- | --- | --- |",
        (
            f"| {SCORING_LABELS.get(scoring, scoring)} Hit Rate | "
            f"{overall['hit_rate']:.2%} | ≥ {TARGET_HIT_RATE:.0%} | "
            f"{'是' if overall['hit_rate'] >= TARGET_HIT_RATE else '否'} |"
        ),
        (
            f"| {SCORING_LABELS.get(scoring, scoring)} MRR | "
            f"{overall['mrr']:.4f} | ≥ {TARGET_MRR:.2f} | "
            f"{'是' if overall['mrr'] >= TARGET_MRR else '否'} |"
        ),
        "",
        "## 分领域指标",
        "",
        "| 领域 | 条目数 | Hit Rate | MRR |",
        "| --- | --- | --- | --- |",
    ]
    for domain, stats in domain_stats.items():
        lines.append(
            f"| {domain} | {stats['total']} | {stats['hit_rate']:.2%} | {stats['mrr']:.4f} |"
        )

    below_target = [
        domain
        for domain, stats in domain_stats.items()
        if stats["hit_rate"] < TARGET_HIT_RATE or stats["mrr"] < TARGET_MRR
    ]
    lines += ["", "## 未达标领域与改进计划", ""]
    if below_target:
        lines.append("以下领域未达到目标：")
        for domain in below_target:
            stats = domain_stats[domain]
            lines.append(
                f"- {domain}：Hit Rate {stats['hit_rate']:.2%}，MRR {stats['mrr']:.4f}"
            )
        lines += [
            "",
            "改进计划：",
            "1. 表格切分粒度：对接近 chunk_size 边界的表格优化行分组，保证关键参数行完整可检索；",
            "2. 检索召回：评估 k=10 召回不足的领域，必要时将召回提升至 k=20（Reranker 仍取 Top-5）；",
            "3. 查询上下文：对型号类问题保留型号标识，并结合文件名 metadata 做候选二次过滤；",
            "4. Reranker 调优：对比 top_n=5/8 与不同查询表述，选择对表格问答更优的配置；",
            "5. 数据覆盖：补充或细化产品文档，确保参数行与问题表述对应。",
        ]
    else:
        lines.append("所有领域均达到目标。")

    lines += ["", "## 结论", ""]
    if overall["hit_rate"] >= TARGET_HIT_RATE and overall["mrr"] >= TARGET_MRR:
        lines.append("评测指标达到目标，检索与重排管线满足验收要求。")
    else:
        lines.append(
            "评测指标未达目标，需从切片质量、检索 k 值、Reranker 效果、数据覆盖等方面定位并迭代。"
        )

    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    """命令行入口：读 Golden Set → 跑评测 → 写报告并打印 JSON 结果。

    需要真实调用 SiliconFlow 的 Embedding 与 Reranker（不调用 LLM）。
    """
    parser = argparse.ArgumentParser(description="RAG 检索质量评测")
    parser.add_argument("--golden", default="docs/golden_set.json")
    parser.add_argument("--report", default="docs/eval_report.md")
    parser.add_argument(
        "--data-version",
        default=DEFAULT_DATA_VERSION,
        help="写入报告头部的数据版本标注（数据清洗、重灌或文档升版后请同步）",
    )
    parser.add_argument(
        "--retrieval-mode",
        choices=("hybrid", "vector", "keyword", "bm25"),
        default="hybrid",
        help="检索通道（默认 hybrid，E1 实验可直接切换）",
    )
    parser.add_argument(
        "--rerank",
        choices=("on", "off"),
        default="on",
        help="是否调用 Reranker（默认 on）",
    )
    parser.add_argument(
        "--keyword-seat",
        choices=("on", "off"),
        default="off",
        help="兼容开关：on 等价 legacy_early（默认 off）",
    )
    parser.add_argument(
        "--seat-strategy",
        choices=(
            "off",
            "legacy_early",
            "gated_early",
            "ungated_last",
            "gated_last",
            "extra_context",
        ),
        default=None,
        help="显式席位策略（优先于 --keyword-seat）",
    )
    parser.add_argument(
        "--scoring",
        choices=SCORING_MODES,
        default="answer_keyword",
        help="相关性判分口径（qa_v2.1-clean 主判据使用 gold_chunk）",
    )
    parser.add_argument(
        "--out",
        help="可选：逐题 JSONL 结果路径",
    )
    args = parser.parse_args()

    golden = json.loads(Path(args.golden).read_text(encoding="utf-8"))
    rerank = args.rerank == "on"
    keyword_seat = args.keyword_seat == "on"
    seat_strategy = args.seat_strategy
    overall, domain_stats, records = evaluate_detailed(
        golden,
        RAGPipelineForEval(
            retrieval_mode=args.retrieval_mode,
            rerank=rerank,
            keyword_seat=keyword_seat,
            seat_strategy=seat_strategy,
        ),
        scoring=args.scoring,
    )
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    generate_report(
        overall,
        domain_stats,
        args.golden,
        args.report,
        args.data_version,
        retrieval_mode=args.retrieval_mode,
        rerank=rerank,
        scoring=args.scoring,
    )
    print(
        json.dumps(
            {"overall": overall, "per_domain": domain_stats},
            ensure_ascii=False,
            indent=2,
        )
    )


def _is_relevant(doc: Document, item: dict, scoring: str) -> bool:
    """按实验约定判断一个返回证据是否命中该题的金标准。"""
    if scoring == "gold_chunk":
        gold_chunks = item.get("gold_chunks") or []
        gold_ids = {
            (chunk.get("doc_id"), chunk.get("chunk_id"))
            for chunk in gold_chunks
        }
        return (
            doc.metadata.get("doc_id"),
            doc.metadata.get("chunk_id"),
        ) in gold_ids
    if scoring == "gold_file":
        gold_files = set(item.get("gold_files") or [])
        if not gold_files and item.get("source_file"):
            gold_files = {item["source_file"]}
        return doc.metadata.get("filename") in gold_files
    return any(
        keyword in doc.page_content for keyword in item["answer_must_contain"]
    )


if __name__ == "__main__":
    main()
