# 实验目录

> 新会话继续实验前请先阅读 [HANDOFF.md](HANDOFF.md)。

当前 E0/E1 全部基于冻结的 `qa_v2.1-clean` test 集；旧 75 题
`docs/golden_set.json` 仅作为 dev/regression，不参与本文档中的 test 指标。
早期基于旧 75 题得到的 E0/E1 结论和归档已废弃，只保留在 Git 历史中。

E1-P 是看完 E1 结果后构造的 post-hoc 探针，**不并入 E1 主表**，只用于解释
“向量漏、混合兜底”的低频规律；它不能用来修改 E0/E1 的总体数字。

`hard-multihop-v1` 是 pilot1+pilot2 合并后的高难度子集，**用于第二次 E3/E2**，
不是主库，也不并入当前 E1/E2/E3 主表。

`combined-e2-v1` 是独立 34 docs / 963 chunks 的新增强路由 E2 pilot；其自动初判与助手单复核结果单独归档，不与旧 E2 主库人工结果混表。

## 数据

- 主集：`docs/experiments/datasets/qa_v2_clean.json`（100）
- E1 检索：`docs/experiments/datasets/qa_v2_clean_e1.json`（90）
- E1-P 探针：`docs/experiments/e1-p/questions.json`（12；post-hoc，不并入 E1）
- 高难度链式/多跳：`docs/experiments/hard-multihop-v1/questions.json`（19；第二次 E3/E2）
- 冻结说明：`docs/experiments/datasets/manifest_clean.json`
- 派生构建：`backend/experiments/build_qa_v2_clean.py`

## 共享 harness

- `backend/experiments/runner.py`：运行检索条件、记录 Gold Chunk 与辅助判分、原始通道、
  RRF 分数、席位信息和逐题 JSONL。
- `backend/experiments/metrics.py`：Gold Chunk / Gold File / Matched Chunk / Evidence Text
  指标、候选覆盖与分领域汇总。
- `backend/experiments/stats.py`：McNemar 与配对 bootstrap。
- `backend/experiments/report.py`：E0/E1 Markdown 报告。
- `backend/experiments/run_e0.py`：clean test 的 E0。
- `backend/experiments/run_e1.py`：clean test 的 E1 受控矩阵。
- `backend/seat_policy.py`：S0~S5 席位策略、门槛与纯函数回放。
- `backend/experiments/run_e1_seat.py`：一次重排捕获 + S0~S5 离线回放。
- `backend/experiments/prepare_e1_p.py`：E1-P 的 gold_anchor 映射。
- `backend/experiments/run_e1_p.py`：E1-P vector vs hybrid 探针运行。
- `backend/experiments/build_hard_multihop.py`：hard-multihop-v1 独立语料库。
- `backend/experiments/prepare_hard_multihop.py`：hard-multihop-v1 gold_anchor 映射。
- `backend/experiments/run_hard_multihop_dev.py`：首轮泄漏 + 规划依赖审计。
- `backend/experiments/freeze_hard_multihop.py`：生成 E3/E2 视图与 manifest。

## 目录约定

```text
docs/experiments/e0/
├── README.md
├── metadata.json
├── legacy_eval_report.md
├── legacy_eval_results.jsonl
├── results.jsonl
└── report.md

docs/experiments/e1/
├── README.md
├── metadata.json
├── results.jsonl
└── report.md

docs/experiments/e1-seat/
├── README.md
├── metadata.json
├── results.jsonl
└── report.md

docs/experiments/e1-p/
├── README.md
├── metadata.json
├── questions.json
├── questions_enriched.json
└── run/
    ├── results.jsonl
    ├── summary.json
    └── report.md

docs/experiments/hard-multihop-v1/
├── README.md
├── build.json
├── manifest.json
├── questions.json
├── questions_enriched.json
├── questions_e3.json
├── questions_e2.json
├── corpus/                  # 14 篇
└── dev/
    ├── leak_audit.jsonl
    ├── planning_runs.jsonl
    ├── summary.json
    └── report.md
```

## 判分

- 主判据：Gold Chunk，返回证据的 `(doc_id, chunk_id)` 命中 `gold_chunks`。
- 辅助：Gold File、Matched Chunk、Evidence Text。
- 覆盖：Fused Gold Chunk Coverage 与 Raw Top-30 Gold Chunk Recall。

逐题 JSONL 记录代码提交、数据版本、检索设置、返回证据、原始通道行、RRF 分数、
Gold Chunk 排名、辅助判据、席位归因与耗时。
