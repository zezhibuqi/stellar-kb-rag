# E1 复核报告：统一席位、重排与判分口径

## 实验设置

- 题库：`docs\golden_set.json`（75 条，5 领域 ×15）
- 代码提交：`fcf81b80e3fdfe0df105bb3bb59607d2c2ed8d5c`
- 分支：`exp/harness`
- 数据版本：22 docs / 865 chunks / keyword 865 / missing 0
- Embedding：`BAAI/bge-m3`
- Reranker：`BAAI/bge-reranker-v2-m3`
- LLM：未调用（配置值 `deepseek-flash` 仅作环境记录）
- RRF：k=60，vector k=30，keyword k=80，fusion top=30，rerank top=12，返回 5
- 切块：chunk_size=1024，overlap=50，证据字符上限=3000
- 融合去重键：`['doc_id', 'start_line']`；返回去重键：`['doc_id', 'parent_start_line', 'parent_end_line', 'chunk_id_if_oversized']`
- 运行命令：`python.exe backend/experiments/run_e1_recheck.py --golden 'docs\golden_set.json' --old-results 'docs\experiments\e1\results.jsonl' --out-dir 'docs\experiments\e1-recheck'`

## 判分口径

- **Gold File Hit/MRR（文档级主判据）**：源文件 `filename` 是否等于 Golden Set 的 `source_file`。当前 Golden Set 没有 gold doc_id/chunk_id，因此只能做到文件级。
- **Evidence Text Hit/MRR（辅助）**：`answer_must_contain` 是否出现在展开后的 `text`。
- **Matched Chunk Hit/MRR（chunk 代理）**：`answer_must_contain` 是否出现在原始命中 `matched_text`；不是官方 chunk 级金标准。
- **Candidate Answer Coverage**：答案是否出现在重排前融合候选中；不再称为 Recall@30，因为候选是去重后的 `(doc_id, start_line)` 集，数量可能少于 30。

## 表 R-1 Gold File（文档级主判据）

| 设置 | 条件 | 有效/总数 | Gold File Hit@5 | Gold File MRR@5 |
| --- | --- | ---: | ---: | ---: |
| seat=on + rerank=on | C1 纯向量 | 75/75 | 94.67% | 0.8682 |
| seat=on + rerank=on | C2 FTS5 trigram BM25 | 75/75 | 49.33% | 0.4478 |
| seat=on + rerank=on | C3 项目关键词 | 75/75 | 90.67% | 0.8156 |
| seat=on + rerank=on | C4 混合检索 | 75/75 | 96.00% | 0.8671 |
| seat=off + rerank=on | C1 纯向量 | 75/75 | 94.67% | 0.8682 |
| seat=off + rerank=on | C2 FTS5 trigram BM25 | 75/75 | 49.33% | 0.4478 |
| seat=off + rerank=on | C3 项目关键词 | 75/75 | 90.67% | 0.8244 |
| seat=off + rerank=on | C4 混合检索 | 75/75 | 96.00% | 0.8682 |
| seat=off + rerank=off | C1 纯向量 | 75/75 | 88.00% | 0.6313 |
| seat=off + rerank=off | C2 FTS5 trigram BM25 | 75/75 | 46.67% | 0.4227 |
| seat=off + rerank=off | C3 项目关键词 | 75/75 | 76.00% | 0.5609 |
| seat=off + rerank=off | C4 混合检索 | 75/75 | 89.33% | 0.6373 |

## 表 R-2 Matched Chunk（chunk 代理口径）

| 设置 | 条件 | Matched Hit@5 | Matched MRR@5 | Only-expand 题数 |
| --- | --- | ---: | ---: | ---: |
| seat=on + rerank=on | C1 纯向量 | 94.67% | 0.8644 | 1 |
| seat=on + rerank=on | C2 FTS5 trigram BM25 | 29.33% | 0.2744 | 14 |
| seat=on + rerank=on | C3 项目关键词 | 76.00% | 0.7256 | 8 |
| seat=on + rerank=on | C4 混合检索 | 94.67% | 0.8424 | 2 |
| seat=off + rerank=on | C1 纯向量 | 94.67% | 0.8644 | 1 |
| seat=off + rerank=on | C2 FTS5 trigram BM25 | 29.33% | 0.2744 | 14 |
| seat=off + rerank=on | C3 项目关键词 | 76.00% | 0.7289 | 8 |
| seat=off + rerank=on | C4 混合检索 | 94.67% | 0.8578 | 1 |
| seat=off + rerank=off | C1 纯向量 | 84.00% | 0.5087 | 5 |
| seat=off + rerank=off | C2 FTS5 trigram BM25 | 17.33% | 0.1427 | 7 |
| seat=off + rerank=off | C3 项目关键词 | 56.00% | 0.3316 | 7 |
| seat=off + rerank=off | C4 混合检索 | 80.00% | 0.4824 | 7 |

