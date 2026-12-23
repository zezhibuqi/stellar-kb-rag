# E1 复核审计

## 范围

- 复核对象：`exp/harness @ a6f6a79` 的旧 E1 归档。
- 修复版本：`exp/harness @ fcf81b8`。
- 只读复核先于代码修改；下表旧代码行号均指 `a6f6a79`。
- 数据：22 docs / 865 chunks / FTS5 865 / missing 0；75 条 Golden Set，5 领域 ×15。

## 结论总表

| 状态 | R1–R9 | 第 2 节 9 条线索 |
| --- | --- | --- |
| 已确认 | R1、R2、R3、R4、R5、R6、R7、R8、R9 | 1、2、3、5、6、7、9 |
| 已推翻 | 无 | 无 |
| 待确认/需修订 | 无 | 4（范围表述需修订）、8（精确 Jaccard 数值未复现，定性结论成立） |

## 一、R1–R9 代码事实

| 编号 | 状态 | 旧代码位置 | 结论 |
| --- | --- | --- | --- |
| R1 | 已确认 | `backend/experiments/runner.py:26-31`；`backend/agent_tools.py:210-215` | C4 只融合 `vector + project_keyword` 两路；经典 FTS5 BM25 仅用于 C2，不参与 C4。新原始通道记录也显示 C4 只有 `vector` 与 `project_keyword`。 |
| R2 | 已确认 | `backend/agent_tools.py:58-74`；`backend/config.py:79-84` | RRF 为 k=60、等权、`top_n=30`，融合键是 `(doc_id, start_line)`。单通道也会因同键去重使 fused 少于 30：旧/新数据一致，C1 有 48/75 少于 30（最小 12），C2 55/75（最小 0、P50=2），C3 55/75（最小 1、P50=24），C4 8/75（最小 17）。 |
| R3 | 已确认 | `backend/agent_tools.py:93-115,236-246` | 旧代码仅在 `rerank=True` 且模式为 `hybrid/keyword` 时调用 `interleave_keyword_hits`；C1 纯向量、C2 BM25 没有该步骤，四条件下游不一致。 |
| R4 | 已确认 | `backend/agent_tools.py:29-55,103-114,190-203`；`backend/config.py:85-87` | `_candidate()` 未接收 `matched_term`，`keyword_rows` 的 `matched_term` 被丢弃；`interleave_keyword_hits` 只有一个 `""` 分组，最多只能选 1 条，配置的 `AGENT_KEYWORD_RESERVED=2` 静默失效。75 题关键词均非空，旧归档中第 2 位仍保留为该席位的有 61/75 题。 |
| R5 | 已确认 | `backend/chroma_store.py:138-175`；`backend/config.py:62-63` | `text` 是按父章节/整表行区间从 `source_content` 展开的内容，最大 3000 字符，超限时以命中行为中心向两侧补整行；`matched_text` 保留最初命中的 chunk。 |
| R6 | 已确认 | `backend/agent_tools.py:236-246` | 旧实现 `rerank=False` 时直接 `ordered=documents`，不会调用关键词席位，因此 `rerank=off` 与 `rerank=on` 不能直接比较席位效果。复核矩阵把 `rerank=off` 固定为 `seat=off`。返回少于 5 条的情况：C2 41/75、C3 4/75、C1/C4 0/75。 |
| R7 | 已确认 | `backend/experiments/runner.py:153-164`；`backend/experiments/metrics.py:9-28`；`docs/golden_set.json` | 旧 `hit` 只匹配返回证据的 `text`；旧 `recall_at_30` 只匹配融合候选的 `matched_text`。Golden Set 只有 `domain/question/answer_must_contain/source_file`，没有 gold doc_id 或 chunk_id。 |
| R8 | 已确认 | `backend/experiments/metrics.py:103-129`；`backend/experiments/report.py:106-129`；`backend/experiments/stats.py:9-43` | 旧表“胜/负/平”按 reciprocal rank 比较，而“仅 X 命中”和 McNemar 按二值 Hit 比较，口径混用且未注明。McNemar 在 discordant≤25 时用精确二项检验，超过 25 时用连续性校正卡方。 |
| R9 | 已确认 | `backend/experiments/runner.py:74-119,139-151,195-205,227-240` | 旧 `reranker_model` 为硬编码；不调用 LLM 仍把配置中的 `deepseek-flash` 写成 `model`；`timings.retrieval_ms` 覆盖 Embedding/关键词/RRF/重排/展开全链路；错误记录先 append 后立即 raise，调用方拿不到该记录，未落盘。旧 `--limit` 直接截取 `golden[:limit]`，在按领域排序的题库上只会取到 finance。 |

## 二、简报 9 条线索核验

