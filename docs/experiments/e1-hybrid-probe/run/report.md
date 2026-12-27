# E1 hybrid probe：新增类似题

## 协议

- 主库 22 docs / 865 chunks；不修改索引。
- 12 道新增探针题：6 道企业概况/精确字段，6 道产品多属性表。
- vector vs hybrid；seat off，rerank on；每题每条件重复 3 次。
- 主判据：Gold Chunk 是否进入返回 Top-5。

## 结果

| 题号 | 子集 | 问题 | vector ranks | hybrid ranks | 判定 |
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

## 汇总

- hybrid_only：1
- vector_only：1
- both：9
- neither：1

## 关键案例

### `probe-com-06`：新的 hybrid_only

> 公司 2022 年向特定对象发行股票募集了多少资金？

- vector Top-5：2025 年报的募集资金/发行章节，没有 `企业概况与简介.md`；
- hybrid Top-5 第 3 条：`企业概况与简介.md` chunk 3，命中“2022 年完成向特定对象发行股票，募集资金 450 亿元”。

这和 `v2-com-c04` 同一机制：问题语义更像年报，但 gold 在企业概况；关键词通道把企业概况带回。

### `probe-pro-02`：vector_only 反例

> SC-400 在 -30℃ 下的低温容量保持率和初始内阻分别是多少？

- vector：第 1 名命中 SC-400 参数表 chunk 1；
- hybrid：Top-5 没有命中，关键词通道引入的其他参数块把目标挤掉。

说明 hybrid 不是单调变好；在个别多属性题上，关键词通道会带来干扰。

### `probe-pro-05`：两边都没中

> SC-300 在 35℃ 和 25℃ 下的循环寿命分别是多少？

vector 和 hybrid 都没有把 SC-300 参数表 chunk 1 带进 Top-5；这是检索本身没打中，不是 hybrid 特有问题。

## 判读

- 12 道新增探针中只有 1 道 hybrid_only、1 道 vector_only，9 道两边都中，1 道两边都没中。
- 这确认了“hybrid 兜底是低频事件”，但不支持“hybrid 稳定更好”；它偶尔能救回，也可能在个别题上引入干扰。
- `probe-com-06` 与 `v2-com-c04` 构成同一类“企业概况 vs 年报语义竞争”的规律；产品多属性题则不稳定。
- 这是新增探针，不是冻结 clean test；只用于解释机制，不进入 E1 主表。
- 如果继续扩题，应优先围绕“profile vs annual report”这类语义竞争构造，而不是继续堆普通精确编码题。

## 产物

- `results.jsonl`：12 题 × 2 条件 × 3 次重复，共 72 条。
- `questions_enriched.json`：映射 gold chunk 后的题。
- `report.md`：本报告。