## 表 R-3 Evidence Text 与融合候选覆盖

| 设置 | 条件 | Text Hit@5 | Text MRR@5 | Candidate Answer Coverage | 候选数 min/P50/max | 候选<30 | 返回<5 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| seat=on + rerank=on | C1 纯向量 | 96.00% | 0.9049 | 98.67% | 12/27/30 | 48 | 0 |
| seat=on + rerank=on | C2 FTS5 trigram BM25 | 48.00% | 0.4144 | 29.33% | 0/2/30 | 55 | 41 |
| seat=on + rerank=on | C3 项目关键词 | 86.67% | 0.8104 | 76.00% | 1/24/30 | 55 | 4 |
| seat=on + rerank=on | C4 混合检索 | 97.33% | 0.9000 | 94.67% | 17/30/30 | 8 | 0 |
| seat=off + rerank=on | C1 纯向量 | 96.00% | 0.9049 | 98.67% | 12/27/30 | 48 | 0 |
| seat=off + rerank=on | C2 FTS5 trigram BM25 | 48.00% | 0.4144 | 29.33% | 0/2/30 | 55 | 41 |
| seat=off + rerank=on | C3 项目关键词 | 86.67% | 0.8200 | 76.00% | 1/24/30 | 55 | 4 |
| seat=off + rerank=on | C4 混合检索 | 96.00% | 0.8982 | 94.67% | 17/30/30 | 8 | 0 |
| seat=off + rerank=off | C1 纯向量 | 90.67% | 0.6093 | 98.67% | 12/27/30 | 48 | 0 |
| seat=off + rerank=off | C2 FTS5 trigram BM25 | 26.67% | 0.2360 | 29.33% | 0/2/30 | 55 | 41 |
| seat=off + rerank=off | C3 项目关键词 | 65.33% | 0.4516 | 76.00% | 1/24/30 | 55 | 4 |
| seat=off + rerank=off | C4 混合检索 | 89.33% | 0.5829 | 94.67% | 17/30/30 | 8 | 0 |

## 表 R-4 分领域结果（seat=off + rerank=on）

### Gold File

| 领域 | C1 纯向量 | C2 FTS5 trigram BM25 | C3 项目关键词 | C4 混合检索 |
| --- | ---: | ---: | ---: | ---: |
| aftersale | 100.00% | 26.67% | 100.00% | 100.00% |
| common | 93.33% | 13.33% | 80.00% | 93.33% |
| finance | 100.00% | 100.00% | 100.00% | 100.00% |
| product | 93.33% | 100.00% | 100.00% | 93.33% |
| regulation | 86.67% | 6.67% | 73.33% | 93.33% |

### Matched Chunk

| 领域 | C1 纯向量 | C2 FTS5 trigram BM25 | C3 项目关键词 | C4 混合检索 |
| --- | ---: | ---: | ---: | ---: |
| aftersale | 100.00% | 26.67% | 100.00% | 100.00% |
| common | 86.67% | 20.00% | 73.33% | 86.67% |
| finance | 100.00% | 40.00% | 60.00% | 100.00% |
| product | 86.67% | 53.33% | 66.67% | 86.67% |
| regulation | 100.00% | 6.67% | 80.00% | 100.00% |

### Evidence Text

| 领域 | C1 纯向量 | C2 FTS5 trigram BM25 | C3 项目关键词 | C4 混合检索 |
| --- | ---: | ---: | ---: | ---: |
| aftersale | 100.00% | 26.67% | 100.00% | 100.00% |
| common | 86.67% | 20.00% | 73.33% | 86.67% |
| finance | 100.00% | 86.67% | 73.33% | 100.00% |
| product | 93.33% | 100.00% | 100.00% | 93.33% |
| regulation | 100.00% | 6.67% | 86.67% | 100.00% |

## 表 R-5 关键词席位实际效果

