# E1 精确匹配 pilot 结果

## 协议

- 独立 pilot collection `e1_exact_pilot_v1`；5 篇文档 / 30 chunks；不写主库。
- 26 题：18 道 exact（12 code/ID + 6 numeric），8 道 semantic。
- C1 vector / C2 FTS5 trigram BM25 / C3 project keyword / C4 hybrid；seat off，rerank on。
- 主判据：Gold Chunk Hit@5；辅助：Raw Top-30、Fused Coverage、MRR。

## 总体与子集

| 条件 | 子集 | N | Hit@5 | MRR | Raw Top-30 | Fused Coverage |
|:--|:--|--:|--:|--:|--:|--:|
| vector | overall | 26 | 96.15% | 0.8590 | 100.00% | 100.00% |
| vector | exact | 18 | 100.00% | 0.9074 | 100.00% | 100.00% |
| vector | semantic | 8 | 87.50% | 0.7500 | 100.00% | 100.00% |
| bm25 | overall | 26 | 84.62% | 0.7821 | 88.46% | 88.46% |
| bm25 | exact | 18 | 100.00% | 0.9074 | 100.00% | 100.00% |
| bm25 | semantic | 8 | 50.00% | 0.5000 | 62.50% | 62.50% |
| keyword | overall | 26 | 96.15% | 0.8590 | 100.00% | 100.00% |
| keyword | exact | 18 | 100.00% | 0.9074 | 100.00% | 100.00% |
| keyword | semantic | 8 | 87.50% | 0.7500 | 100.00% | 100.00% |
| hybrid | overall | 26 | 96.15% | 0.8590 | 100.00% | 100.00% |
| hybrid | exact | 18 | 100.00% | 0.9074 | 100.00% | 100.00% |
| hybrid | semantic | 8 | 87.50% | 0.7500 | 100.00% | 100.00% |

## 配对差异（Gold Chunk Hit@5）

| 比较 | 左胜 | 右胜 | 平 |
|:--|--:|--:|--:|
| C4_vs_C1 | 0 | 0 | 26 |
| C4_vs_C3 | 0 | 0 | 26 |
| C3_vs_C1 | 0 | 0 | 26 |

### C4 vs C1 逐题差异（exact）

| 题号 | C4 | C1 | C4 rank | C1 rank | 差异 |
|:--|:--|:--|--:|--:|:--|
| pil-ex-01 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-02 | ✓ | ✓ | 2 | 2 | tie |
| pil-ex-03 | ✓ | ✓ | 3 | 3 | tie |
| pil-ex-04 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-05 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-06 | ✓ | ✓ | 2 | 2 | tie |
| pil-ex-07 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-08 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-09 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-10 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-11 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-12 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-13 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-14 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-15 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-16 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-17 | ✓ | ✓ | 1 | 1 | tie |
| pil-ex-18 | ✓ | ✓ | 1 | 1 | tie |

### C4 vs C1 逐题差异（semantic）

| 题号 | C4 | C1 | C4 rank | C1 rank | 差异 |
|:--|:--|:--|--:|--:|:--|
| pil-sem-01 | ✓ | ✓ | 1 | 1 | tie |
| pil-sem-02 | ✓ | ✓ | 2 | 2 | tie |
| pil-sem-03 | ✓ | ✓ | 2 | 2 | tie |
| pil-sem-04 | ✓ | ✓ | 1 | 1 | tie |
| pil-sem-05 | × | × | — | — | tie |
| pil-sem-06 | ✓ | ✓ | 1 | 1 | tie |
| pil-sem-07 | ✓ | ✓ | 1 | 1 | tie |
| pil-sem-08 | ✓ | ✓ | 1 | 1 | tie |

## 判读

- 这是 26 题 pilot，只用于判断“精确匹配子集是否有 hybrid 信号”，不做显著性/生产泛化结论。
- 如果 C4 在 exact 子集上比 C1 多命中 ≥3 题、且 semantic 不下降，才值得扩到 v2。
- 如果 C4 exact 优势 <2 题，或 semantic 明显下降，不进入 v2，改用条件路由/案例研究。

## Pilot 设计限制（重要）

本 pilot **没有观察到 hybrid 信号**，但也不能据此判定 hybrid 无效，原因是 pilot 本身无法区分通道：

- 语料只有 30 chunks，而 vector 检索 `AGENT_RETRIEVE_K=30`、fusion top=30；**raw Top-30 等于整个语料库**，所有通道都能看到全部 chunk，候选生成阶段没有竞争。
- 18 道 exact 题的目标块都在唯一文档/唯一 chunk 中，bge-m3 能直接编码型号/编号；BM25 也 18/18，说明题目太“干净”。
- 因此 exact 子集 vector/keyword/hybrid 全部 18/18，排名也完全相同；唯一未命中的 `pil-sem-05` 是“电池管理系统”别名没有召回 BMS-500，与 hybrid 无关。
- 这个 pilot 只能说明：**在 5 篇/30 chunks 的小库里，精确匹配题不需要 hybrid**；不能说明在更大、更多相似编码干扰的库里 hybrid 是否有用。

要真正测试 hybrid，至少需要：

1. 语料 >100 chunks（最好 8~12 篇），且有大量相似型号/编码/数字的干扰文档；
2. 目标 chunk 在 vector raw Top-30 之外、但在 keyword Top-80 之内；
3. 每题记录 vector/keyword/hybrid 的 raw rank，而不只看最终 Hit@5；
4. exact 题不要都落在唯一 chunk 上，要制造“语义相似但编码不同”的竞争。

**结论：不进入 v2。** 如果继续，应先做 pilot-2（更大、有干扰项），而不是直接扩主库；否则会重复“所有通道都满分”的结果。

## 产物

- `results.jsonl`：104 条逐题记录。
- `summary.json`：总体/子集/配对汇总。
- `metadata.json`：环境与索引版本。
