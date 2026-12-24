# E3 第二轮触发决策实验

## 实验问题与假设

在冻结的 `qa_v2.1-clean` E3 视图上比较两种第二轮触发规则：

- **Before**：`trigger_rule=coverage_only`、`enable_chain_pool=false`、`enable_gap_pool=true`。只有子答案 LLM 自报 `coverage=partial/missing` 时才进入缺口池；显式依赖被审计但不触发。
- **After**：`trigger_rule=explicit`、`enable_chain_pool=true`、`enable_gap_pool=true`，即当前生产默认行为。显式 `depends_on` 或 coverage 缺口均可触发。

假设是：显式依赖与链式池能减少金标 `needs_round2=true` 的漏触发，同时单跳负例不应被过度触发；代价是更多调用与 token。两条件都在当前代码上用开关切换，没有切换旧 commit，也没有修改模型、提示词、温度、数据或索引。

## 数据、模型与复现

- 冻结数据：`docs/experiments/datasets/qa_v2_clean_e3.json`，SHA-256 `bdcad6ec7814423b96f43172ecb06f6e15e366160bf14da2dd9fc3219c6d7ccd`。
- 视图：34 条，24 条 `chain/needs_round2=true` 正例，10 条 `single_hop/needs_round2=false` 负例；未修改任何题目、答案或标签。
- 索引：22 docs / 865 chunks / keyword 865 / missing 0；只读使用主 Chroma collection，没有新建或污染实验索引。
- 分支：`exp/e3-trigger`。
- 真实运行代码提交：`b4bbefcc2eb0ae9e57f38bd50f2002ae6faa1fc9`（实验文档与复核文件在其后的归档提交中）。
- LLM：`deepseek-flash`，提供方 id `deepseek-flash`，端点 `https://api.deepseek.com`；实验进程把 `Config.LLM_TEMPERATURE` 固定为 `0.0`，`invoke_json` 默认也是 `0.0`。
- Embedding：`BAAI/bge-m3`；Reranker：`BAAI/bge-reranker-v2-m3`。
- 查询角色 `admin`、每题独立会话且 `history=None`；真实调用规划、子答案与流式合成。
- 真实运行时间：2026-12-24（`metadata.json` 记录 `generated_at`）。

正式运行命令：

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e3.py `
  --out-dir docs\experiments\e3 `
  --pace-seconds 0.8 `
  --max-retries 6 `
  --retry-backoff-seconds 10 `
  --question-retries 2 `
  --retry-delay-seconds 15
```

复核后仅离线重算报告：

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e3.py `
  --out-dir docs\experiments\e3 --reuse-results
