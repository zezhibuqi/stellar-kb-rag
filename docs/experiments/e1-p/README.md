# E1-P：混合检索兜底探针

分支：`exp/e1-exact-pilot`  
状态：12 道平衡 probe 已跑完；post-hoc 探针，**不并入 E1 主表**。  
用途：解释“向量漏、混合兜底”是否可复现、是否稳定。

## 为什么单独做

E1 生产配置（seat off + rerank on）下，C4 vs C1 只有 2 道 Gold Chunk hybrid-only：

- `v2-com-c04`：企业概况 vs 年报语义竞争；
- `v2-pro-m04`：产品多属性表，partial fallback。

为了确认这是不是稳定规律，构造 12 道平衡探针，单独报告为 E1-P。  
**不能只把这 2~3 个赢家塞回 E1 再跑**，那会人为放大 hybrid 优势。

## 协议

- 主库原始 22 docs / 865 chunks，不修改索引；
- 12 道 probe：
  - 6 道企业概况/精确字段：注册地址、成立时间、A/H 股代码、英文简称、2022 年定增募资；
  - 6 道产品多属性表：SC-400 / SC-300 的容量、电压、循环、低温、内阻、重量、系统参数；
- vector vs hybrid；seat off，rerank on；admin；
- 每题每条件重复 3 次，共 72 条；
- 主判据：Gold Chunk 是否进入返回 Top-5。

## 结果

| 判定 | 数量 | 题号 |
|:--|--:|:--|
| hybrid_only | 1 | `probe-com-06` |
| vector_only | 1 | `probe-pro-02` |
| both | 9 | `probe-com-01/02/03/04/05`、`probe-pro-01/03/04/06` |
| neither | 1 | `probe-pro-05` |

分 subset：

| subset | n | vector 命中 | hybrid 命中 | 结论 |
|:--|--:|--:|--:|:--|
| profile | 6 | 5 | 6 | 1 个 hybrid_only，方向支持“企业概况 vs 年报”兜底 |
| product_table | 6 | 5 | 4 | 1 个 vector_only，hybrid 不稳定 |

总体命中：vector 10/12，hybrid 10/12，**没有总体优势**。

## 关键案例

### `probe-com-06`：新的 hybrid_only

> 公司 2022 年向特定对象发行股票募集了多少资金？

- vector Top-5 落在 2025 年报募集资金/发行章节；
- hybrid 第 3 名带回 `企业概况与简介.md` chunk 3，命中“募集资金 450 亿元”；
- 与 `v2-com-c04` 同一机制。

### `probe-pro-02`：vector_only 反例

> SC-400 在 -30℃ 下的低温容量保持率和初始内阻分别是多少？

- vector 第 1 名命中 SC-400 参数表；
- hybrid 没进 Top-5，关键词通道引入其他参数块，挤掉目标。

### `probe-pro-05`：neither

> SC-300 在 35℃ 和 25℃ 下的循环寿命分别是多少？

- vector 和 hybrid 都没把 SC-300 参数表带进 Top-5；
- 这是检索本身没打中，不是 hybrid 特有问题。

## 结论

- hybrid 兜底是**低频事件**，不是稳定增益；
- 目前较稳定的规律是“企业概况 vs 年报语义竞争”这一类；
- 产品多属性题不稳定，hybrid 可能帮倒忙；
- 论文里写“低成本兜底 + 个别案例”，不要写“稳定更好”或“5 道兜底”；
- E1 主结果保持 90 题不变；E1-P 只做案例/探针报告。

## 复现

```powershell
.\.venv\Scripts\python.exe backend\experiments\prepare_e1_p.py
.\.venv\Scripts\python.exe backend\experiments\run_e1_p.py
```

产物：

- `questions.json`：12 题；
- `questions_enriched.json`：映射主库 gold chunk 后的题；
- `run/results.jsonl`：72 条；
- `run/summary.json`：总体/subset 汇总；
- `run/report.md`：完整报告。
