# E2：标准模式 vs 增强模式答案级实验

## 实验问题与假设

在固定的 `qa_v2.1-clean` E2 视图、同一模型、同一温度与同一主库索引下：

1. 现行增强模式是否比标准模式提高多属性、链式、表格数值题的答案完全正确率与可用率？
2. 单跳题是否只是无收益地变贵？
3. 增强模式的调用次数、prompt/completion/total token、TTFT、总延迟、回退率代价多大？

原假设是：增强可能在多属性/链式题上提升正确率，但成本 3–10 倍；单跳持平或略差。正式结果显示该假设没有得到支持：增强总体完全正确率 81/99（81.82%），标准为 92/99（92.93%）；单跳两者均 10/10。详见 [report.md](report.md)。

## 版本与可复现信息

- 分支：`exp/e2-mode-compare`（未合并、未推送）
- 正式运行代码提交：`2055b0f595ddf2ae2382c8e8b50cea16d95ae533`
- 报告/统计完善提交：`b72f4832885aa4797037c6a03a89f7679a70062d`
- 模型：provider `deepseek-flash`、模型 `deepseek-flash`、OpenAI 兼容端点 `https://api.deepseek.com`，`agent_capable=true`
- 温度：`0.0`
- Embedding：`BAAI/bge-m3`
- Reranker：`BAAI/bge-reranker-v2-m3`
- 主索引：Chroma collection `enterprise_knowledge`，22 docs / 865 chunks；关键词索引 865 行，缺失 0
- 冻结数据：`docs/experiments/datasets/qa_v2_clean_e2.json`，SHA-256 `619b5f73f631aed3f9ded85bfb256ff00cb6be9c0a73a6fcb98b6aef93fd9fac`
- 冻结清单：`manifest_clean.json`，SHA-256 `dd760c03ec63aef7682c8c2bd3319f99eeb2bd3c6e3006f7581374addc7491d0`
- E2 视图：99 题 = 89 可回答 + 10 `unanswerable`；10 条不可回答全部按 `judge_rule=must_refuse` 判定

## 运行协议

- 角色固定 `admin`，每题独立调用、`history=None`、不写会话表、无跨题上下文。
- 标准模式：真实意图路由 → 当前混合检索 + Reranker + seat off → 真实流式生成。
- 增强模式：现行 explicit 触发、chain pool/gap pool 开启，真实规划 → 子答案 → 可选第二轮 → 合成。
- 回答均为真实 LLM 调用；不缓存、不重放、不静默换模型或降级。
- 共 3 次完整重复。第 1 次用于准确率与四档；3 次共同用于调用/token/延迟，使重复运行与延迟样本对应同一工作负载。
- 延迟先对每题 3 次取中位数，再在 99 个题级中位数上报告 P50/P95；原始 594 条也保留。
- Reranker/Embedding 入口串行限速 0.8 s、瞬时错误最多指数退避重试 6 次、每题 LLM 瞬时异常最多重试 2 次。每次尝试立即写 `attempts.jsonl`，成功记录立即写 `results.jsonl`。

正式采集在 `418/594` 时被会话中断，随后用相同运行提交加 `--resume` 从未完成键继续；最终 594 个键各一条记录，无重复、无失败尝试。`attempts.jsonl` 记录全部 594 次成功尝试，汇总时按整个文件重算 token 与检索计数，避免续跑只统计后半段。

## 运行命令

