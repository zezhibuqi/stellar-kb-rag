# E0 基线复现报告

## 实验设置

- 题库：`docs\golden_set.json`
- 代码提交：`2a8c3005a86ed989cacc0c04324100d9776e07c4`
- 分支：`exp/harness`
- 数据版本：22 docs / 865 chunks / keyword 865 / missing 0
- 查询角色：`admin`
- Reranker：`BAAI/bge-reranker-v2-m3`
- 运行命令：`python.exe backend/experiments/run_e0.py --golden 'docs\golden_set.json' --legacy-results 'docs\experiments\e0\legacy_eval_results.jsonl' --out-dir 'docs\experiments\e0' --rerank on`

## 表 E0-1 官方脚本与共享 harness

| 管线 | Hit@5 | MRR@5 |
| --- | ---: | ---: |
| 现有 `eval.py` hybrid | 97.33% | 0.9011 |
| 新 harness hybrid | 97.33% | 0.9011 |
| 差值 | +0.00 个百分点 | +0.0000 |

- Hit@5 差异绝对值：0.00 个百分点
- 验收阈值：< 0.5 个百分点
- 结论：通过
- 逐题胜/负/平：0/0/75
- 仅 harness 命中：0；仅官方脚本命中：0
- McNemar p：1.0000
- MRR 差 95% CI：[0.0000, 0.0000]

## 表 E0-2 统一管线下的纯向量基线

| 条件 | Hit@5 | MRR@5 | Recall@30 | P50 检索耗时 | P95 检索耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 纯向量 k=30 → 重排 12 → 返回 5 | 96.00% | 0.9049 | 98.67% | 770.8 ms | 940.4 ms |

## 结论边界

- 本报告只确认当前索引上的基线复现，不将历史报告中的 88.00%/0.8200 当作同管线基线。
- 所有指标均来自本次代码提交与本次 JSONL 原始结果。

## 原始结果

- JSONL：`docs/experiments/e0/results.jsonl`
