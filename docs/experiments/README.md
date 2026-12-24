# 实验目录

> 新会话继续实验前请先阅读 [HANDOFF.md](HANDOFF.md)。

当前 E0/E1 全部基于冻结的 `qa_v2.1-clean` test 集；旧 75 题
`docs/golden_set.json` 仅作为 dev/regression，不参与本文档中的 test 指标。
早期基于旧 75 题得到的 E0/E1 结论和归档已废弃，只保留在 Git 历史中。

## 数据

- 主集：`docs/experiments/datasets/qa_v2_clean.json`（100）
- E1 检索：`docs/experiments/datasets/qa_v2_clean_e1.json`（90）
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

## 目录约定

```text
docs/experiments/e0/
├── README.md
├── metadata.json
├── 旧版评测报告.md
├── legacy_eval_results.jsonl
├── results.jsonl
└── 实验报告.md

docs/experiments/e1/
├── README.md
├── metadata.json
├── results.jsonl
└── 实验报告.md

docs/experiments/e1-seat/
├── README.md
├── metadata.json
├── results.jsonl
└── 实验报告.md

docs/experiments/e3/
├── README.md
├── metadata.json
├── results.jsonl
├── judgments.json
├── manual_review.json
└── 实验报告.md
```

实验主报告文件名统一为中文 `实验报告.md`；E0 另外保留的官方 `eval.py`
输出统一命名为 `旧版评测报告.md`。

## 判分

- 主判据：Gold Chunk，返回证据的 `(doc_id, chunk_id)` 命中 `gold_chunks`。
- 辅助：Gold File、Matched Chunk、Evidence Text。
- 覆盖：Fused Gold Chunk Coverage 与 Raw Top-30 Gold Chunk Recall。

逐题 JSONL 记录代码提交、数据版本、检索设置、返回证据、原始通道行、RRF 分数、
Gold Chunk 排名、辅助判据、席位归因与耗时。