```powershell
# 全量正式运行（新目录）
.\.venv\Scripts\python.exe backend\experiments\run_e2.py

# 同提交断点续跑（本次 418/594 后实际执行）
.\.venv\Scripts\python.exe backend\experiments\run_e2.py --resume

# 不调用 API，应用逐题复核并重建 judgments/metadata/report
.\.venv\Scripts\python.exe backend\experiments\run_e2.py --reuse-results

# 验证
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

## 相对 main 的代码差异

1. `llm.invoke` 新增可选 `usage` sink；显式传入时记录 API token 用量，不传时请求与返回契约不变。
2. `rag._prefixed_llm_answer` / `_fixed_answer` / `answer_question` 新增可选 `usage` 透传：
   - 流式：传给 `llm.stream`，并只在显式请求时随 `done` 事件回传；
   - 非流式：随结果回传；
   - 默认 API 不请求流式 usage、不增加返回字段。
3. 新增 `backend/experiments/run_e2.py`：冻结数据校验、真实双模式运行、逐调用 usage/异常/token 首字计时、检索限速重试、断点落盘、自动初判、复核覆盖、分类型统计、配对检验与报告。
4. 新增 `test_e2_usage.py` / `test_run_e2.py` 覆盖 usage 兼容、默认返回结构、重试、四档初判、must_refuse、统计和复核合并。
5. 未修改 E3 collection、E3 产物、冻结题库、门槛、提示词或生产默认策略；未混入 controlled bridge 数据。

## 判分与复核

- 自动初判读取冻结 `reference_answer / required_all / answer_must_contain / expected_behavior / judge_rule`。
- 最终四档由 `assistant-single-reviewer-v1` 逐题对照参考答案复核 198/198 条，理由保存在 [manual_review.json](manual_review.json)，自动档与最终档同时保存在 [judgments.json](judgments.json)。
- 分档口径：4 全部要点正确明确；3 核心事实正确但有缺单位、未决口径/不确定性等实质表达缺陷；2 至少一个核心要点缺失但仍有正确部分；1 核心结论错误或 `must_refuse` 下给出估算；0 空答、异常或可回答题被拒答。
- 这是单复核者（助手）复核，**不是双人独立人工标注，也没有 Cohen's kappa**。论文中必须如实写成单复核局限。

## 总体结果摘要

| 模式 | 4/3/2/1/0 | 完全正确率 | 可用率 | 平均调用 | 平均 token | TTFT P50/P95 ms | 总延迟 P50/P95 ms | 回退率 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 标准 | 92/2/0/3/2 | 92.93% | 94.95% | 2.00 | 4047.9 | 2451.7 / 4076.2 | 2589.7 / 4314.9 | 0% |
| 增强 | 81/6/10/2/0 | 81.82% | 87.88% | 4.87 | 11964.1 | 10514.8 / 25666.0 | 10958.0 / 26249.9 | 0% |

- 配对完全正确：增强−标准 = −11.11 pp，精确 McNemar `p=0.007385`，bootstrap 95% CI `[-19.19, -4.04] pp`。
- 可用率差 −7.07 pp，McNemar `p=0.092`；平均档位差 −0.131，95% CI `[-0.313, +0.040]`，这两个口径未达 0.05 显著。
- 增强/标准：平均调用 `2.44×`、平均 token `2.96×`、题级中位总延迟 `4.23×`；配对中位延迟差 `10,070.1 ms`，Wilcoxon `p=5.78e-18`。
- 全量执行：594/594 成功，2,041 次真实 LLM 调用，4,755,577 tokens（prompt 3,983,251 / completion 772,326）；1,565 次逻辑/网络检索，0 重试、0 回退、0 异常、0 usage 缺失。

## 产物

- `results.jsonl`：594 条逐题逐重复记录，含答案、四档（仅第 1 次）、usage、调用明细、TTFT/总延迟、trace、检索事件。
- `attempts.jsonl`：共 594 条最终尝试摘要；用于续跑与全量成本汇总。
- `judgments.json`：198 条准确率记录的自动档、最终档、理由与复核状态。
- `manual_review.json`：198 条单复核者逐题决定及 rubric。
- `metadata.json`：版本、冻结哈希、模型、协议、全量执行统计、汇总与配对统计。
- `report.md`：论文用总体/分类型/成本倍数/配对检验/回退与结论边界。

## 已知风险与混杂因素

1. **单复核者**：最终档由助手逐题复核，无人际一致性与第二人工标注；对冗长“证据缺失/口径冲突”表达的 3/4 档边界存在主观性。
2. **在线服务波动**：延迟包含 DeepSeek、SiliconFlow Embedding/Reranker 与网络耗时；0.8 s 限速本身也属于协议，但不会进入单次计时。三次重复可缓解、不能消除服务波动。
3. **单一模型与时点**：只验证当前 `deepseek-flash`；服务端模型版本或限流策略变化后需新实验，不复用本结果冒充。
4. **温度 0 不等于位级确定**：准确率只用第 1 次，后续同题答案可能有措辞差异；统计只基于冻结首轮。
5. **自动初判局限**：严格短语匹配会把等价表达判 3，也会把含“无法确认”但已给全正确事实的答案判低；因此自动档仅作初判，正式数字使用逐题复核档。
6. **结论范围**：只说明本冻结 E2 与现行增强实现；不能推导为一般多代理/规划方法无效，也不能混入 E3-A/E3-B 或 controlled bridge 结果。
7. **未做的事**：未在 clean test 上调 prompt/阈值，未修改题目/答案，未根据结果重跑；旧 75 题未进入本指标。
