# E3 修订方案：机制实验 + 真依赖端到端

> 状态：待评审；评审通过前不继续写 E3-A/E3-B 代码，也不再使用冻结 E3 调参。

## 1. 结论与有效性边界

外部复核的核心判断成立：冻结 E3 的 24 条 `chain` 都是多事实并行或并行取数后计算，
不存在“第二跳实体必须先由第一跳查出”的真顺序依赖；原始 E3 的 chain 池命中为 0，
Before/After 差异来自独立规划与 coverage 波动。当前 E3 只能保留为
**manipulation-check failed 的 pilot**，不能用于证明显式依赖或链式池的因果效果。

E3-R 保留为附录级工程诊断：`confirmatory=false`，同时开启了缺口回退、合成算术和
同提示词回放，不作为触发规则的主表，也不能写成“两条件都是 100% 证明规则无差异”。

## 2. 语料可行性先审

对当前 22 篇文档做了只读核对，发现“关系事实”和“目标事实”常在同一段或同一证据
单元。例如“旗下邦普循环负责废旧电池回收”与“2025 年回收 21 万吨”均出现在
2025 年报同一段；当前产品规格书也会在同段同时给出系统与采用的电芯。

因此，现有语料不足以直接写出 12~16 条“第一轮 Top-5 绝对拿不到目标事实”的真依赖
题。若硬用现有段落，第一轮证据已经包含第二跳答案，chain pool 仍无必要性。该限制
必须写进 E3-B 设计，不能靠重新命名 34 条题解决。

## 3. E3-A：固定 plan 的机制实验（先做）

### 目的

绕过 LLM 规划，只验证 `depends_on → 占位符填实 → chain pool → 新证据 → 答案` 这条
机制是否工作；回答“机制有效吗”，不回答“规划器会不会建链”。

### 固定计划集

- 共 12 个手工 plan：8 个真依赖链、4 个并行对照；每个 plan 固化首轮子问题、
  `depends_on`、占位符、预期中间实体与目标证据 `(doc_id, chunk_id, span)`。
- 8 条依赖 plan 的第一轮证据只提供中间实体，不包含第二跳目标事实；目标事实位于
  不同文档/证据单元。若现有 22 篇中选不出 8 条，就在独立 E3-A 小集合中补充桥接
  文档，绝不污染主 Chroma。
- 4 条并行 plan 的第一轮子问题覆盖全部所需事实，不需要第二轮。

### 条件与配对

- `ChainOff`：固定同一 plan 与同一份首轮子答案，忽略 pending 依赖、chain 池关闭。
- `ChainOn`：固定同一 plan 与同一份首轮子答案，开启显式依赖和 chain 池。
- 两条件共享固定 plan/首轮证据；合成阶段分别真实调用，不使用 LLM 响应缓存。
- 每条计划独立重复 3 次，只用于答案质量/延迟稳定性；机制触发在固定输入下应确定。

### 指标与准入

- 计划执行：依赖识别率、占位符填实率、chain scheduled/executed/evidence 数。
- 证据：中间实体正确率、第二跳 Gold Evidence 命中率、证据单元增量。
- 答案：4/3/2/1/0 分档、完全正确率、可用率、逐题胜负平。
- 成本：LLM 调用、prompt/completion/total tokens、chain 二轮 token、总延迟。
- 机制通过门槛：8 条依赖 plan 在 ChainOn 中至少 7 条填实占位符并命中第二跳证据，
  ChainOff 为 0；4 条并行 plan 两条件 chain 命中均为 0；无依赖/空占位符错误。

## 4. E3-B：真依赖端到端实验（后做）

### 独立数据集 `e3-b-bridge-v1`

建议在独立 Chroma collection 上构造 36 题，不动 `qa_v2.1-clean`：

- 14 条 `sequential_dependency`：问题只给第一跳线索；第一跳文档只揭示中间实体，
  目标属性只在第二文档出现；第一轮 Top-5 金标证据集不包含目标事实。
- 12 条 `multi_fact_parallel`：两个事实可并行取得，作为不应产生依赖的对照。
- 10 条 `single_hop`：不触发二轮。
- 所有实体/数值唯一且可由两篇文档联合验证；禁止复用规划提示词中的 SC-500 电芯链。

每个桥接题记录：`dependency_type`、`requires_sequential_dependency`、
`first_hop_gold`、`intermediate_entity`、`second_hop_gold`、
`first_round_target_leak=false`、`reference_answer`、`required_all`。

### 构造与准入门槛

1. 先只做 dev：运行真实规划 3 次/题，保存原始 plan JSON。
2. 14 条真依赖题至少 10 条在多数运行中产出正确 `depends_on` + `{id}`；其余可改名/
   改题/改提示词，但只允许在 dev 调，不得看 clean 结果。
3. 12 条并行对照产出 `depends_on` 不超过 1 条；10 条单跳均不进入二轮。
4. 检索反证：每条真依赖题用冻结索引跑首轮全部 immediate 查询，目标证据不得进入
   Top-5 证据展开；第二跳填实后才命中。未过此门槛的题不得进入 clean。
5. 达标后冻结数据、plan prompt、索引版本，再只跑一次正式 E3-B。

### 条件、配对与指标

- Before：`coverage_only + chain off + gap on`；After：`explicit + chain on + gap on`。
- 每题先独立捕获一次真实 plan/覆盖/首轮证据；在同一份捕获上分别应用两种规则。
  合成阶段两条件各自真实调用，不共享响应；额外做 3 次端到端重复报告规划波动。
- 触发金标准只用 `requires_sequential_dependency`；并行题与单跳题分开报，不混总 F1。
- 报告：触发混淆矩阵、`depends_on` 产出率、占位符填满率、chain 命中/有效证据率、
  答案四档、调用/token、二轮 token、延迟、逐题 improvement/regression。
- 因果解释只用于“固定 plan 后规则变化”的配对；规划器建链能力用独立 3 次原始输出
  描述，二者不混为一谈。

## 5. E3-R 与文档处理

- `docs/experiments/e3`：加 validity note，明确 pilot、manipulation failed；
  不再据此写 F1 或准确率提升。
- `docs/experiments/e3-replay`：保留为工程诊断附录，报告顶部显著标注
  `confirmatory=false`；不进入论文主表。
- 合成算术修复单独做消融：开关 × 固定参考答案，不捆绑到 chain 效应。
- 修订实施后再更新实验清单与论文表号；本轮只提交本方案供评审。

## 6. 实施顺序与交付

1. 评审通过本方案与样本门槛。
2. E3-A：12 个固定 plan + runner + 单测 → 真实运行 → 机制报告。
3. E3-B：独立桥接数据 + 每题 dev 规划日志 + 检索反证报告 → 准入门槛检查。
4. 达标后冻结并正式跑 E3-B → 报告、metadata、逐题结果。
5. 最后更新 E3 pilot 说明、E3-R 附录标识与论文实验清单。

任何一步未达标即停止后续正式运行，不通过改 clean 标签或提示词制造显著结果。
