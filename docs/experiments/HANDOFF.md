# 论文实验交接文档

> 历史快照说明：本文记录的是 2026-12-25 的 E3 后交接状态。随后 E2、E4、E5
> 已完成并合并；当前实验清单与结论以 `docs/experiments/README.md`、各实验目录和
> Git 历史为准，不要按本文末尾的旧“下一步”继续排期。
>
> 更新时间：2026-12-25
> 交接状态：E0、E1、E1-S、E3（pilot）、E3-R（附录工程诊断）、E3-A、E3-B
> 均已完成；`exp/e3-trigger` 已合并并推送 main。下一步直接新开
> `exp/e2-mode-compare` 进入 **E2**。

## 1. 新会话的第一件事

先完整阅读以下文件，再开始写代码或跑实验：

1. 本文件：`docs/experiments/HANDOFF.md`
2. 实施清单：`F:\Obsidian\Obsidian_Maven\论文\论文撰写资料\论文实验清单-实施版.md`
3. 数据冻结说明：`docs/experiments/datasets/manifest_clean.json`
4. 项目术语：`CONTEXT.md`
5. 相关 ADR：`docs/adr/`，尤其是 0008、0009、0010、0012

清单中的推荐顺序是：

```text
E0 → E1 → E1-S → E3 → E2 → E4 → E5
```

前三项以及完整 E3 系列已经完成并合并 main。后续按 **E2 → E4 → E5（可选）**
推进；新会话直接从当前 main 新开独立实验分支 `exp/e2-mode-compare`，不要再重跑
或“修复”冻结 E3 来制造显式依赖。

## 2. 当前仓库状态

- 工作目录：`D:\Code_Maven\Project\stellar-kb-rag`
- 分支：`main`
- E3 合并提交：`8dd9ac0`（`--no-ff` 合并 `exp/e3-trigger`，已推送 origin/main）
- 交接时 main 应包含本文件后续的文档提交；新会话以 `git rev-parse HEAD` 和
  `git status --short --branch` 为准
- 工作区：干净，已推送远端
- 测试验证：以本次运行 `pytest backend/tests -q` 的实际结果为准；用例数会随开发变化，
  不在交接文档中固定。

常用验证：

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
```

Git 提交信息沿用中文风格。实验在独立分支进行，命名如 `exp/e3-trigger`、
`exp/e2-mode-compare`。只有用户要求时才合并/推送；合并使用 `--no-ff` 保留历史。

### 推送注意

本机 Git 配置了 `http://127.0.0.1:7897` 代理，GitHub TLS 有时会握手失败。
本次实测：清空代理的 `-c http.proxy= -c https.proxy=` 方式遇到 Connection reset，
随后使用本地代理直接 `git push origin main` 成功。可先尝试：

```powershell
git push origin main
```

若代理方式 TLS 失败，再在命令进程临时清空代理并重试；不要把重置后的代理或密钥写入
仓库/全局配置。

不要修改全局代理配置，也不要把 `.env`、API Key 打印到终端或文档。

## 3. 数据基线（已冻结）

### 3.1 版本关系

- `qa_v2.0` 原始文件位于 `docs/experiments/datasets/`，**不要修改**。
- 现行 test 是从它派生的 `qa_v2.1-clean`，冻结版本见 `manifest_clean.json`。
- `manifest_clean.json` SHA-256：
  `dd760c03ec63aef7682c8c2bd3319f99eeb2bd3c6e3006f7581374addc7491d0`
- 旧 75 题 `docs/golden_set.json` 仅用于 dev/regression 或门槛校准，
  **不进入 clean test 指标**。
- 生成/校验 clean 数据的脚本：`backend/experiments/build_qa_v2_clean.py`；
  冻结测试：`backend/tests/test_qa_v2_clean.py`。

### 3.2 Clean 视图

| 文件 | 数量 | 用途 |
| --- | ---: | --- |
| `qa_v2_clean.json` | 100 | 主集：40 multi_attribute、25 chain、15 table_numeric、10 single_hop、10 unanswerable |
| `qa_v2_clean_e1.json` | 90 | E1 检索：无 unanswerable |
| `qa_v2_clean_e2.json` | 99 | E2 答案级：89 可回答 + 10 unanswerable；排除 `v2-pro-c01` |
| `qa_v2_clean_e3.json` | 34 | E3：24 chain（正例）+10 single_hop（负例）；无 `v2-pro-c01` |
| `qa_v2_clean_e4.json` | 15 | E4：table_numeric |
| `permission_v1.json` | 40 | E5：5 角色 ×8；allow 23 / deny 13 / partial 4，原样保留 |