```

## 执行质量

- 68/68 条配对记录完整，Before/After 各 34 条；0 系统异常、0 回退、0 usage 缺失。
- 共 267 次逻辑 LLM 调用、620,195 total tokens；Before 130 次 / 296,714 tokens，After 137 次 / 323,481 tokens。
- 检索控制器共发起 106 次真实网络查询，另有 51 次相同角色/配置/查询跨条件命中进程内缓存；0 次限流重试、0 次最终检索错误。Reranker 与 Embedding 首次调用均为真实在线请求。
- 记录保留了逐次 LLM 调用的耗时、用量与安全化异常，以及逐检索查询的缓存/重试日志。

## 结果摘要

### 触发决策

| 条件 | TP | FN（漏触发） | FP（过度触发） | TN | 漏触发率 | 过度触发率 | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | 5 | 19 | 0 | 10 | 79.17% | 0.00% | 100.00% | 20.83% | 34.48% |
| After | 7 | 17 | 0 | 10 | 70.83% | 0.00% | 100.00% | 29.17% | 45.16% |

**操纵检查是本次最重要的发现**：两种条件都没有任何记录检测到规划器输出 `depends_on`，`pending_dependency_ids` 全空；Before 的 5 次、After 的 7 次触发全部来自 `gap` 池，`chain` 池命中均为 0。也就是说，After 的显式依赖/链式池开关在本数据上没有实际生效，两种条件实际都走了 `coverage → gap` 路径。After 相对 Before 的漏触发率与 F1 差异来自两次独立 LLM 规划/coverage 输出的波动，不能写成“显式依赖修复带来的因果提升”。

进一步看，Before 的 19 条标签漏触发中有 15 条最终答案仍为 4 分，After 的 17 条中有 14 条仍为 4 分。冻结标签把“链式计算题”均标为需要第二轮，但不少题被规划成第一轮并行子问题后已能正确合成；因此 `needs_round2=true` 的系统未触发不等于答错，当前漏触发率主要刻画了“未按预期进入二轮”的架构不一致。

### 最终答案与成本

| 条件 | 4 完全正确 | 3 基本正确 | 2 部分正确 | 1 错误 | 0 拒答/空/异常 | 完全正确率 | 可用率(≥3) | 平均分 | 平均调用 | 平均 token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | 29 | 1 | 4 | 0 | 0 | 85.29% | 88.24% | 3.74 | 3.82 | 8,727 |
| After | 30 | 0 | 2 | 0 | 2 | 88.24% | 88.24% | 3.65 | 4.03 | 9,514 |

- 配对完全正确率 After−Before `+2.94 pp`，McNemar `p=1.000000`；可用率不变（`0.00 pp`）。
- 配对平均分 After−Before `-0.0882`，bootstrap 95% CI `[-0.4118, +0.1765]`；方向不一致且区间跨 0，不能宣称 After 更准或更差。
- After 平均多 `787.3` tokens，95% CI `[-123.5, +1949.9]`；平均多 `0.21` 次调用。总实验成本为 130→137 次调用、296,714→323,481 tokens，但该差值混入两次独立规划/coverage 波动，不是链式池的纯成本。
- 逐题质量变化：`v2-fin-c03` 由 2→4（After 因 coverage 缺口补查后算出正确答案）；`v2-aft-c05` 由 4→0（After 只给两个下限并拒绝写出差值）；`v2-aft-c01` 由 3→4（表述更确定）；`v2-fin-c04` 两条件均触发 gap，但 After 以单位不明确为由拒答，由 2→0。其余 30 题档位不变。

## 判分口径

答案采用 4/3/2/1 四档实质质量，另把 `0` 作为拒答、空答或系统错误的特殊状态：

- 4 完全正确；3 基本正确但结论措辞不够确定；2 只给出正确来源数值/算式但未完成最终计算；1 有实质回答但错误；0 明确拒答或空答。
- 所有 68 条先由 `e3-answer-rubric-v1` 自动初判，再由助手逐题阅读参考答案、最终答案与子问题证据复核。`judgments.json` 保留自动档、最终档、理由与 `reviewed`；`manual_review.json` 仅列自动档不准确的覆盖项。
- 自动精确串匹配会把“措辞不同但计算/结论正确”的答案误降档，因此最终统计使用复核档。复核为单人完成，没有人工双标或 kappa，这是限制而非“人工金标”。
- `coverage` 是子答案 LLM 自报标签；本次没有人工逐子问题证据标注，因此不计算“裁决器误判率”，也不把 coverage 标签一致率写成已完成的 E3-B。

## 已知风险与混杂因素

1. **核心操纵未触发**：规划器从未产出 `depends_on`，无法从本次结果识别显式依赖/链式池的独立因果效应。After 的数字只能描述现行系统在该次真实运行中的表现。
2. **独立运行波动**：即使温度为 0，两次独立规划的拆分数、子问题覆盖自报与合成仍不完全相同；Before/After 只能按题配对，不能视为同一 plan/coverage 的确定性回放。若要隔离规则本身，后续应一次捕获 plan/coverage 后离线/受控回放，而不是在 clean test 上改提示词。
3. **标签粒度**：全部 24 条 `chain` 都标 `needs_round2=true`，但其中多数只需第一轮并行子问题；架构触发标签与答题正确性不是同一概念。
4. **样本与复核**：34 题小样本，分类型后 cell 更小；单复核者，McNemar/bootstrap 仅描述本次配对不确定性。
5. **检索缓存**：相同查询/配置跨条件复用是为减少 Reranker TPM 与排序波动；不同措辞或不同规划仍会产生新的在线检索，因此两条件并非共享全部检索结果。
6. **可解释边界**：不得把本次结果写成“显式依赖无效”或“After 显著提升”；更准确表述是“在当前冻结 E3 与规划输出下，显式依赖路径未被触发，系统主要依靠 coverage 缺口，标签漏触发较高但多数最终答案仍正确”。

## 产物

- `results.jsonl`：68 条逐题结果，含最终/原始答案、自动/复核档位、完整 trace、usage、LLM 调用日志、检索缓存/重试日志。
- `judgments.json`：68 条最终判分、自动档、理由与复核状态。
- `manual_review.json`：复核覆盖项与逐题理由。
- `metadata.json`：代码/数据版本、模型/温度、索引计数、协议、成本与缓存统计。
- `report.md`：混淆矩阵、触发来源操纵检查、答案/成本表、McNemar/bootstrap、配对逐题表、错误与边界案例。