| 设置 | 条件 | 生效题数 | 返回中含席位题数 | inserted 分布 | retained 分布 |
| --- | --- | ---: | ---: | --- | --- |
| seat=on + rerank=on | C1 纯向量 | 0 | 0 | 0×75 | 0×75 |
| seat=on + rerank=on | C2 FTS5 trigram BM25 | 0 | 0 | 0×75 | 0×75 |
| seat=on + rerank=on | C3 项目关键词 | 75 | 73 | 1×24, 2×51 | 0×2, 1×46, 2×27 |
| seat=on + rerank=on | C4 混合检索 | 75 | 73 | 1×24, 2×51 | 0×2, 1×43, 2×30 |
| seat=off + rerank=on | C1 纯向量 | 0 | 0 | 0×75 | 0×75 |
| seat=off + rerank=on | C2 FTS5 trigram BM25 | 0 | 0 | 0×75 | 0×75 |
| seat=off + rerank=on | C3 项目关键词 | 0 | 0 | 0×75 | 0×75 |
| seat=off + rerank=on | C4 混合检索 | 0 | 0 | 0×75 | 0×75 |
| seat=off + rerank=off | C1 纯向量 | 0 | 0 | 0×75 | 0×75 |
| seat=off + rerank=off | C2 FTS5 trigram BM25 | 0 | 0 | 0×75 | 0×75 |
| seat=off + rerank=off | C3 项目关键词 | 0 | 0 | 0×75 | 0×75 |
| seat=off + rerank=off | C4 混合检索 | 0 | 0 | 0×75 | 0×75 |

## 表 R-6 配对比较（胜/负/平按二值 Hit，不再按 RR 排名）

| 设置 | 比较 | 判分 | A Hit | B Hit | Hit Δpp | Hit 胜/负/平 | McNemar p | MRR Δ [95% CI] |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| seat=on + rerank=on | C4 vs C1 | Gold File | 96.00% | 94.67% | +1.33 | 3/2/70 | 1.000000 | -0.0011 [-0.0380, +0.0318] |
| seat=on + rerank=on | C4 vs C1 | Matched Chunk | 94.67% | 94.67% | +0.00 | 1/1/73 | 1.000000 | -0.0220 [-0.0544, +0.0007] |
| seat=on + rerank=on | C4 vs C1 | Evidence Text | 97.33% | 96.00% | +1.33 | 2/1/72 | 1.000000 | -0.0049 [-0.0389, +0.0251] |
| seat=on + rerank=on | C4 vs C1 | Candidate Coverage | 94.67% | 98.67% | -4.00 | 0/3/72 | 0.250000 | — |
| seat=off + rerank=on | C4 vs C1 | Gold File | 96.00% | 94.67% | +1.33 | 2/1/72 | 1.000000 | +0.0000 [-0.0333, +0.0267] |
| seat=off + rerank=on | C4 vs C1 | Matched Chunk | 94.67% | 94.67% | +0.00 | 1/1/73 | 1.000000 | -0.0067 [-0.0400, +0.0200] |
| seat=off + rerank=on | C4 vs C1 | Evidence Text | 96.00% | 96.00% | +0.00 | 1/1/73 | 1.000000 | -0.0067 [-0.0400, +0.0200] |
| seat=off + rerank=on | C4 vs C1 | Candidate Coverage | 94.67% | 98.67% | -4.00 | 0/3/72 | 0.250000 | — |
| seat=off + rerank=on | C4 vs C2 | Gold File | 96.00% | 49.33% | +46.67 | 36/1/38 | 2.276e-08 | +0.4204 [+0.3000, +0.5271] |
| seat=off + rerank=on | C4 vs C2 | Matched Chunk | 94.67% | 29.33% | +65.33 | 49/0/26 | 7.025e-12 | +0.5833 [+0.4789, +0.6878] |
| seat=off + rerank=on | C4 vs C2 | Evidence Text | 96.00% | 48.00% | +48.00 | 37/1/37 | 1.365e-08 | +0.4838 [+0.3664, +0.5993] |
| seat=off + rerank=on | C4 vs C2 | Candidate Coverage | 94.67% | 29.33% | +65.33 | 49/0/26 | 7.025e-12 | — |
| seat=off + rerank=on | C4 vs C3 | Gold File | 96.00% | 90.67% | +5.33 | 5/1/69 | 0.218750 | +0.0438 [-0.0244, +0.1127] |
| seat=off + rerank=on | C4 vs C3 | Matched Chunk | 94.67% | 76.00% | +18.67 | 14/0/61 | 0.000122 | +0.1289 [+0.0589, +0.2056] |
| seat=off + rerank=on | C4 vs C3 | Evidence Text | 96.00% | 86.67% | +9.33 | 8/1/66 | 0.039062 | +0.0782 [+0.0053, +0.1578] |
| seat=off + rerank=on | C4 vs C3 | Candidate Coverage | 94.67% | 76.00% | +18.67 | 14/0/61 | 0.000122 | — |
| seat=off + rerank=off | C4 vs C1 | Gold File | 89.33% | 88.00% | +1.33 | 4/3/68 | 1.000000 | +0.0060 [-0.0473, +0.0567] |
| seat=off + rerank=off | C4 vs C1 | Matched Chunk | 80.00% | 84.00% | -4.00 | 3/6/66 | 0.507812 | -0.0262 [-0.0913, +0.0364] |
| seat=off + rerank=off | C4 vs C1 | Evidence Text | 89.33% | 90.67% | -1.33 | 2/3/70 | 1.000000 | -0.0264 [-0.0860, +0.0311] |
| seat=off + rerank=off | C4 vs C1 | Candidate Coverage | 94.67% | 98.67% | -4.00 | 0/3/72 | 0.250000 | — |
| rerank=on: seat 对照 | C4 seat=on vs seat=off | Gold File | 96.00% | 96.00% | +0.00 | 1/1/73 | 1.000000 | -0.0011 [-0.0196, +0.0213] |
| rerank=on: seat 对照 | C4 seat=on vs seat=off | Matched Chunk | 94.67% | 94.67% | +0.00 | 0/0/75 | 1.000000 | -0.0153 [-0.0271, -0.0056] |
| rerank=on: seat 对照 | C4 seat=on vs seat=off | Evidence Text | 97.33% | 96.00% | +1.33 | 1/0/74 | 1.000000 | +0.0018 [-0.0156, +0.0224] |
| rerank=on: seat 对照 | C3 seat=on vs seat=off | Gold File | 90.67% | 90.67% | +0.00 | 0/0/75 | 1.000000 | -0.0089 [-0.0178, -0.0022] |
| rerank=on: seat 对照 | C3 seat=on vs seat=off | Matched Chunk | 76.00% | 76.00% | +0.00 | 0/0/75 | 1.000000 | -0.0033 [-0.0089, +0.0000] |
| rerank=on: seat 对照 | C3 seat=on vs seat=off | Evidence Text | 86.67% | 86.67% | +0.00 | 0/0/75 | 1.000000 | -0.0096 [-0.0273, +0.0031] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Gold File | 96.00% | 89.33% | +6.67 | 6/1/68 | 0.125000 | +0.2309 [+0.1424, +0.3133] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Matched Chunk | 94.67% | 80.00% | +14.67 | 11/0/64 | 0.000977 | +0.3753 [+0.2933, +0.4549] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Evidence Text | 96.00% | 89.33% | +6.67 | 6/1/68 | 0.125000 | +0.3153 [+0.2193, +0.3956] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Candidate Coverage | 94.67% | 94.67% | +0.00 | 0/0/75 | 1.000000 | — |