关键数据规则：

- 按事实级排除了 20 条 dev/test 重复的 single_hop；`v2-aft-s04` 保留。
- `v2-pro-c01` 因与增强模式规划示例 2 同实体链同目标属性：
  - E2/E3 排除；
  - E1 保留，并标记 `prompt_leakage_risk=true`、`llm_eligible=false`。
- 10 条 unanswerable 在 clean core/E2 中已统一：
  - `expected_behavior="refuse"`
  - `judge_rule="must_refuse"`
  - `required_all=[]`、`answer_must_contain=[]`、`gold_chunks=[]`
  - `source_file_role="scope_only"`、`gold_files_role="scope_only"`
  - `e1_eligible=false`、`e2_eligible=true`
- 125 个 `gold_chunks` 均已核对与当前 Chroma 的 `doc_id/chunk_id/start_line/parent_*` 一致。
- **clean test 冻结后不得调参、改题或为结果回填。需要调整时新增下一版本。**

## 4. 已完成实验与现行结论

### 4.1 E0（已完成）

文件：`docs/experiments/e0/report.md`、`results.jsonl`、`legacy_eval_results.jsonl`

现行生产基线为 `hybrid + rerank=on + seat_strategy=off`，90 题 Gold Chunk：

| 管线 | Hit@5 | MRR@5 |
| --- | ---: | ---: |
| 官方 `eval.py` | 95.56% | 0.7933 |
| 共享 harness hybrid | 95.56% | 0.7822 |
| harness vector | 93.33% | 0.7800 |

- 官方与 harness 的 Hit 逐题一致。
- MRR 差异来自 `v2-fin-c01`、`v2-reg-c01` 在两次独立在线 Reranker 调用中的
  排序波动；不是实现分叉。
- E0 的运行代码提交为 `0083a02`。

### 4.2 E1（已完成）

文件：`docs/experiments/e1/report.md`、`results.jsonl`、`metadata.json`

主判据为 **Gold Chunk Hit@5/MRR@5**：

- 来源：`gold_chunks` 的 `(doc_id, chunk_id)` 精确匹配。
- 辅助：Gold File、Matched Chunk（`answer_must_contain` 匹配 `matched_text`）、
  Evidence Text（展开 `text`）、Fused Coverage、Raw Top-30 Recall。
- 旧 75 题的 E0/E1/E1-recheck 归档已废弃并从当前工作树删除，只在 Git 历史中。

受控条件 `seat=off + rerank=on`：

| 条件 | Gold Chunk Hit@5 | MRR@5 | Fused Coverage |
| --- | ---: | ---: | ---: |
| C1 纯向量 | 93.33% | 0.7800 | 98.89% |
| C2 FTS5 trigram BM25 | 47.78% | 0.4176 | 48.89% |
| C3 项目关键词 | 88.89% | 0.7661 | 91.11% |
| C4 混合检索 | 95.56% | 0.7933 | 100.00% |

- C4 vs C1：Hit +2.22pp，McNemar p=0.500000，不显著；MRR 差 +0.0133，
  95% CI `[-0.0011, +0.0406]`。
- Reranker 对 C4 正收益显著：Hit +14.44pp，p=0.000977；MRR +0.3065。
- C4 候选覆盖率已 100%，检索瓶颈不在召回。

### 4.3 E1-S（已完成）

文件：`docs/experiments/e1-seat/report.md`、`results.jsonl`、`metadata.json`

- 执行方式：C4/C3 ×90 题各捕获一次 Reranker Top-12，S0–S5 离线纯函数回放。
- 门槛 `seat-gate-v1` 只在旧 75 题 dev 上校准：
  - 高 IDF 词 `df <= 8`；
  - 保护 `SC-\d+`、带单位数字、引号术语、高 IDF 完整词；
  - 排除宽泛词。
- S0 off / S1 legacy_early(2,4 无门槛) / S2 gated_early(2,4 有门槛) /
  S3 ungated_last(5 无门槛) / S4 gated_last(5 有门槛) / S5 extra_context(第6条)：

