# E3 修复后的受控回放（探索性诊断）

> **附录级工程诊断，`confirmatory=false`，不进入论文主表。**
> 本目录的 100% 结果由缺口回退、合成算术修复和同提示词响应回放共同产生，
> 不是显式依赖/chain 池的因果效果；触发规则证据只使用 E3-A 与 E3-B。

## 目的

原始 `docs/experiments/e3` 暴露了三个工程问题：

1. 子答案已报 `coverage=partial/missing`，但 `key_entities=[]` 时不会生成缺口补查；
2. Before/After 各自独立调用 LLM，温度 0 下规划、coverage 与合成仍会漂移；
3. 合成提示词要求“数值逐字来自依据”，模型因此只写算式或拒绝计算差值/合计。

本实验只修工程缺陷并做受控回放，不改冻结题目、标签、`gold_chunks`、门槛或索引。
原始 E3 归档保留不动；本回放使用的是已经分析过的同一冻结 E3，因此属于
**探索性诊断，不是新的盲测确认集**。

## 修复内容

- **缺口回查兜底**：`build_round_two_plan()` 对 `coverage=partial/missing` 但没有
  `key_entities` 的子问题，回退用该子问题原检索式进入 `gap` 池，并把用户原问题作为
  备用查询。
- **有效触发审计**：trace 的 `trigger_decision` 新增 `scheduled_sub_questions`、
  `executed_sub_questions`、`evidence_sub_questions`、`llm_sub_questions`，区分
  “安排二轮”“实际执行检索”“检到证据”“真正调用子答案 LLM”。
- **算术合成实验开关**：`allow_derived_arithmetic=True` 仅用于本回放。它允许依据
  逐字引用的原值计算差值、合计、占比并要求给出结果与算式；参与运算的原值仍需
  来自依据。生产默认 `False`，原提示词不变。
- **同提示词受控回放**：按 `(接口类型, prompt, temperature, max_tokens)` 缓存首次
  成功 LLM 响应。Before/After 中逐字相同的请求回放同一次真实输出与 usage；
  不同提示词仍真实调用。每条记录保留 `network_llm_calls` 与 `replayed_llm_calls`，
  回放调用按首次 usage 计为逻辑调用，使两条件成本同口径。

## 数据与运行

- 数据：`docs/experiments/datasets/qa_v2_clean_e3.json`，34 条，24 chain + 10 single_hop。
- 数据 SHA-256：`bdcad6ec7814423b96f43172ecb06f6e15e366160bf14da2dd9fc3219c6d7ccd`。
- 索引：22 docs / 865 chunks / keyword 865 / missing 0；未新建或污染实验索引。
- 分支：`exp/e3-trigger`；真实运行代码提交：
  `c429be844727d8bfc1ccd66540daf319607e55ec`。
- 模型：`deepseek-flash`；端点 `https://api.deepseek.com`；温度 `0.0`；admin；无历史。
- Embedding：`BAAI/bge-m3`；Reranker：`BAAI/bge-reranker-v2-m3`。
- 时间：2026-12-25（`metadata.json` 的 `generated_at`）。

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e3_replay.py `
  --out-dir docs\experiments\e3-replay `
  --pace-seconds 0.8 `
  --max-retries 6 `
  --retry-backoff-seconds 10 `
  --question-retries 2 `
  --retry-delay-seconds 15
```

复核后重算：

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e3_replay.py `
  --out-dir docs\experiments\e3-replay --reuse-results
