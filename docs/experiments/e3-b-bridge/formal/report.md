# E3-B 受控桥接语料正式报告

> `diagnostic_only=true`；只能作为 controlled bridge corpus 结果，不是生产语料估计。

## 复现与冻结

- 代码提交：`152e9a54aac3dce0cb0945d089dffc897fdc148c`。
- collection：`e3_b_bridge_diagnostic_v1`；46 docs / 58 chunks / FTS 58 / Chroma 58。
- 36 题：14 真依赖 + 12 并行 + 10 单跳；冻结 SHA 见 `metadata.json.freeze`。
- Dev：108 次真实规划，稳定依赖 13/14、并行误建 0、单跳直答 10/10、
  首轮目标泄漏 0/14、中间实体可见 14/14；随即冻结。
- Formal：每题固定真实 plan；相同 JSON 可回放以固定 coverage，合成 72 次全部真实调用。

## 表 E3B-1 真顺序依赖规则效应

| 条件 | 0 拒答 | 4 完全正确 | chain 触发题 | gap 触发题 | chain 子题 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Before | 12 | 2 | 0 | 4 | 0 |
| After | 0 | 14 | 14 | 0 | 28 |

Before 的两条 4 分来自 gap 偶然补到目标，不是显式依赖；其余 12 条为只得到中间实体
后的拒答。After 14/14 通过 chain 获得目标事实并答对。

## 表 E3B-2 Chain 触发混淆矩阵

| 条件 | TP | FN | FP | TN |
| --- | ---: | ---: | ---: | ---: |
| Before | 0 | 14 | 0 | 22 |
| After | 14 | 0 | 0 | 22 |

正类为 `requires_sequential_dependency=true`；TN 包含12并行+10单跳。

## 表 E3B-3 并行/单跳对照

| 类型 | 条件 | chain 触发 | gap 触发题 | 4 分 | 完全正确率 |
| --- | --- | ---: | ---: | ---: | ---: |
| 多事实并行 | Before | 0 | 10 | 12 | 100% |
| 多事实并行 | After | 0 | 10 | 12 | 100% |
| 单跳 | Before | 0 | 0 | 10 | 100% |
| 单跳 | After | 0 | 0 | 10 | 100% |

并行题的 gap 由 coverage 自报不足触发，两条件完全一致，不能记作 chain 误触发。

## 表 E3B-4 成本

| 类型 | 条件 | 平均 LLM 调用 | 平均 tokens |
| --- | --- | ---: | ---: |
| 真依赖 | Before | 2.57 | 3,623 |
| 真依赖 | After | 3.71 | 5,726 |
| 多事实并行 | Before/After | 3.83 | 约 4,925–4,986 |
| 单跳 | Before/After | 2.00 | 约 1,323–1,336 |

After 相对 Before 在真依赖题上平均增加 1.14 次调用、2,103 tokens，换得完全正确率
从 14/14 中的 2 题提升到 14 题。

## 有效性与边界

- 固定 plan 配对回答“规则本身有没有用”；规划器稳定性来自冻结前 108 次 dev 日志，
  两者不混为同一因果估计。
- 正式集已冻结且只跑一次；没有根据 formal 结果改题、prompt、标签或索引。
- 本语料是诊断语料；不写入主 collection，不与主库 E1/E2/E4/E5 混表，不声称生产泛化。
- 未启用合成算术修复、LLM 合成响应缓存或 gap fallback 改动收益；chain 结果不与 E3-R
  混写。
- 主库可保留的3条真实候选 C10/C11/C18 仅在语料审计中保留，未混入本 controlled
  bridge 正式指标。