C4 结果：

| 策略 | Gold Chunk Hit@5 | MRR@5 | Gold Chunk in Context |
| --- | ---: | ---: | ---: |
| S0 off | 95.56% | 0.7933 | 95.56% |
| S1 legacy_early | 92.22% | 0.7724 | 92.22% |
| S2 gated_early | 94.44% | 0.7881 | 94.44% |
| S3 ungated_last | 94.44% | 0.7911 | 94.44% |
| S4 gated_last | 95.56% | 0.7933 | 95.56% |
| S5 extra_context | 95.56% | 0.7933 | 96.67% |

结论：

- **生产默认已改为 `keyword_seat=False / seat_strategy="off"`**。
- S1 稳定复现负收益；位置与门槛都能缓解，但 S4 在 C4 仅追平 S0，
  在 C3 低于 S0。
- S5 不改变自然 Top-5 与 Hit@5，C4 的 Gold Chunk in Context 提升到 96.67%，
  平均多注入约 388 字符；其答案级收益仍需 E2 验证。
- 不得写成“seat 设计本身无效”；正确表述是 legacy/当前语料与 Reranker 下无正收益。

## 5. 代码结构与关键实现

### 5.1 生产检索

- `backend/agent_tools.py`：知识检索工具、模式切换、候选/RRF/席位输出。
- `backend/keyword_index.py`：FTS5 trigram、项目关键词通道、经典 BM25、词频统计。
- `backend/seat_policy.py`：`seat-gate-v1`、S0–S5 策略、纯函数回放。
- `backend/rag.py`：标准模式入口；默认 `hybrid + rerank + seat off`。
- `backend/orchestrator.py`：增强模式编排；默认沿用 seat off。
- `backend/chroma_store.py`：Chroma 与证据单元展开/去重。

生产默认现在关闭 seat；`keyword_seat=True` 仅作为兼容开关映射为 `legacy_early`。
显式策略由 `seat_strategy` 控制。不要在生产默认中重新打开 seat。

### 5.2 实验 harness

- `backend/experiments/runner.py`：逐题检索记录、Gold Chunk 与辅助判分、原始通道、
  RRF 分数、席位审计。
- `backend/experiments/metrics.py`：Hit/MRR、分领域、候选覆盖、McNemar/bootstrap 输入。
- `backend/experiments/stats.py`：McNemar、bootstrap。
- `backend/experiments/report.py`：E0/E1/E1-S 报告生成。
- `backend/experiments/run_e0.py`：现行 seat off E0。
- `backend/experiments/run_e1.py`：E1 seat/rerank 矩阵。
- `backend/experiments/run_e1_seat.py`：一次 Reranker 捕获 + S0–S5 回放。
- `backend/eval.py`：支持 `answer_keyword / gold_file / gold_chunk` 判分。

### 5.3 运行网络与稳定性注意

- 真实 API：Embedding/Reranker 使用 SiliconFlow；LLM 当前默认 `deepseek-flash`。
  具体密钥只在 `.env`，不要输出。
- Reranker 有 TPM 限额：连续调用约 400 次量级会触发 `429 TPM limit reached`。
  大批量实验应降低速率/分批重试，错误记录必须落盘，不静默降级。
- 在线 Reranker 多次调用可能产生轻微排序波动。对比“同一重排结果”的策略时，
  必须先捕获一次再离线回放；不要为每个策略重复调用 Reranker。
- LLM/Embedding/Reranker 实际调用前确认 `/api/health` 与 API 配额。

## 6. E3 系列（已完成、已合并并推送）

### 6.0 最终有效结论（新会话优先阅读）

原始 E3 是 **pilot / manipulation-check failed**，不是显式依赖的论文证据：

- 24 条 `chain` 都是多事实并行或并行取数后计算；规划器 `depends_on=0`、chain 池 0。
- Before/After 实际都只走 coverage→gap；原 F1/准确率差异来自独立 LLM 波动。
- 原始 E3 不得用于写“After 提升”“显式依赖无效”或“触发能力差”。

有效证据来自重新设计后的两段实验：

