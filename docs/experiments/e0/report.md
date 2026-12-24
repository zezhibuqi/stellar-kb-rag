# E0 基线复现报告（qa_v2.1-clean）

## 数据与运行条件

- 测试集：`docs\experiments\datasets\qa_v2_clean_e1.json`（qa_v2.1-clean，90 条可回答检索题）
- 旧 75 题仅作 dev/regression，不进入本报告指标。
- 代码提交：`0083a02f8d04f530f03965a761598149ebccdf3c`
- 分支：`exp/e1-seat`
- 数据版本：22 docs / 865 chunks / keyword 865 / missing 0
- Embedding：`BAAI/bge-m3`
- Reranker：`BAAI/bge-reranker-v2-m3`
- LLM：未调用（配置值 `deepseek-flash`）
- 主判据：Gold Chunk，按 `(doc_id, chunk_id)` 精确匹配 `gold_chunks`
- 检索基线：`hybrid + rerank=on + seat_strategy=off`（生产默认基线）
- 运行命令：`python.exe backend/experiments/run_e0.py --golden 'docs\experiments\datasets\qa_v2_clean_e1.json' --legacy-results 'docs\experiments\e0\legacy_eval_results.jsonl' --out-dir 'docs\experiments\e0'`

## 表 E0-1 官方脚本与共享 harness 对账

| 管线 | Gold Chunk Hit@5 | Gold Chunk MRR@5 |
| --- | ---: | ---: |
| 官方 `eval.py` gold_chunk | 95.56% | 0.7933 |
| 共享 harness hybrid | 95.56% | 0.7822 |
| 差值 | +0.00 个百分点 | -0.0111 |

- 逐题胜/负/平：0/0/90
- 仅 harness 命中：0；仅官方脚本命中：0
- McNemar p：1.000000
- MRR 差 95% CI：[-0.0278, +0.0000]
- 验收阈值：|Hit 差| < 0.5 个百分点；当前绝对值 0.00，通过。

- 排名差异题：v2-fin-c01（官方第 1 名，harness 第 2 名）；v2-reg-c01（官方第 1 名，harness 第 2 名）。两套脚本分别独立调用在线 Reranker，命中集合与 Hit 不变，差异属于运行时排序波动，不是检索实现分叉。

## 表 E0-2 Clean test 基线

| 条件 | Gold Chunk Hit/MRR | Gold File Hit/MRR | Matched Chunk Hit/MRR | Evidence Text Hit/MRR | Fused Gold Chunk Coverage | Raw Top-30 Gold Chunk Recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| C1 纯向量 | 93.33% / 0.7800 | 98.89% / 0.8787 | 100.00% / 0.9226 | 100.00% / 0.9833 | 98.89% | 98.89% |
| C4 混合检索 | 95.56% / 0.7822 | 100.00% / 0.8787 | 100.00% / 0.9294 | 100.00% / 0.9833 | 100.00% | 100.00% |

## 表 E0-3 分领域 Gold Chunk Hit@5

| 领域 | 题数 | C1 纯向量 | C4 混合检索 |
| --- | ---: | ---: | ---: |
| aftersale | 18 | 94.44% | 94.44% |
| common | 17 | 94.12% | 100.00% |
| finance | 16 | 100.00% | 100.00% |
| product | 21 | 80.95% | 85.71% |
| regulation | 18 | 100.00% | 100.00% |

## 口径说明

- Gold Chunk 是本实验主判据，直接匹配标注中的 `(doc_id, chunk_id)`。
- Gold File 为文件级辅助判据；Matched Chunk 与 Evidence Text 使用 `answer_must_contain`，分别对应原始命中块与展开证据，仅作辅助。
- Raw Top-30 Gold Chunk Recall 按各通道前 30 条原始行判断；Fused Gold Chunk Coverage 按 RRF 去重融合候选判断。

## 原始结果

- harness JSONL：`docs/experiments/e0/results.jsonl`
- 官方逐题 JSONL：`docs/experiments/e0/legacy_eval_results.jsonl`