```

## 结果

### 触发与成本

| 条件 | TP | FN | FP | TN | 漏触发率 | 过度触发率 | F1 | 逻辑调用/题 | token/题 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | 8 | 16 | 0 | 10 | 66.67% | 0.00% | 50.00% | 4.03 | 9,244 |
| After | 8 | 16 | 0 | 10 | 66.67% | 0.00% | 50.00% | 4.03 | 9,244 |

- 两条件逐题触发、最终答案、逻辑调用和 token 完全一致；Before/After 差值为 0，
  不再混入独立运行噪声。
- 137 个不同提示词真实调用，另有 137 个逐字相同请求回放；每个条件各 137 次逻辑
  LLM 调用。检索真实网络查询 79 次、缓存命中 91 次；0 限流重试、0 最终错误、
  0 fallback、0 usage 缺失。
- 8 道 coverage 报缺口的题全部触发 gap；共安排并执行 14 个 gap 子题，其中 12 个
  检到证据并进入子答案 LLM；每个被触发题都至少有 1 个有效子答案调用。“报缺口但
  未触发”从原 E3 的 2/1 条降为 0/0。
- **仍为 0 的项**：`pending_dependency_ids=0`、chain 池命中 0。本视图没有“第二跳
  实体需等第一跳结果才能确定”的题，不能靠提示词硬造依赖；显式链式路径仍需新的
  真顺序依赖题集验证，不能修改冻结 E3 来制造差异。

### 最终答案

按 `e3-answer-rubric-v1` 自动初判后，由助手逐题复核 68 条：

| 条件 | 4 完全正确 | 3 基本正确 | 2 部分正确 | 1 错误 | 0 拒答/空/异常 | 完全正确率 | 可用率(≥3) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | 34 | 0 | 0 | 0 | 0 | 100.00% | 100.00% |
| After | 34 | 0 | 0 | 0 | 0 | 100.00% | 100.00% |

- 原 E3 中停在算式/拒答的 `v2-fin-c01`、`v2-fin-c03`、`v2-fin-c04`、
  `v2-fin-c05`、`v2-aft-c05` 现在都算出正确最终值。
- 自动精确串匹配仍把 3 分或 2 分赋给 42 条语义正确的答案；`manual_review.json`
  保留 42 条复核覆盖及理由，`judgments.json` 同时保留 `auto_level` 与最终档。
- 该 100% 是同一冻结集上的修复后探索性结果，单复核者、无人工双标；不能据此宣称
  生产或未见数据准确率为 100%。
- 回放命中没有真实网络延迟，因此报告中的墙钟耗时不能用于 TTFT/生产延迟比较。

## 与原 E3 的对照

| 观察项 | 原 E3 | 修复回放 |
| --- | --- | --- |
| Before/After 独立运行漂移 | 6 题规划路径/子题数不同 | 逐字同提示词回放，完全配对 |
| coverage 报缺口但未触发 | Before 2 题、After 1 题 | 两条件均 0 题 |
| 链式池触发 | 0 | 0（数据无真未知实体链） |
| 原 E3 完全正确率 | Before 85.29%、After 88.24% | 两条件均 100.00% |
| 原 E3 可用率 | 均 88.24% | 两条件均 100.00% |
| 独立运行成本噪声 | After 比 Before 多 787 tokens/题 | 差值 0 |

## 尚不能由本修复解决的部分

1. **没有真顺序依赖样本**：E3 的 `chain` 是并行取数/比较/计算，不需要未知实体第二跳；
   chain 池仍无法被真实触发。
2. **标签 `needs_round2` 与答题必要性不等价**：回放 16 条标签 FN 全是 4 分；若后续
   要衡量真实二轮义务，应新增下一版本数据集或单独的顺序依赖测试集，不能回写
   `qa_v2.1-clean`。
3. **空检索子题仍存在**：14 个 gap 子题中 2 个未检到证据；没有凭空补造证据，只保证
   每道 coverage 缺口题至少进入一次补查并提供有效/无效审计。
4. **探索性复跑**：修复是在看过原 E3 问题后完成，100% 不是盲测确认；论文中应把
   本目录作为工程修复诊断，若要给因果/泛化结论仍需独立确认集。

## 产物

- `results.jsonl`：68 条受控回放记录、完整 trace、逻辑/真实 LLM 调用、检索缓存日志。
- `judgments.json`：自动档、最终档、复核状态与理由。
- `manual_review.json`：42 条自动判分覆盖项。
- `metadata.json`：代码/数据版本、修复开关、回放缓存与成本审计。
- `report.md`：自动汇总、配对统计、逐题表与修复回放审计。
