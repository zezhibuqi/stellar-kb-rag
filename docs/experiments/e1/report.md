# E1 检索通道对比报告（qa_v2.1-clean）

## 数据与实验设置

- 测试集：`docs\experiments\datasets\qa_v2_clean_e1.json`（qa_v2.1-clean，90 条可回答检索题）
- 旧 75 题仅作 dev/regression，不进入本报告指标。
- 代码提交：`36dea871dce59209584a8022967cfcb7681fd298`
- 分支：`exp/harness`
- 数据版本：22 docs / 865 chunks / keyword 865 / missing 0
- Embedding：`BAAI/bge-m3`
- Reranker：`BAAI/bge-reranker-v2-m3`
- LLM：未调用（配置值 `deepseek-flash`）
- RRF：k=60，vector k=30，keyword k=80，fusion top=30，rerank top=12，返回 5
- 切块：chunk_size=1024，overlap=50，证据字符上限=3000
- 运行命令：`python.exe backend/experiments/run_e1.py --golden 'docs\experiments\datasets\qa_v2_clean_e1.json' --out-dir 'docs\experiments\e1'`

## 判分口径

- **Gold Chunk Hit@5/MRR@5（主判据）**：返回证据的 `(doc_id, chunk_id)` 命中任一 `gold_chunks` 即视为该题命中。
- **Gold File Hit/MRR**：`filename` 命中 `gold_files`。
- **Matched Chunk / Evidence Text**：`answer_must_contain` 分别匹配原始命中块与展开证据；仅作辅助诊断。
- **Fused Gold Chunk Coverage**：Gold Chunk 是否进入 RRF 去重融合候选。
- **Raw Top-30 Gold Chunk Recall**：Gold Chunk 是否进入各通道原始前 30 行。

## 表 E1-1 主结果：Gold Chunk

| 设置 | 条件 | 有效/总数 | Gold Chunk Hit@5 | Gold Chunk MRR@5 | Fused Coverage | Raw Top-30 Recall |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| seat=on + rerank=on | C1 纯向量 | 90/90 | 93.33% | 0.7800 | 98.89% | 98.89% |
| seat=on + rerank=on | C2 FTS5 trigram BM25 | 90/90 | 47.78% | 0.4176 | 48.89% | 48.89% |
| seat=on + rerank=on | C3 项目关键词 | 90/90 | 86.67% | 0.7526 | 91.11% | 91.11% |
| seat=on + rerank=on | C4 混合检索 | 90/90 | 92.22% | 0.7594 | 100.00% | 100.00% |
| seat=off + rerank=on | C1 纯向量 | 90/90 | 93.33% | 0.7800 | 98.89% | 98.89% |
| seat=off + rerank=on | C2 FTS5 trigram BM25 | 90/90 | 47.78% | 0.4176 | 48.89% | 48.89% |
| seat=off + rerank=on | C3 项目关键词 | 90/90 | 88.89% | 0.7661 | 91.11% | 91.11% |
| seat=off + rerank=on | C4 混合检索 | 90/90 | 95.56% | 0.7933 | 100.00% | 100.00% |
| seat=off + rerank=off | C1 纯向量 | 90/90 | 73.33% | 0.4428 | 98.89% | 98.89% |
| seat=off + rerank=off | C2 FTS5 trigram BM25 | 90/90 | 25.56% | 0.2000 | 48.89% | 48.89% |
| seat=off + rerank=off | C3 项目关键词 | 90/90 | 57.78% | 0.3004 | 91.11% | 91.11% |
| seat=off + rerank=off | C4 混合检索 | 90/90 | 81.11% | 0.4869 | 100.00% | 100.00% |

## 表 E1-2 辅助判分

