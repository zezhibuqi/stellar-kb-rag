# E0 基线复现

## 目的

确认现有 `eval.py` 能在当前索引上复现历史 Hit@5/Hit Rate，并验证新 harness
与官方脚本逐题一致；同时生成统一参数下的纯向量基线。

## 实验条件

- 代码提交：`2a8c3005a86ed989cacc0c04324100d9776e07c4`
- 分支：`exp/harness`
- 数据：22 篇文档 / 865 个切块 / 关键词索引 865 行 / 未索引 0 篇
- 题库：`docs/golden_set.json`，75 条
- 查询角色：`admin`
- Reranker：`BAAI/bge-reranker-v2-m3`
- 不调用 LLM

## 运行命令

```powershell
.\.venv\Scripts\python.exe backend\eval.py `
  --golden docs\golden_set.json `
  --report docs\experiments\e0\legacy_eval_report.md `
  --out docs\experiments\e0\legacy_eval_results.jsonl `
  --retrieval-mode hybrid --rerank on

.\.venv\Scripts\python.exe backend\experiments\run_e0.py `
  --golden docs\golden_set.json `
  --legacy-results docs\experiments\e0\legacy_eval_results.jsonl `
  --out-dir docs\experiments\e0 --rerank on
```

## 结果

- 官方 `eval.py` hybrid：Hit@5 97.33%，MRR@5 0.9011。
- 新 harness hybrid：Hit@5 97.33%，MRR@5 0.9011。
- 两者逐题胜/负/平：0/0/75，Hit 差异 0.00 个百分点。
- 统一管线纯向量：Hit@5 96.00%，MRR@5 0.9049，Recall@30 98.67%。

历史报告 MRR 为 0.9004，本次为 0.9011；Hit@5 完全一致。该微小差异来自当前
运行时的排序结果，不能把历史 MRR 直接复制为新实验值。

## 产物

- `legacy_eval_results.jsonl`：官方脚本逐题结果。
- `results.jsonl`：harness 的 hybrid 与 vector 逐题结果。
- `report.md`：汇总、逐题一致性与纯向量基线。
