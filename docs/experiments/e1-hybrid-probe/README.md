# E1 hybrid probe：新增类似题

> 已整理为正式独立探针 **E1-P**：见 `docs/experiments/e1-p/`。  
> 本目录保留为第一次 probe 的工作记录；正式引用请用 E1-P。

分支：`exp/e1-exact-pilot`  
状态：12 道新增探针已跑完；主库未修改。  
用途：解释“向量漏、混合兜底”的规律，不进入 E1 主表。

## 题目来源

基于 E1 中两个 hybrid-only 案例的机制构造：

- `v2-com-c04`：企业概况 vs 年报的语义竞争；
- `v2-pro-m04`：产品多属性表，关键词命中具体属性块。

本 probe 共 12 题：

- 6 道企业概况/精确字段：注册地址、成立时间、A/H 股代码、英文简称、2022 年定增募资；
- 6 道产品多属性表：SC-400 / SC-300 的容量、电压、循环、低温、内阻、重量、系统参数等。

## 结果

| 判定 | 数量 |
|:--|--:|
| hybrid_only | 1 |
| vector_only | 1 |
| both | 9 |
| neither | 1 |

### hybrid_only

`probe-com-06`：

> 公司 2022 年向特定对象发行股票募集了多少资金？

- vector Top-5 落在 2025 年报募集资金章节，gold 在企业概况 chunk 3；
- hybrid 把 `企业概况与简介.md` chunk 3 带回第 3 名。

这与 `v2-com-c04` 同机制：问题语义更像年报，但答案在企业概况；关键词通道兜底。

### vector_only 反例

`probe-pro-02`：

> SC-400 在 -30℃ 下的低温容量保持率和初始内阻分别是多少？

- vector 第 1 名命中 SC-400 参数表；
- hybrid 反而没进 Top-5，关键词通道引入其他参数块，挤掉目标。

说明 hybrid 不是单调变好。

### 两边都没中

`probe-pro-05`：

> SC-300 在 35℃ 和 25℃ 下的循环寿命分别是多少？

vector 和 hybrid 都没把 SC-300 参数表带进 Top-5，属于检索本身没打中。

## 结论

- hybrid 兜底是**低频事件**：12 道新增探针中只有 1 道 hybrid_only；
- 它不是稳定增益，个别题上会反向（1 道 vector_only）；
- 目前较稳定的规律是“企业概况 vs 年报语义竞争”这一类，产品多属性题不稳定；
- 写论文时用“个别兜底 + 低成本”即可，不要写成“hybrid 稳定更好”。

## 复现

```powershell
.\.venv\Scripts\python.exe backend\experiments\prepare_e1_hybrid_probe.py
.\.venv\Scripts\python.exe backend\experiments\run_e1_hybrid_probe.py
```

产物：

- `questions.json`：12 题原始题；
- `questions_enriched.json`：映射主库 gold chunk 后的题；
- `run/results.jsonl`：72 条逐题记录；
- `run/report.md`：完整报告。