| 线索 | 状态 | 证据 |
| --- | --- | --- |
| 1. C4 是两路，不含经典 BM25 | 已确认 | 源码与旧/新原始结果一致；C4 只有 vector + project_keyword。 |
| 2. C3/C4 有席位，C1/C2 没有 | 已确认 | 旧代码路径即如此，属于下游不一致。复核矩阵新增统一 `keyword_seat` 开关，C1/C2 上该开关自然无作用（effective=0）。 |
| 3. `matched_term` 丢失，固定只插 1 条在 Top-5 第 2 位 | 已确认 | `_candidate()` 丢字段，`by_term` 恒为单组；75 题关键词均非空，实际 reserved 数恒为 1，插入位置为有序列表第 2 位。旧归档中因证据去重，最终仍有 61/75 题第 2 位是该首行。修复后最多按最稀有词插 2 条：C4 的 inserted 分布为 1×24、2×51，最终返回中检测到席位 73/75；retained 分布为 0×2、1×43、2×30。 |
| 4. 席位+展开制造 gs-032/033/039 三个假命中 | 待确认/需修订（事实确认、范围需修订） | 三题在旧归档中确实都是“第 2 位席位 `matched_text` 不含答案，但展开 `text` 含答案”。但同类席位 only-expand 实际有 6 题：gs-032/033/035/039/055/072；其中 gs-032 另有真实 matched 命中排第 4，因此“假命中”应精确表述为“首位文本命中来自席位展开”。旧 C4 对 C1 的文本胜场中只有 gs-033 属于此机制。修复为 2 席位后，C4 相对 seat=off 仅新增 gs-033 的文本命中（Matched 不变）。 |
| 5. RRF 截断丢掉 gs-019 的向量高排名答案 | 已确认 | 旧 JSONL 只保存融合候选：向量候选去重后 doc 40 排第 11，hybrid 中不存在，无法从旧文件直接验证“原始第 27”。新落盘的原始通道行确认：vector 原始第 27、单路融合去重后第 11；hybrid 的 vector 原始行仍含第 27，但融合 Top-30 没有 doc 40，最终漏命中。 |
| 6. `Recall@30` 名不副实 | 已确认 | `candidates` 是 RRF 后按 `(doc_id, start_line)` 去重的集合，不是 30 个独立 chunk。分布：C1 48/75 少于 30（min=12），C2 55/75（min=0），C3 55/75（min=1），C4 8/75（min=17）。已改名为 Candidate Answer Coverage。 |
| 7. 用 `matched_text` 重算后 C4 vs C1 为 1/1/73 | 已确认 | 旧归档重算：Matched 双方 94.67%，MRR 0.8456 vs 0.8644，1 胜/1 负/73 平；Text 为 2/1/72。新受控 `seat=off + rerank=on`：Matched 双方 94.67%，MRR 0.8578 vs 0.8644，1/1/73，p=1.000000；Text 双方 96.00%，MRR 0.8982 vs 0.9049，1/1/73，p=1.000000。 |
| 8. 三通道候选 Jaccard 约 0.118/0.276/0.265 | 待确认（精确数值未复现；定性成立） | “通道并不同质”成立；但简报未给出集合与空集处理定义，三个精确数字未能复现。显式定义下：旧融合候选（含空集平均）vector-BM25=0.0759、vector-keyword=0.1646、BM25-keyword=0.2465；新原始 Top-30（含空集平均）=0.0739/0.1524/0.1980。数值随集来源和是否排除空集变化，不能把简报近似值当精确定值。 |
| 9. 展开抬高绝对 Hit | 已确认 | 旧归档 `text` 命中但 `matched_text` 未命中的题数：C1=1、C2=14、C3=8、C4=2。新受控 `seat=off + rerank=on`：1/14/8/1；固定 rerank=on 且 seat=on 时 C4 为 2（新增 gs-033 来自席位展开）。 |

## 三、最小修正

- `_candidate()` 保留 `matched_term/source_channel`；`rrf_fuse()` 保留 `rrf_score/source_channels/rrf_key`。
- `interleave_keyword_hits()` 按词分组、按命中数从少到多选词，按配置最多插入 2 个席位，并标记 `keyword_seat/keyword_seat_order`。
- `build_knowledge_search()`、`rag`、`eval.py` 增加 `keyword_seat` 开关，默认开启；`rerank=False` 时席位必然不生效。
- 实验 JSONL 增加原始通道行、RRF 分数/排名、去重键、席位 inserted/retained、三套显式判分、正确候选数分布。
- `source_file` 匹配作为文档级主判据，`answer_must_contain` 在 `text/matched_text` 上的匹配作为辅助判据；Golden Set 无 chunk 级金标准，报告已明确声明。
- 错误记录不再丢失：单题异常写入 JSONL 后停止当前条件，脚本逐条件增量落盘。
- `--limit` 改为按领域轮转抽样并保留原始 `gs-###` 编号。

## 四、最终归因

在统一 `seat=off + rerank=on` 后：

- C4 相对 C1 的 **Matched Chunk Hit** 为 94.67% vs 94.67%，差 0.00pp，McNemar p=1.000000；MRR 差 -0.0067，95% CI [-0.0400, +0.0200]。
- **Evidence Text Hit** 为 96.00% vs 96.00%，差 0.00pp，p=1.000000；MRR 差 -0.0067，95% CI [-0.0400, +0.0200]。
- **Gold File Hit** 为 96.00% vs 94.67%，差 +1.33pp，p=1.000000；MRR 差 0.0000，95% CI [-0.0333, +0.0267]。
- **Candidate Answer Coverage** 为 94.67% vs 98.67%，差 -4.00pp。

因此，“混合≈纯向量”在统一口径下仍然成立，但不是因为三通道同质：在 75 条简单/中等检索题上接近天花板，同时 RRF Top-30 截断会挤掉少量向量候选。旧 `seat=on` 的 +1.33pp Text Hit 中包含 1 题仅靠席位展开获得的文本命中；该增益不体现为 Matched Chunk 命中提升。

完整表图和逐题结果见同目录 `report.md`、`results.jsonl`。
