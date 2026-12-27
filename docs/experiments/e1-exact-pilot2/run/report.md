# E1 精确匹配 pilot 结果

## 协议

- 独立 pilot2 collection `e1_exact_pilot2_v1`；13 篇文档 / **102 chunks**；不写主库。
- 5 篇基础文档 + 7 篇干扰文档（区域型号、历史备件、供应商归档、旧版制度、术语别名、项目合同、历史财务表）。
- 26 题：18 道 exact（12 code/ID + 6 numeric），8 道 semantic。
- C1 vector / C2 FTS5 trigram BM25 / C3 project keyword / C4 hybrid；seat off，rerank on。
- 主判据：Gold Chunk Hit@5；辅助：Raw Top-30、Fused Coverage、MRR。

## 总体与子集

| 条件 | 子集 | N | Hit@5 | MRR | Raw Top-30 | Fused Coverage |
|:--|:--|--:|--:|--:|--:|--:|
| vector | overall | 26 | 96.15% | 0.8462 | 100.00% | 100.00% |
| vector | exact | 18 | 100.00% | 0.9074 | 100.00% | 100.00% |
| vector | semantic | 8 | 87.50% | 0.7083 | 100.00% | 100.00% |
| bm25 | overall | 26 | 84.62% | 0.7821 | 88.46% | 88.46% |
| bm25 | exact | 18 | 100.00% | 0.9074 | 100.00% | 100.00% |
| bm25 | semantic | 8 | 50.00% | 0.5000 | 62.50% | 62.50% |
| keyword | overall | 26 | 96.15% | 0.8462 | 100.00% | 100.00% |
| keyword | exact | 18 | 100.00% | 0.9074 | 100.00% | 100.00% |
| keyword | semantic | 8 | 87.50% | 0.7083 | 100.00% | 100.00% |
| hybrid | overall | 26 | 96.15% | 0.8462 | 100.00% | 100.00% |
| hybrid | exact | 18 | 100.00% | 0.9074 | 100.00% | 100.00% |
| hybrid | semantic | 8 | 87.50% | 0.7083 | 100.00% | 100.00% |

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
| pil-sem-02 | ✓ | ✓ | 3 | 3 | tie |
| pil-sem-03 | ✓ | ✓ | 3 | 3 | tie |
| pil-sem-04 | ✓ | ✓ | 1 | 1 | tie |
| pil-sem-05 | × | × | — | — | tie |
| pil-sem-06 | ✓ | ✓ | 1 | 1 | tie |
| pil-sem-07 | ✓ | ✓ | 1 | 1 | tie |
| pil-sem-08 | ✓ | ✓ | 1 | 1 | tie |

## 判读

- 这是 26 题 pilot2，只用于判断“精确匹配子集是否有 hybrid 信号”，不做显著性/生产泛化结论。
- 如果 C4 在 exact 子集上比 C1 多命中 ≥3 题、且 semantic 不下降，才值得扩到 v2。
- 如果 C4 exact 优势 <2 题，或 semantic 明显下降，不进入 v2，改用条件路由/案例研究。

## Pilot2 结果诊断（重要）

pilot2 加了 7 篇干扰文档、把语料扩到 102 chunks，但结果仍然是：

- exact 子集：vector / keyword / hybrid 全部 18/18，BM25 也 18/18；
- vector raw Top-30 在 exact 子集仍是 100%；
- C4 vs C1、C4 vs C3 均为 0 胜 / 0 负 / 26 平；
- 目标块在 vector/keyword/hybrid 的排名完全相同（多数 rank 1，最多 rank 3）。

说明：

1. **bge-m3 对精确型号/证书号/条款号的编码能力比预期强**；加相似编码的干扰文档，并没有让目标块掉出 vector raw Top-30。
2. 102 chunks 虽然大于 top30，但精确 token 的判别性仍然很强，vector 能直接命中；RRF 没有可补的缺口。
3. 这不是“hybrid 一定无效”，而是“在这类精确标识符题上，当前 embedding + reranker 已经足够”；继续靠加语料制造 hybrid 优势，会变成人为构造 vector 失败场景。
4. 唯一未命中仍是 `pil-sem-05`（“电池管理系统”别名没有召回 BMS-500），vector/keyword/hybrid 均未命中，与 RRF 无关。

**结论：pilot2 仍没有 hybrid 信号，不进入 v2。**  
如果还要继续验证 hybrid，下一步不应是继续加普通语料，而是先回答一个更具体的问题：  
**是否存在“语义相似但精确 token 不同、且 reranker 也救不回”的真实查询？**  
如果没有，论文应写成“hybrid 是可选能力，当前 bge-m3 + reranker 下精确匹配场景收益有限”，而不是强行追求显著。

## 产物

- `results.jsonl`：104 条逐题记录。
- `summary.json`：总体/子集/配对汇总。
- `metadata.json`：环境与索引版本。