| 设置 | 条件 | Gold File Hit/MRR | Matched Chunk Hit/MRR | Evidence Text Hit/MRR | Only-expand |
| --- | --- | ---: | ---: | ---: | ---: |
| seat=on + rerank=on | C1 纯向量 | 98.89% / 0.8787 | 100.00% / 0.9226 | 100.00% / 0.9833 | 0 |
| seat=on + rerank=on | C2 FTS5 trigram BM25 | 66.67% / 0.5722 | 55.56% / 0.5333 | 64.44% / 0.6278 | 8 |
| seat=on + rerank=on | C3 项目关键词 | 98.89% / 0.8787 | 92.22% / 0.8907 | 97.78% / 0.9519 | 5 |
| seat=on + rerank=on | C4 混合检索 | 100.00% / 0.8667 | 98.89% / 0.9224 | 100.00% / 0.9796 | 1 |
| seat=off + rerank=on | C1 纯向量 | 98.89% / 0.8787 | 100.00% / 0.9226 | 100.00% / 0.9833 | 0 |
| seat=off + rerank=on | C2 FTS5 trigram BM25 | 66.67% / 0.5722 | 55.56% / 0.5333 | 64.44% / 0.6278 | 8 |
| seat=off + rerank=on | C3 项目关键词 | 98.89% / 0.8852 | 92.22% / 0.8944 | 97.78% / 0.9522 | 5 |
| seat=off + rerank=on | C4 混合检索 | 100.00% / 0.8898 | 100.00% / 0.9294 | 100.00% / 0.9833 | 0 |
| seat=off + rerank=off | C1 纯向量 | 88.89% / 0.5748 | 91.11% / 0.6283 | 95.56% / 0.6928 | 4 |
| seat=off + rerank=off | C2 FTS5 trigram BM25 | 47.78% / 0.3944 | 40.00% / 0.3319 | 47.78% / 0.4130 | 7 |
| seat=off + rerank=off | C3 项目关键词 | 82.22% / 0.5300 | 70.00% / 0.4376 | 83.33% / 0.5665 | 12 |
| seat=off + rerank=off | C4 混合检索 | 95.56% / 0.6715 | 93.33% / 0.6461 | 97.78% / 0.7315 | 4 |

## 表 E1-3 分领域 Gold Chunk Hit@5（seat=off + rerank=on）

| 领域 | C1 纯向量 | C2 FTS5 trigram BM25 | C3 项目关键词 | C4 混合检索 |
| --- | ---: | ---: | ---: | ---: |
| aftersale | 94.44% | 33.33% | 88.89% | 94.44% |
| common | 94.12% | 47.06% | 100.00% | 100.00% |
| finance | 100.00% | 50.00% | 87.50% | 100.00% |
| product | 80.95% | 61.90% | 76.19% | 85.71% |
| regulation | 100.00% | 44.44% | 94.44% | 100.00% |

## 表 E1-4 关键词席位实际效果

| 设置 | 条件 | 生效题数 | 返回含席位题数 | inserted 分布 | retained 分布 |
| --- | --- | ---: | ---: | --- | --- |
| seat=on + rerank=on | C1 纯向量 | 0 | 0 | 0×90 | 0×90 |
| seat=on + rerank=on | C2 FTS5 trigram BM25 | 0 | 0 | 0×90 | 0×90 |
| seat=on + rerank=on | C3 项目关键词 | 90 | 84 | 1×8, 2×82 | 0×6, 1×50, 2×34 |
| seat=on + rerank=on | C4 混合检索 | 90 | 84 | 1×8, 2×82 | 0×6, 1×48, 2×36 |
| seat=off + rerank=on | C1 纯向量 | 0 | 0 | 0×90 | 0×90 |
| seat=off + rerank=on | C2 FTS5 trigram BM25 | 0 | 0 | 0×90 | 0×90 |
| seat=off + rerank=on | C3 项目关键词 | 0 | 0 | 0×90 | 0×90 |
| seat=off + rerank=on | C4 混合检索 | 0 | 0 | 0×90 | 0×90 |
| seat=off + rerank=off | C1 纯向量 | 0 | 0 | 0×90 | 0×90 |
| seat=off + rerank=off | C2 FTS5 trigram BM25 | 0 | 0 | 0×90 | 0×90 |
| seat=off + rerank=off | C3 项目关键词 | 0 | 0 | 0×90 | 0×90 |
| seat=off + rerank=off | C4 混合检索 | 0 | 0 | 0×90 | 0×90 |

## 表 E1-5 配对比较

