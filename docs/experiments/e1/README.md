# E1 检索通道对比（qa_v2.1-clean）

## 目的

在冻结的 90 条 clean test 检索题上，以 Gold Chunk 为主判据比较纯向量、FTS5
trigram BM25、项目关键词和混合检索，并隔离关键词席位与 Reranker 的影响。

## 矩阵

| 设置 | keyword_seat | rerank |
| --- | --- | --- |
| `seat_on_rerank_on` | on | on |
| `seat_off_rerank_on` | off | on |
| `seat_off_rerank_off` | off | off |

每个设置运行 4 个检索条件 ×90 题，共 12 个单元、1080 条记录。

## 实验条件

- 代码提交：`36dea871dce59209584a8022967cfcb7681fd298`
- 数据：`qa_v2.1-clean`，22 docs / 865 chunks / keyword 865 / missing 0
- 查询角色：`admin`
- Embedding：`BAAI/bge-m3`
- Reranker：`BAAI/bge-reranker-v2-m3`
- LLM：未调用

## 运行命令

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e1.py `
  --golden docs\experiments\datasets\qa_v2_clean_e1.json `
  --out-dir docs\experiments\e1
```

采集中曾触发 Reranker `429 TPM limit reached`；失败行按 harness 设计落盘。
随后只将受影响单元按慢速逐题重跑并替换错误行，最终 1080/1080 条、0 错误。

## 主结果

受控条件 `seat=off + rerank=on`：

| 条件 | Gold Chunk Hit@5 | Gold Chunk MRR@5 | Fused Coverage |
| --- | ---: | ---: | ---: |
| C1 纯向量 | 93.33% | 0.7800 | 98.89% |
| C2 FTS5 trigram BM25 | 47.78% | 0.4176 | 48.89% |
| C3 项目关键词 | 88.89% | 0.7661 | 91.11% |
| C4 混合检索 | 95.56% | 0.7933 | 100.00% |

- C4 相对 C1：Gold Chunk Hit +2.22pp，McNemar p=0.500000，不显著；
  MRR 差 +0.0133，95% CI [-0.0011, +0.0406]。
- C4 相对 C2/C3 的 Gold Chunk 提升分别为 +47.78pp 和 +6.67pp。
- Reranker 对 C4 有显著作用：Gold Chunk Hit +14.44pp，p=0.000977；
  MRR 差 +0.3065，95% CI [+0.2356, +0.3800]。
- 关键词席位在本 test 集上对 C4 为负收益：seat on 相对 off 的 Gold Chunk
  Hit -3.33pp，MRR 差 -0.0339，95% CI [-0.0596, -0.0124]。

## 产物

- `results.jsonl`：1080 条逐题结果。
- `metadata.json`：代码、数据与检索配置。
- `report.md`：完整总体、分领域、席位、覆盖率和配对比较。
