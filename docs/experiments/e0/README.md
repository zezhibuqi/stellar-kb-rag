# E0 基线复现（qa_v2.1-clean）

## 目的

在冻结的 `qa_v2_clean_e1.json`（90 条）上，用 Gold Chunk 主判据核对官方
`eval.py` 与共享 harness 的一致性，并记录 C1 纯向量基线。

## 实验条件

- 代码提交：`36dea871dce59209584a8022967cfcb7681fd298`
- 数据：`qa_v2.1-clean`，22 docs / 865 chunks / keyword 865 / missing 0
- 查询角色：`admin`
- Embedding：`BAAI/bge-m3`
- Reranker：`BAAI/bge-reranker-v2-m3`
- LLM：未调用
- 主判据：Gold Chunk `(doc_id, chunk_id)` 精确匹配

## 运行命令

```powershell
.\.venv\Scripts\python.exe backend\eval.py `
  --golden docs\experiments\datasets\qa_v2_clean_e1.json `
  --report docs\experiments\e0\旧版评测报告.md `
  --out docs\experiments\e0\legacy_eval_results.jsonl `
  --data-version "qa_v2.1-clean" `
  --retrieval-mode hybrid --rerank on --keyword-seat off --seat-strategy off `
  --scoring gold_chunk

.\.venv\Scripts\python.exe backend\experiments\run_e0.py `
  --golden docs\experiments\datasets\qa_v2_clean_e1.json `
  --legacy-results docs\experiments\e0\legacy_eval_results.jsonl `
  --out-dir docs\experiments\e0
```

## 结果

- 官方 `eval.py` gold_chunk（seat off）：Hit@5 95.56%，MRR@5 0.7933。
- 共享 harness hybrid（seat off）：Hit@5 95.56%，MRR@5 0.7822。
- Hit@5 逐题完全一致（0/0/90）；MRR 差 -0.0111，仅因 `v2-fin-c01`、
  `v2-reg-c01` 在两次独立在线 Reranker 调用中由第 1 名变为第 2 名。
- C1 纯向量：Gold Chunk Hit@5 93.33%，MRR@5 0.7800。

## 产物

- `legacy_eval_results.jsonl`：官方逐题结果（90 条）。
- `旧版评测报告.md`：官方 `eval.py` 生成的旧版评测报告。
- `results.jsonl`：harness hybrid 与 vector（180 条）。
- `metadata.json`：代码、数据与检索配置。
- `实验报告.md`：对账、基线和分领域表。