| 设置 | 比较 | 判分 | A Hit | B Hit | Hit Δpp | 胜/负/平 | McNemar p | MRR Δ [95% CI] |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| seat=on + rerank=on | C4 vs C1 | Gold Chunk | 92.22% | 93.33% | -1.11 | 2/3/85 | 1.000000 | -0.0206 [-0.0515, +0.0176] |
| seat=on + rerank=on | C4 vs C1 | Gold File | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | -0.0120 [-0.0389, +0.0185] |
| seat=on + rerank=on | C4 vs C1 | Matched Chunk | 98.89% | 100.00% | -1.11 | 0/1/89 | 1.000000 | -0.0002 [-0.0146, +0.0185] |
| seat=on + rerank=on | C4 vs C1 | Evidence Text | 100.00% | 100.00% | +0.00 | 0/0/90 | 1.000000 | -0.0037 [-0.0093, +0.0000] |
| seat=on + rerank=on | C4 vs C1 | Fused Gold Chunk Coverage | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | — |
| seat=on + rerank=on | C4 vs C1 | Raw Top-30 Gold Chunk Recall | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | — |
| seat=off + rerank=on | C4 vs C1 | Gold Chunk | 95.56% | 93.33% | +2.22 | 2/0/88 | 0.500000 | +0.0133 [-0.0011, +0.0406] |
| seat=off + rerank=on | C4 vs C1 | Gold File | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | +0.0111 [+0.0000, +0.0333] |
| seat=off + rerank=on | C4 vs C1 | Matched Chunk | 100.00% | 100.00% | +0.00 | 0/0/90 | 1.000000 | +0.0069 [-0.0017, +0.0222] |
| seat=off + rerank=on | C4 vs C1 | Evidence Text | 100.00% | 100.00% | +0.00 | 0/0/90 | 1.000000 | +0.0000 [+0.0000, +0.0000] |
| seat=off + rerank=on | C4 vs C1 | Fused Gold Chunk Coverage | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | — |
| seat=off + rerank=on | C4 vs C1 | Raw Top-30 Gold Chunk Recall | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | — |
| seat=off + rerank=on | C4 vs C2 | Gold Chunk | 95.56% | 47.78% | +47.78 | 43/0/47 | 1.504e-10 | +0.3757 [+0.2819, +0.4711] |
| seat=off + rerank=on | C4 vs C2 | Gold File | 100.00% | 66.67% | +33.33 | 30/0/60 | 1.192e-07 | +0.3176 [+0.2204, +0.4194] |
| seat=off + rerank=on | C4 vs C2 | Matched Chunk | 100.00% | 55.56% | +44.44 | 40/0/50 | 6.984e-10 | +0.3961 [+0.2957, +0.5015] |
| seat=off + rerank=on | C4 vs C2 | Evidence Text | 100.00% | 64.44% | +35.56 | 32/0/58 | 4.251e-08 | +0.3556 [+0.2556, +0.4667] |
| seat=off + rerank=on | C4 vs C2 | Fused Gold Chunk Coverage | 100.00% | 48.89% | +51.11 | 46/0/44 | 3.247e-11 | — |
| seat=off + rerank=on | C4 vs C2 | Raw Top-30 Gold Chunk Recall | 100.00% | 48.89% | +51.11 | 46/0/44 | 3.247e-11 | — |
| seat=off + rerank=on | C4 vs C3 | Gold Chunk | 95.56% | 88.89% | +6.67 | 7/1/82 | 0.070312 | +0.0272 [-0.0046, +0.0657] |
| seat=off + rerank=on | C4 vs C3 | Gold File | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | +0.0046 [-0.0231, +0.0407] |
| seat=off + rerank=on | C4 vs C3 | Matched Chunk | 100.00% | 92.22% | +7.78 | 7/0/83 | 0.015625 | +0.0350 [-0.0033, +0.0800] |
| seat=off + rerank=on | C4 vs C3 | Evidence Text | 100.00% | 97.78% | +2.22 | 2/0/88 | 0.500000 | +0.0311 [+0.0000, +0.0733] |
| seat=off + rerank=on | C4 vs C3 | Fused Gold Chunk Coverage | 100.00% | 91.11% | +8.89 | 8/0/82 | 0.007812 | — |
| seat=off + rerank=on | C4 vs C3 | Raw Top-30 Gold Chunk Recall | 100.00% | 91.11% | +8.89 | 8/0/82 | 0.007812 | — |
| seat=off + rerank=off | C4 vs C1 | Gold Chunk | 81.11% | 73.33% | +7.78 | 12/5/73 | 0.143463 | +0.0441 [-0.0130, +0.1024] |
| seat=off + rerank=off | C4 vs C1 | Gold File | 95.56% | 88.89% | +6.67 | 8/2/80 | 0.109375 | +0.0967 [+0.0380, +0.1561] |
| seat=off + rerank=off | C4 vs C1 | Matched Chunk | 93.33% | 91.11% | +2.22 | 6/4/80 | 0.753906 | +0.0178 [-0.0411, +0.0728] |
| seat=off + rerank=off | C4 vs C1 | Evidence Text | 97.78% | 95.56% | +2.22 | 4/2/84 | 0.687500 | +0.0387 [-0.0124, +0.0844] |
| seat=off + rerank=off | C4 vs C1 | Fused Gold Chunk Coverage | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | — |
| seat=off + rerank=off | C4 vs C1 | Raw Top-30 Gold Chunk Recall | 100.00% | 98.89% | +1.11 | 1/0/89 | 1.000000 | — |
| rerank=on: seat 对照 | C4 seat=on vs seat=off | Gold Chunk | 92.22% | 95.56% | -3.33 | 0/3/87 | 0.250000 | -0.0339 [-0.0596, -0.0124] |
| rerank=on: seat 对照 | C4 seat=on vs seat=off | Gold File | 100.00% | 100.00% | +0.00 | 0/0/90 | 1.000000 | -0.0231 [-0.0426, -0.0065] |
| rerank=on: seat 对照 | C4 seat=on vs seat=off | Matched Chunk | 98.89% | 100.00% | -1.11 | 0/1/89 | 1.000000 | -0.0070 [-0.0157, +0.0009] |
| rerank=on: seat 对照 | C4 seat=on vs seat=off | Evidence Text | 100.00% | 100.00% | +0.00 | 0/0/90 | 1.000000 | -0.0037 [-0.0093, +0.0000] |
| rerank=on: seat 对照 | C3 seat=on vs seat=off | Gold Chunk | 86.67% | 88.89% | -2.22 | 0/2/88 | 0.500000 | -0.0135 [-0.0252, -0.0039] |
| rerank=on: seat 对照 | C3 seat=on vs seat=off | Gold File | 98.89% | 98.89% | +0.00 | 0/0/90 | 1.000000 | -0.0065 [-0.0167, +0.0037] |
| rerank=on: seat 对照 | C3 seat=on vs seat=off | Matched Chunk | 92.22% | 92.22% | +0.00 | 0/0/90 | 1.000000 | -0.0037 [-0.0093, +0.0000] |
| rerank=on: seat 对照 | C3 seat=on vs seat=off | Evidence Text | 97.78% | 97.78% | +0.00 | 0/0/90 | 1.000000 | -0.0004 [-0.0078, +0.0093] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Gold Chunk | 95.56% | 81.11% | +14.44 | 14/1/75 | 0.000977 | +0.3065 [+0.2356, +0.3800] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Gold File | 100.00% | 95.56% | +4.44 | 4/0/86 | 0.125000 | +0.2183 [+0.1524, +0.2887] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Matched Chunk | 100.00% | 93.33% | +6.67 | 6/0/84 | 0.031250 | +0.2833 [+0.2133, +0.3533] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Evidence Text | 100.00% | 97.78% | +2.22 | 2/0/88 | 0.500000 | +0.2519 [+0.1926, +0.3130] |
| seat=off: rerank 对照 | C4 rerank=on vs off | Fused Gold Chunk Coverage | 100.00% | 100.00% | +0.00 | 0/0/90 | 1.000000 | — |
| seat=off: rerank 对照 | C4 rerank=on vs off | Raw Top-30 Gold Chunk Recall | 100.00% | 100.00% | +0.00 | 0/0/90 | 1.000000 | — |

