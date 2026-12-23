# 实验目录

本目录保存论文实验的逐题原始结果、报告和运行说明。当前只实施 E0 与 E1；
E2 之后的题库和触发标签尚未开始。

## 共享 harness

- `backend/experiments/runner.py`：读取 Golden Set、运行检索条件、写统一 JSONL。
- `backend/experiments/metrics.py`：Hit@5、MRR@5、Recall@30、分领域汇总。
- `backend/experiments/stats.py`：McNemar 与 bootstrap 置信区间。
- `backend/experiments/report.py`：生成 Markdown 报告。
- `backend/experiments/run_e0.py`：E0 基线复现。
- `backend/experiments/run_e1.py`：E1 四通道对照。

所有实验条件共用同一索引、Reranker、返回条数和证据展开逻辑。默认生产入口仍为
`hybrid + rerank`；实验模式不会改变现有问答行为。

## 目录约定

```text
docs/experiments/e0/
├── README.md
├── legacy_eval_report.md
├── legacy_eval_results.jsonl
├── results.jsonl
└── report.md

docs/experiments/e1/
├── README.md
├── results.jsonl
└── report.md

docs/experiments/e1-recheck/
├── README.md
├── audit.md
├── metadata.json
├── results.jsonl
└── report.md
```

逐题 JSONL 同时记录代码提交、数据版本、模型字段、检索模式、Top-5 证据、
Top-30 候选、命中排名、候选计数和检索耗时。
