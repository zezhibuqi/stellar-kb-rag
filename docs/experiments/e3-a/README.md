# E3-A 固定 plan 链式机制实验

## 目的

绕过 LLM 规划，只验证固定 `depends_on` 下：

`占位符填实 → chain pool → 第二跳证据 → 最终答案`

是否真实发生。本实验不回答“规划器能否稳定建链”，也不与 E3-B 共用事实或题目。

## 冻结材料与协议

- 计划集：`docs/experiments/e3-a/fixed_plans.json`（`e3-a-fixed-plans-v1`），
  SHA-256 `12a2e410b0dce039b47ec78006a2612527b11acf4a9d80b2af8723d375b2e27c`。
- 8 条 `sequential_dependency` + 4 条 `multi_fact_parallel`，每条 3 次重复。
- 首轮子答案/证据是冻结 fixture（金标中间实体或并行答案 + 主库 Gold Evidence），
  不调用规划器或首轮 LLM。
- ChainOff：`coverage_only + chain off + gap off`。
- ChainOn：`explicit + chain on + gap off`。
- 不启用 gap 池、合成算术修复、LLM 响应缓存；第二跳子答案和最终合成分别真实调用。
- 模型 `deepseek-flash`、温度 0、admin；Embedding/Reranker 与主库检索参数不变。
- 真实运行代码提交：`004f126e15bc2d081c8c987d72b066add74f7834`。

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e3a.py `
  --out-dir docs\experiments\e3-a `
  --pace-seconds 0.8 --max-retries 6 --retry-backoff-seconds 10
```

## 结果

| 条件 | 类型 | 记录 | chain 子题 | 占位符填实 | 第二跳证据命中 | 复核答案档 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| ChainOff | sequential_dependency | 24 | 0 | 0 | 0 | 0×24 |
| ChainOn | sequential_dependency | 24 | 24 | 24 | 24 | 4×24 |
| ChainOff | multi_fact_parallel | 12 | 0 | 0 | 0 | 4×12 |
| ChainOn | multi_fact_parallel | 12 | 0 | 0 | 0 | 4×12 |

- 依赖 plan：ChainOn 8/8 条均填实并命中第二跳证据，ChainOff 0/8；门槛≥7/8，**PASS**。
- 并行 plan：ChainOn 0/4 进入 chain，**PASS**。
- 72/72 有效，0 异常、0 usage 缺失；0 限流重试。
- 共 96 次条件特定 LLM 调用、247,291 tokens：
  - ChainOff 平均 1.00 调用、1,933 tokens/条；
  - ChainOn 平均 1.67 调用、4,936 tokens/条，其中第二跳子答案平均多 0.67 调用、
    1,600 tokens/条。
- 检索控制器 24 个唯一网络查询、48 次跨重复复用；首轮 fixture 不混入调用/token/耗时。

## 判分与日志修正

- 自动关键词判分会把 ChainOff 的“复述问题后明确说未找到依据”误判为命中；逐题复核后
  ChainOff 24 条真依赖答案均为 0 分拒答，ChainOn 24 条与并行 48 条均为 4 分。
- 首跑发现原 A-D04“远程诊断 2 小时”目标事实已在第一跳备件名录中出现；该泄漏 plan
  已废弃，改用运维手册 `(52,4)` 的长期高温维护周期，最终结果只使用修正后 72 条。
- 首轮 fixture 的构造不计成本/延迟；报告中的墙钟仅含第二跳与合成，不能外推生产端到端。

## 解释边界

- 机制有效：固定依赖和中间实体后，chain pool 会填实占位符、检索并带回目标证据，
  3 次重复答案均正确。
- 这不是规划器产出率，也不是端到端生产准确率；下一阶段 E3-B 才验证规划器建链与真实
  合成稳定性。
- 结果只适用于受控固定 plan，不写入生产默认或 clean 指标。

## 产物

- `fixed_plans.json`：12 条冻结 plan 与首轮/第二跳 Gold Evidence。
- `results.jsonl`：72 条逐次 trace、mechanism 审计、usage 与答案。
- `judgments.json` / `manual_review.json`：自动档、最终复核档及理由。
- `metadata.json`：代码、模型、计划 SHA、检索缓存与汇总。
- `report.md`：机制表、门槛、成本与逐 plan 审计。