## 表 R-7 受控条件 `seat=off + rerank=on` 下 C4 与 C1 的逐题差异

| 题号 | 领域 | 问题 | C4 matched 排名 | C1 matched 排名 | 差异 |
| --- | --- | --- | ---: | ---: | --- |
| gs-019 | common | 2025年公司向香港大埔火灾救援捐赠了多少？ | 未命中 | 1 | C1 命中 |
| gs-022 | common | 公司年研发投入占比超过多少？ | 2 | 未命中 | C4 命中 |

## 表 R-8 旧归档与修正后 `seat=on + rerank=on` 对照

| 版本 | C1 Text Hit/MRR | C4 Text Hit/MRR | 说明 |
| --- | ---: | ---: | --- |
| 旧归档 `a6f6a79` | 96.00% / 0.9049 | 97.33% / 0.9011 | 旧代码 `matched_term` 丢失，实际仅插入 1 个席位 |
| 本次修正后 | 96.00% / 0.9049 | 97.33% / 0.9000 | 保留 `matched_term`，按配置最多插入 2 个不同词的关键词席位 |

## 修正后的结论

- `Gold File`：C4 96.00% vs C1 94.67%，差 +1.33 个百分点；McNemar p=1.000000，差异不显著；C4−C1 MRR 差 +0.0000，95% CI [-0.0333, +0.0267]。
- `Matched Chunk`：C4 94.67% vs C1 94.67%，差 +0.00 个百分点；McNemar p=1.000000，差异不显著；C4−C1 MRR 差 -0.0067，95% CI [-0.0400, +0.0200]。
- `Evidence Text`：C4 96.00% vs C1 96.00%，差 +0.00 个百分点；McNemar p=1.000000，差异不显著；C4−C1 MRR 差 -0.0067，95% CI [-0.0400, +0.0200]。
- 融合候选答案覆盖率：C4 94.67% vs C1 98.67%，差 -4.00 个百分点。该指标是去重后的融合候选覆盖，不是严格的 chunk 级 Recall@30。
- 以上 p 值与置信区间基于 75 条配对样本；小样本下应结合逐题差异和效应量解释。
- 延迟为单轮诊断记录，本报告不据此下性能结论。

## 原始结果

- JSONL：`docs/experiments/e1-recheck/results.jsonl`
