# E3-A 固定 plan 机制实验报告

## 目的与协议

绕过 LLM 规划，只验证 `depends_on → 占位符填实 → chain pool → 新证据 → 答案`。

- 8 条真顺序依赖 + 4 条多事实并行；每题 ChainOff/ChainOn × 3 次，共 72 条。
- 首轮子答案与证据是冻结 fixture；首轮不调用 LLM，不启用 gap、算术修复或响应缓存。
- ChainOff：coverage_only + chain off + gap off；ChainOn：explicit + chain on + gap off。
- 第二跳子答案与最终合成都真实调用；相同第二跳检索可复用检索缓存，但 LLM 不缓存。

- 代码提交：`004f126e15bc2d081c8c987d72b066add74f7834`；分支：`exp/e3-trigger`。
- 模型：`deepseek-flash`；温度：`0.0`。
- 计划集：`docs/experiments/e3-a/fixed_plans.json`；SHA-256 `12a2e410b0dce039b47ec78006a2612527b11acf4a9d80b2af8723d375b2e27c`。
- 运行命令：`python.exe backend/experiments/run_e3a.py --out-dir 'docs\experiments\e3-a' --pace-seconds 0.8 --max-retries 6 --retry-backoff-seconds 10`。

## 机制结果

| 条件 | 类型 | 记录数 | chain 触发/子题 | 占位符填实 | 第二跳证据命中 | 答案档分布 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| ChainOff | sequential_dependency | 24 | 0 | 0 | 0 | 0×24 |
| ChainOff | multi_fact_parallel | 12 | 0 | 0 | 0 | 4×12 |
| ChainOn | sequential_dependency | 24 | 24 | 24 | 24 | 4×24 |
| ChainOn | multi_fact_parallel | 12 | 0 | 0 | 0 | 4×12 |

## 机制门槛

- 8 条依赖 plan 中，ChainOn 填实并命中第二跳证据：8/8（要求 ≥7）。
- ChainOff 满足填实并命中：0/8（要求 0）。
- 4 条并行 plan 中，ChainOn 进入 chain：0/4（要求 0）。
- 总判定：**PASS**。

## 成本

| 条件 | 平均 LLM 调用 | 其中二轮子答案调用 | 平均 tokens | 其中二轮 tokens | 平均墙钟 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| ChainOff | 1.00 | 0.00 | 1933 | 0 | 1966 |
| ChainOn | 1.67 | 0.67 | 4936 | 1600 | 3038 |

> 首轮 fixture 不计 LLM/token/延迟；墙钟只含条件特定的第二跳与合成调用，不包含固定首轮构造成本，不能直接外推生产端到端延迟。

## 逐 plan 审计

| Plan | 类型 | ChainOff 档位 | ChainOn 档位 | Off chain | On chain/填实/证据 |
| --- | --- | --- | --- | ---: | --- |
| A-D01 | sequential_dependency | 0/0/0 | 4/4/4 | 0 | 3/3/3 |
| A-D02 | sequential_dependency | 0/0/0 | 4/4/4 | 0 | 3/3/3 |
| A-D03 | sequential_dependency | 0/0/0 | 4/4/4 | 0 | 3/3/3 |
| A-D04 | sequential_dependency | 0/0/0 | 4/4/4 | 0 | 3/3/3 |
| A-D05 | sequential_dependency | 0/0/0 | 4/4/4 | 0 | 3/3/3 |
| A-D06 | sequential_dependency | 0/0/0 | 4/4/4 | 0 | 3/3/3 |
| A-D07 | sequential_dependency | 0/0/0 | 4/4/4 | 0 | 3/3/3 |
| A-D08 | sequential_dependency | 0/0/0 | 4/4/4 | 0 | 3/3/3 |
| A-P01 | multi_fact_parallel | 4/4/4 | 4/4/4 | 0 | 0/0/0 |
| A-P02 | multi_fact_parallel | 4/4/4 | 4/4/4 | 0 | 0/0/0 |
| A-P03 | multi_fact_parallel | 4/4/4 | 4/4/4 | 0 | 0/0/0 |
| A-P04 | multi_fact_parallel | 4/4/4 | 4/4/4 | 0 | 0/0/0 |

## 解释边界

- 本实验只回答固定 plan 下 chain 机制是否工作，不回答规划器能否稳定产出依赖。
- 首轮答案由 Gold fixture 固定，排除了 coverage/实体抽取波动；不能写成真实规划准确率。
- 合成分别真实调用但不使用响应缓存；3 次重复只描述答案与延迟稳定性。
- 与 E3-B 使用不同事实和题目；不修改冻结 clean 数据与主索引。

## 产物

- `results.jsonl`、`metadata.json`、`judgments.json`、`manual_review.json`。