1. **E3-A 固定 plan 机制实验（PASS）**
   - `docs/experiments/e3-a`；8 真依赖 +4 并行，固定首轮 fixture；无规划 LLM、gap、
     算术修复、LLM 响应缓存，第二跳与合成真实调用。
   - ChainOn 24/24（8 plan ×3）填实并命中第二跳证据、答案全 4 分；ChainOff 0/24；
     并行 chain 误触 0/12。门槛≥7/8，通过。
   - 成本：ChainOff 1.00 调用/1,933 tokens，ChainOn 1.67/4,936。
2. **E3-B controlled bridge corpus 正式实验**
   - `docs/experiments/e3-b-bridge`；独立诊断 collection
     `e3_b_bridge_diagnostic_v1`（46 docs/58 chunks），不写主库、不参与 E1/E2/E4/E5。
   - 14 真顺序依赖+12 并行+10 单跳；dev 108 次真实规划：稳定依赖 13/14、并行误建 0、
     单跳直答 10/10、首轮目标泄漏 0/14；达标后冻结并只跑一次 formal。
   - Formal 固定真实 plan 配对：真依赖 Before chain 0/14、gap 4 题、答案 4 分 2/14；
     After chain 14/14、答案 4 分 14/14。并行/单跳 chain 误触均 0；并行 gap 两条件相同。
   - 真依赖成本：Before 2.57 调用/3,623 tokens，After 3.71/5,726。
   - 只能作为 **controlled bridge corpus** 诊断结果，不与主 22 篇混表、不声称生产泛化。

其他处理：

- `docs/experiments/e3-replay`：`confirmatory=false` 的附录工程诊断；100% 来自缺口回退+
  算术修复+响应回放，不能归因于 chain，不作为主表。
- `docs/experiments/e3-validity-note.md`：总边界说明；语料审计在 `e3-a-review`。
- 主库保留的 3 条真实候选 C10/C11/C18 仅在审计中，不混入 controlled bridge 指标。
- 主 `enterprise_knowledge` 仍为 22 docs/865 chunks；冻结 clean 数据未改动。
- 合并 main 后全量测试 `300 passed`。

### 6.0.1 原始 E3 pilot 完成记录（已被 6.0 最终结论取代）

### 6.0 完成记录

- 运行代码提交：`b4bbefc`；归档提交：`27f2362`。
- 分支：`exp/e3-trigger`（未合并、未推送）；`main` 仍为 `663ae18`。
- 产物：`docs/experiments/e3/README.md`、`metadata.json`、`results.jsonl`、
  `report.md`、`judgments.json`、`manual_review.json`。
- 真实运行 34 题 × Before/After（`deepseek-flash`、温度 0、无历史、admin），
  68/68 有效，0 异常、0 回退、0 限流重试；267 次 LLM 调用、620,195 tokens。
- 触发混淆矩阵：Before TP/FN/FP/TN = 5/19/0/10；After = 7/17/0/10。
- 最终答案复核档：Before 4/3/2/1/0 = 29/1/4/0/0；After = 30/0/2/0/2。
- **操纵检查**：两条件均未检测到规划器产出 `depends_on`，chain 池命中均为 0；
  所有第二轮均由 coverage 缺口触发。因此观测差异不能归因于显式依赖/链式池，
  E3 的结论是“当前 E3 视图下显式路径未触发，标签漏触发高但多数最终答案仍正确”，
  不能写成“显式依赖无效”或“After 显著提升”。
- 旧 75 题未参与；`qa_v2.1-clean` 未改动。E3 全量测试 `290 passed`。

### 数据和任务

- 使用：`docs/experiments/datasets/qa_v2_clean_e3.json`（34 条）。
- 24 条 `type=chain`、`needs_round2=true`、`e3_label=true`；
- 10 条 `type=single_hop`、`needs_round2=false`、`e3_label=false`。
- `v2-pro-c01` 已因 prompt leakage 排除。
- 旧 75 题不能回填。

### 实验与实现要点

- 对照 Before / After：
  - Before：只由 coverage 触发第二轮；
  - After：显式依赖 + 链式池 + 缺口池；
  - 用同一模型、同一数据、同一提示词，不要切旧 commit 当对照。
- 为 `orchestrator.py` 增加实验开关：
  `trigger_rule=coverage_only|explicit`、`enable_chain_pool`、`enable_gap_pool`；
  默认值必须保持现行 `explicit` 行为。