## 表 E1-6 受控条件 `seat=off + rerank=on` 下 Gold Chunk 逐题差异

| 题号 | 领域 | 问题 | C4 Gold Chunk 排名 | C1 Gold Chunk 排名 | 差异 |
| --- | --- | --- | ---: | ---: | --- |
| v2-com-c04 | common | 公司 A 股上市年份与 H 股上市年份相差多少年？ | 1 | 未命中 | C4 命中 |
| v2-pro-m04 | product | SC-400 的单体能量密度、热箱测试条件与结果、计划小批量装车时间分别是什么？ | 4 | 未命中 | C4 命中 |

## 结论

- `Gold Chunk`：C4 95.56% vs C1 93.33%，差 +2.22 个百分点；McNemar p=0.500000（不显著）；MRR 差 +0.0133，95% CI [-0.0011, +0.0406]。
- `Gold File`：C4 100.00% vs C1 98.89%，差 +1.11 个百分点；McNemar p=1.000000（不显著）；MRR 差 +0.0111，95% CI [+0.0000, +0.0333]。
- `Matched Chunk`：C4 100.00% vs C1 100.00%，差 +0.00 个百分点；McNemar p=1.000000（不显著）；MRR 差 +0.0069，95% CI [-0.0017, +0.0222]。
- `Evidence Text`：C4 100.00% vs C1 100.00%，差 +0.00 个百分点；McNemar p=1.000000（不显著）；MRR 差 +0.0000，95% CI [+0.0000, +0.0000]。
- 主结论以 Gold Chunk 为准；Matched Chunk/Evidence Text 仅用于解释命中来源。
- 未修正多重比较；90 条 test 样本下，逐题差异和效应量优先于单看 p 值。
- 延迟为单轮诊断记录，本报告不据此下性能结论。

## 原始结果

- JSONL：`docs/experiments/e1/results.jsonl`
