# RAG 评测报告

- 评测日期：2026-12-24
- 数据版本：qa_v2.1-clean
- 判分口径：Gold Chunk
- 检索模式：hybrid
- 重排：开启
- Golden Set：90 条（docs\experiments\datasets\qa_v2_clean_e1.json）
- 目标：Hit Rate ≥ 80%，MRR ≥ 0.50

## 总体指标

| 指标 | 数值 | 目标 | 是否达标 |
| --- | --- | --- | --- |
| Gold Chunk Hit Rate | 95.56% | ≥ 80% | 是 |
| Gold Chunk MRR | 0.7933 | ≥ 0.50 | 是 |

## 分领域指标

| 领域 | 条目数 | Hit Rate | MRR |
| --- | --- | --- | --- |
| aftersale | 18 | 94.44% | 0.8750 |
| common | 17 | 100.00% | 0.9118 |
| finance | 16 | 100.00% | 0.6354 |
| product | 21 | 85.71% | 0.5944 |
| regulation | 18 | 100.00% | 0.9722 |

## 未达标领域与改进计划

所有领域均达到目标。

## 结论

评测指标达到目标，检索与重排管线满足验收要求。
