# E3-B 受控桥接语料端到端实验

## 定位

独立诊断语料，不写入主 `enterprise_knowledge`，不参与 E1/E2/E4/E5，也不用于估计生产
22 篇语料的总体准确率。所有文档、题目与标签在 formal 前已冻结。

## 冻结语料与数据

- 语料源：`docs/experiments/e3-b-bridge/corpus_documents.json`。
- 问题：`docs/experiments/e3-b-bridge/questions.json`。
- 冻结清单：`docs/experiments/e3-b-bridge/freeze.json`。
- 独立运行时目录：`backend/data/e3-b-bridge-v1/`（ignored）：独立 SQLite/FTS 与 Chroma。
- collection：`e3_b_bridge_diagnostic_v1`。
- 18 篇基础诊断文档 + 7 个主题 ×4 篇采购调研干扰文档，共 46 篇 / 58 chunks；
  SQLite/FTS/Chroma 计数均为 58，失败 0。
- 36 题：14 真顺序依赖、12 多事实并行、10 单跳。
- 文档格式、chunker、Embedding、Reranker、top-k 和证据展开与主系统一致：
  `BAAI/bge-m3`、`BAAI/bge-reranker-v2-m3`、chunk 1024/overlap 50。

## Dev 准入（formal 前）

- 真实规划 36 题 ×3 次 =108 次：`dev/planning_runs.jsonl`。
- 真依赖稳定产出 `{id}+depends_on`：13/14（门槛≥10），仅 B-S05 为 2/3 次。
- 并行误建依赖：0/12（门槛≤1）。
- 单跳始终 `needs_decomposition=false`：10/10。
- 14 条真依赖首轮实测：中间实体可见 14/14，目标文档/Top-5 目标泄漏 0/14。
- 干扰文档用于减少小语料 Top-5 召回泄漏；目标表单独立成证据单元，不把同段事实
  硬拆成二跳。最终 `dev_summary.json` 五项 gates 全 pass 后才写入 freeze。

## Formal 协议

- 每题正式捕获一次真实 plan；Before/After 在同一 plan 上配对。
- Before：`coverage_only + chain off + gap on`；After：`explicit + chain on + gap on`。
- 相同 JSON 子调用可跨条件回放以固定首轮 coverage；流式合成禁止缓存，两条件分别
  真实调用。3 次规划稳定性来自 dev 日志，formal 端到端固定 plan 只运行一次。
- 触发主标签：`requires_sequential_dependency`；并行/单跳分开报，并区分 chain 与 gap。
- 模型 `deepseek-flash`、温度 0、admin、无历史、不启用合成算术修复。
- 正式运行代码提交：`152e9a54aac3dce0cb0945d089dffc897fdc148c`。

## 正式结果

### 真顺序依赖 14 题：固定 plan 的规则效应

| 条件 | 答案档 | chain 子题 | gap 子题 | 完全正确率 |
| --- | --- | ---: | ---: | ---: |
| Before | 0×12，4×2 | 0 | 8（4 题触发） | 14.29% |
| After | 4×14 | 28（14 题触发） | 0 | 100.00% |

- 正式捕获的 14 条真依赖 plan 全部产出依赖。
- Before 的 4 次 gap 中，2 题偶然补到目标事实并答对；其余 12 题只找到中间实体，
  明确表示目标事实未找到，复核为 0 分拒答。
- After 14/14 走 chain 池并全部答对；每条问题实际产生 2 个链式子题（不同中间实体
  变体），共 28 个 chain 子题。
- 仅看 **chain 触发** 的金标准混淆矩阵（正类=真依赖）：
  - Before：TP/FN/FP/TN = 0/14/0/22；
  - After：TP/FN/FP/TN = 14/0/0/22。
- gap 触发是另一通道：Before 真依赖 4 题、并行 10 题；After 真依赖 0 题、并行 10 题。

### 并行对照 12 题与单跳 10 题

| 类型 | 条件 | chain 触发 | gap 触发题 | 答案档 |
| --- | --- | ---: | ---: | --- |
| 多事实并行 | Before | 0 | 10 | 4×12 |
| 多事实并行 | After | 0 | 10 | 4×12 |
| 单跳 | Before | 0 | 0 | 4×10 |
| 单跳 | After | 0 | 0 | 4×10 |

- chain 机制不误伤并行与单跳：两条件 chain 触发均为 0。
- 并行题两条件都有 10/12 因 coverage 自报 partial/missing 进入 gap；这是原系统
  coverage 触发行为，不是 chain 误触发。两条件该路径相同且答案均正确。

### 成本与执行

- 72 条正式记录，0 异常、0 fallback、0 限流重试、0 usage 缺失。
- 36 次正式 plan 捕获；90 个不同 JSON 请求真实调用，58 个相同 JSON 请求回放；
  流式合成 72 次均真实调用，不使用响应缓存。
- 真依赖每题平均成本：
  - Before：2.57 次调用、3,623 tokens；
  - After：3.71 次调用、5,726 tokens。
- 并行约 3.83 次调用；单跳 2.00 次调用。
- 总逻辑 LLM 调用 220、276,419 tokens；检索网络查询 119、缓存复用 129。

## 结论与边界

- 在诊断语料上，固定真实 plan 后，显式依赖/chain 池把真顺序依赖完全正确率从
  14.29% 提到 100%，并行/单跳的 chain 误触发为 0；代价是真依赖题平均多约
  1.14 次调用、2,103 tokens。
- 结论只适用于 `controlled bridge corpus`，不能与主 22 篇的 E1/E2/E4/E5 混表，
  也不能声称对生产语料泛化。
- 主库审计保留的 C10/C11/C18 三条真实候选见 E3-A 审计表；它们不进入独立
  controlled bridge 的正式指标，避免跨索引混表。
- 合成算术修复未开启，不把 E3-R 的答案修复收益写入本实验。

## 产物

- `corpus_documents.json` / `questions.json` / `freeze.json`。
- `dev/planning_runs.jsonl`、`dev/leak_audit.jsonl`、`dev/dev_summary.json`。
- `formal/results.jsonl`、`formal/judgments.json`、`formal/manual_review.json`、
  `formal/metadata.json`、`formal/summary.json`、`formal/report.md`。
