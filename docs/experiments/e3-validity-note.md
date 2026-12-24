# E3 有效性说明：pilot + 机制实验 + 真依赖端到端

## 1. 原始 E3：pilot，manipulation-check failed

- 数据：冻结 `qa_v2.1-clean` E3，共 34 题；24 条所谓 chain 均为多事实并行或并行
  取数后计算，没有“第二跳实体等第一跳结果才能确定”的真顺序依赖。
- 原始运行 Before/After 均未产生 `depends_on`，chain 池命中 0；所有第二轮均来自
  coverage→gap。5 vs 7 次触发与 F1 差异来自独立 LLM 运行波动。
- 标签漏触发中多数答案仍正确；`needs_round2=true` 不等于实际答题必须二轮。
- **禁止用于论文主表或结论**：不得写 After F1/准确率提升、不得写显式依赖无效或有效，
  不得把漏触发率写成触发能力差。原始文件保留作方法学负向发现。

## 2. E3-R：附录级工程诊断

- `confirmatory=false`，同时开启缺口实体回退、合成算术修复和同提示词响应回放。
- 100% 是综合工程修复结果，不是 chain 因果效果；保留为附录，不作为 E3/A/B 替代。
- 合成算术收益必须单独消融，不能并入 chain 成本/收益。

## 3. E3-A：固定 plan 机制实验（PASS）

- 8 条真依赖 + 4 条并行，固定首轮 fixture，无规划 LLM、无 gap、无算术修复、无响应缓存。
- ChainOn 24/24（8 plan ×3）填实占位符、命中第二跳证据且答案 4 分；ChainOff 0/24；
  并行两条件进入 chain 0/12。
- 结论只说明 `depends_on → chain pool → 新证据` 机制有效，不说明规划器产出率。

## 4. E3-B：受控桥接语料端到端（正式一次）

- 独立诊断 collection `e3_b_bridge_diagnostic_v1`，46 docs / 58 chunks；不参与主库
  E1/E2/E4/E5，不写主 `enterprise_knowledge`。
- 冻结前 dev：108 次规划，真依赖稳定 13/14、并行误建 0/12、单跳直答 10/10、
  中间实体可见 14/14、首轮目标泄漏 0/14；全部通过后冻结。
- Formal：14 条真依赖 plan 全部实际产出依赖；固定同一 plan 配对：
  - Before：chain 触发 0/14，4 题 gap，答案 4 分 2/14；
  - After：chain 触发 14/14，答案 4 分 14/14；
  - 并行/单跳 chain 误触发均 0；并行 gap 两条件相同。
- 成本：真依赖 Before 2.57 调用 / 3,623 tokens，After 3.71 / 5,726。
- **适用边界**：controlled bridge corpus 诊断结果，不能与主 22 篇混表，不声称对生产
  语料泛化；主库保留的 C10/C11/C18 候选不混入该正式指标。

## 5. 后续准入门槛

- 新 E3 类实验先做语料审计：真依赖第一跳只给中间实体，目标事实不在首轮 Top-5；
- 真依赖题 dev 至少 10 条稳定产出 `{id}+depends_on`，并行误建≤1，单跳全部直答；
- 触发金标准用 `requires_sequential_dependency`，不用 `needs_round2` 一刀切；
- 固定 plan 配对回答规则效应，独立规划重复描述规划稳定性，两者分开报。

归档索引：

- 原始 E3：`docs/experiments/e3`（pilot）
- E3-R：`docs/experiments/e3-replay`（附录）
- E3-A：`docs/experiments/e3-a`
- E3-B：`docs/experiments/e3-b-bridge`
- 语料审计与固定计划评审：`docs/experiments/e3-a-review`
- 修订总方案：`docs/experiments/e3-revision-plan.md`