- trace 增加 `trigger_decision`（是否触发、原因、命中的池）。
- 新增 `backend/experiments/run_e3.py` 与 `docs/experiments/e3/`。
- 指标：漏触发率、过度触发率、precision/recall/F1、最终答案四档、调用/token。
- 输出混淆矩阵、逐题结果、McNemar/bootstrap、错误案例。
- 真实 LLM 调用；注意费用与限流。`temperature=0` 若端点支持。
- E3 的 `coverage` 是 LLM 输出标签，不得在没有人工标注时称“裁决器误判率”。

## 7. 后续实验（按顺序，除非用户另指）

### E2 标准 vs 增强

- 数据：`qa_v2_clean_e2.json` 99 条（89 可回答 +10 unanswerable）。
- 10 条 unanswerable 必须按 `judge_rule=must_refuse` 判拒答，不应作为正常回答。
- 固定 `agent_capable` 模型（当前 `deepseek-flash` 可），温度 0；每题独立会话无历史。
- 需补标准模式 token usage：
  `llm.stream` 已有可选 `usage`，但 `rag._prefixed_llm_answer` 尚未把 usage 回传/落结果。
- 指标：答案四档（4/3/2/1/0）、完全正确率、可用率、调用次数、token、TTFT、总延迟、
  回退率、回退原因。
- 准确率 1 次；延迟重复 3 次取中位数/P95。
- 自动判分基于 `reference_answer / required_all / expected_behavior / judge_rule`，
  再人工复核四档；保存 `judgments`。
- 若评估 E1-S S5，必须用 `extra_context` 的答案级实验，不能用 Hit@5 判 S5。

### E4 切片与证据单元

- 数据：`qa_v2_clean_e4.json` 15 条 table_numeric。
- E4-A：命中 chunk vs 展开证据单元。
- E4-B：512/1024/2048 切块消融；使用 5–8 篇子集与独立 Chroma 目录/collection，
  不污染主库；同时报答案正确率，不能只看对块大小不中立的 Hit Rate。
- E4-C：年报 HTML→GFM 前后是已存在的历史对照，需明确混杂因素，不能归因单一变量。
- 重灌需要真实 Embedding API，注意成本与临时目录清理策略。

### E5 权限隔离（可选）

- 数据：`permission_v1.json` 40 条（allow 23 / deny 13 / partial 4）。
- 5 角色；含 `forbidden_evidence`、`expected_behavior`，且部分问题涉及订单库。
- E5-A：5×5 角色/领域 + 订单白名单功能矩阵。
- E5-B 若做“先检索后过滤”模拟，`post_filter_sim` **绝不合并回 main**。
- 不要把外部参考文献的结果当成本系统结果。

## 8. 交付与禁止事项

每个实验产出：

```text
docs/experiments/e<编号>/
├── README.md
├── metadata.json
├── results.jsonl
├── report.md
└── figures/（可选）
```

必须记录：实验问题/假设、分支与代码 commit、模型 id、温度、数据/索引版本、
运行命令、是否独立集合、已知风险与混杂因素。

禁止：

1. 不在 clean test 上调阈值、反复改策略或修改题目。
2. 不用旧 75 题回填 clean test。
3. 不跨索引比较 671 与 865 块。
4. 不把旧 E0/E1/E1-recheck 数字当现行 test 结论。
5. 不静默降级 Reranker/模型，不编造未运行结果。
6. 不把 E5 不安全开关合并回 main。
7. 不再新增 >50MB 的原始结果文件：仓库已有历史大文件警告
   （旧 E1 结果约 83MB、旧 E1-recheck 约 63MB 已在历史中）。新结果应紧凑存储或压缩。

## 9. 推荐的新会话起手式

新会话直接以如下目标开始：

```text
请先阅读 docs/experiments/HANDOFF.md 和实验清单，检查本地分支、main 基线与测试；
确认 E3 系列已合并、E3 仅作 pilot、E3-R 仅附录且 clean test 冻结后，
从当前 main 新开 exp/e2-mode-compare，直接接手并实施 E2 标准 vs 增强实验。
不要重跑 E3、不要改动 qa_v2.1-clean、不要跳步。
```

当前下一步是 **E2（已授权新会话直接开始）**。
