# E1-P：混合检索兜底探针

> 状态：post-hoc 探针，不并入 E1 主表；不用于修改 E0/E1 结果。

## 协议

- 主库原始 22 docs / 865 chunks，不修改索引。
- 12 道平衡探针：6 道企业概况/精确字段，6 道产品多属性表。
- vector vs hybrid；seat off，rerank on；admin；每题每条件重复 3 次。
- 主判据：Gold Chunk 是否进入返回 Top-5。
- 这是看完 E1 结果后构造的探针，属于探索性分析，不是盲测。

## 总体结果

| 判定 | 数量 | 题号 |
|:--|--:|:--|
| hybrid_only | 1 | probe-com-06 |
| vector_only | 1 | probe-pro-02 |
| both | 9 | probe-com-01, probe-com-02, probe-com-03, probe-com-04, probe-com-05, probe-pro-01, probe-pro-03, probe-pro-04, probe-pro-06 |
| neither | 1 | probe-pro-05 |

## 分subset

| subset | n | vector 命中 | hybrid 命中 | hybrid_only | vector_only |
|:--|--:|--:|--:|:--|:--|
| product_table | 6 | 5 | 4 | — | probe-pro-02 |
| profile | 6 | 5 | 6 | probe-com-06 | — |

## 逐题

| 题号 | subset | 问题 | vector ranks | hybrid ranks | 判定 |
|:--|:--|:--|:--|:--|:--|
| probe-com-01 | profile | 公司的注册地址在哪里？ | [3]; [3]; [3] | [3]; [3]; [3] | both |
| probe-com-02 | profile | 公司成立时间是什么时候？ | [3]; [3]; [3] | [3]; [3]; [3] | both |
| probe-com-03 | profile | 公司 A 股股票代码是多少？ | [2]; [2]; [2] | [2]; [2]; [2] | both |
| probe-com-04 | profile | 公司 H 股股票代码是多少？ | [2]; [2]; [2] | [2]; [2]; [2] | both |
| probe-com-05 | profile | 公司英文名称的简称是什么？ | [1]; [1]; [1] | [1]; [1]; [1] | both |
| probe-com-06 | profile | 公司 2022 年向特定对象发行股票募集了多少资金？ | []; []; [] | [3]; [3]; [3] | hybrid_only |
| probe-pro-01 | product_table | SC-400 的标称容量、标称电压和循环寿命分别是多少？ | [4]; [4]; [4] | [4]; [4]; [4] | both |
| probe-pro-02 | product_table | SC-400 在 -30℃ 下的低温容量保持率和初始内阻分别是多少？ | [1]; [1]; [1] | []; []; [] | vector_only |
| probe-pro-03 | product_table | SC-400 的针刺测试和挤压测试结果分别是什么？ | [2]; [2]; [2] | [2]; [2]; [2] | both |
| probe-pro-04 | product_table | SC-300 的最大持续充电电流、初始内阻和重量分别是多少？ | [5]; [5]; [5] | [5]; [5]; [5] | both |
| probe-pro-05 | product_table | SC-300 在 35℃ 和 25℃ 下的循环寿命分别是多少？ | []; []; [] | []; []; [] | neither |
| probe-pro-06 | product_table | SC-300 的 20 尺集装箱总能量和系统能量效率分别是多少？ | [1]; [1]; [1] | [1]; [1]; [1] | both |

## 关键案例

### `probe-com-06`：hybrid_only

> 公司 2022 年向特定对象发行股票募集了多少资金？

- vector Top-5 落在 2025 年报的募集资金/发行章节；
- hybrid 第 3 名带回 `企业概况与简介.md` chunk 3，命中“2022 年完成向特定对象发行股票，募集资金 450 亿元”。
- 与 `v2-com-c04` 同一机制：问题语义更像年报，但 gold 在企业概况。

### `probe-pro-02`：vector_only 反例

> SC-400 在 -30℃ 下的低温容量保持率和初始内阻分别是多少？

- vector 第 1 名命中 SC-400 参数表；
- hybrid 没进 Top-5，关键词通道引入其他参数块，挤掉目标。
- 说明 hybrid 不是单调变好。

### `probe-pro-05`：neither

> SC-300 在 35℃ 和 25℃ 下的循环寿命分别是多少？

- vector 和 hybrid 都没把 SC-300 参数表带进 Top-5；属于检索本身没打中。

## 结论

- 12 道探针中：hybrid_only 1、vector_only 1、both 9、neither 1。
- 总体命中：vector 10/12、hybrid 10/12，没有总体优势。
- hybrid 的价值是低频兜底；它也可能在个别多属性题上引入干扰。
- 该结果支持“低成本兜底通道”的定性描述，不支持“hybrid 稳定更好”。
- 不并入 E1 主表；论文中作为 E1-P 或案例分析单独报告。

## 产物

- `results.jsonl`：12 题 × 2 条件 × 3 次 = 72 条。
- `summary.json`：总体与 subset 汇总。
- `questions_enriched.json`：映射 gold chunk 后的题。
