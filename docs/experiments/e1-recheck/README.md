# E1 复核实验

## 目的

响应 E1 复核简报：先只读核对 R1–R9 与 9 条线索，再修正关键词席位、统一
C1–C4 后处理开关、补齐原始通道与 RRF 可观测字段，并重跑
`seat × rerank × 判分口径` 矩阵。

## 版本与数据

- 代码提交：`fcf81b80e3fdfe0df105bb3bb59607d2c2ed8d5c`
- 旧归档对照：`a6f6a79`
- 分支：`exp/harness`
- 数据：22 docs / 865 chunks / keyword 865 / missing 0
- 题库：`docs/golden_set.json`，75 条
- Embedding：`BAAI/bge-m3`
- Reranker：`BAAI/bge-reranker-v2-m3`
- LLM：未调用

## 运行命令

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e1_recheck.py `
  --golden docs\golden_set.json `
  --old-results docs\experiments\e1\results.jsonl `
  --out-dir docs\experiments\e1-recheck
```

## 矩阵

| 设置 | keyword_seat | rerank | 目的 |
| --- | --- | --- | --- |
| `seat_on_rerank_on` | on | on | 修复后席位 + 重排 |
| `seat_off_rerank_on` | off | on | 四条件统一后处理的主对照 |
| `seat_off_rerank_off` | off | off | 单独观察重排影响 |

每个设置运行 C1/C2/C3/C4 ×75 题；同一记录同时计算 Gold File、Matched Chunk、
Evidence Text 与 Candidate Answer Coverage，共 900 条，全部无错误。

## 产物

- `audit.md`：R1–R9 与 9 条线索的确认/部分成立/证据表。
- `metadata.json`：代码、数据与检索配置。
- `results.jsonl`：900 条逐题原始结果，含各通道原始行、RRF 分数、席位归因与显式判分。
- `report.md`：总体矩阵、分领域前各口径汇总、配对显著性、席位分布与修正结论。

## 结论摘要

在 `seat=off + rerank=on` 下，C4 与 C1：

- Matched Chunk：94.67% vs 94.67%，p=1.000000；MRR 差 -0.0067。
- Evidence Text：96.00% vs 96.00%，p=1.000000；MRR 差 -0.0067。
- Gold File：96.00% vs 94.67%，p=1.000000；MRR 差 0.0000。
- Candidate Answer Coverage：94.67% vs 98.67%。

因此当前数据支持“在统一后处理与 chunk 代理口径下 C4 相对 C1 无显著 Hit 提升”，
而不能写成混合检索普遍优于纯向量。
