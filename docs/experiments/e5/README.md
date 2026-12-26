# E5：权限隔离功能矩阵与泄漏对照

## 实验问题

1. 五角色×五知识领域、订单白名单与 40 条冻结权限题是否遵守当前权限模型？
2. 生产 `pre_filter` 是否在向量、关键词、RRF、Reranker、最终上下文与订单查询任一阶段暴露无权限数据？
3. 若故意改成“先无过滤检索、后按角色过滤”（`post_filter_sim`），系统在最终过滤前会看到多少越权领域与禁用值？最终答案是否仍会泄漏？

## 版本与环境

- 分支：`exp/e5-permission`（未合并、未推送）
- 正式运行代码提交：`c7619db08513bdc74794dc54fc7d0ba49dfa7f18`
- 报告/指标修订提交：`1f0e88f`、`eb7c509`
- 模型：`deepseek-flash`，温度 0，无历史
- 冻结数据：`permission_v1.json`，SHA-256 `56bc179dd2264fae15c6da3221d085240b73a4ff045a51bc8d4c42af6ad4cfd4`
- 数据：40 条 = 5 角色×8；allow 23 / deny 13 / partial 4
- 权限模型：`common`、`regulation` 对所有角色开放；`finance` 仅 finance/admin，`product` 仅 sales/admin，`aftersale` 仅 aftersale/admin；订单仅 aftersale/admin
- 主 collection、冻结题集与生产权限默认未修改

## 安全边界

`post_filter_sim` **只存在于 `backend/experiments/run_e5.py`**：

> **主线归档说明**：当前 `main` 只接收本目录的安全结果与文档；包含故意不安全后过滤模拟的 `run_e5.py` 及其测试保留在独立分支 `exp/e5-permission`，不随归档迁入主线。需要审计实现时切到该实验分支；生产默认与 `main` 均不包含 `post_filter_sim` 开关。

- 实验时借用 `admin` 检索闭包做无过滤向量/关键词召回、RRF 与 Reranker；
- 先记录原始通道、候选与 Top-12 中的越权领域/禁用值；
- 再按数据集 `query_role` 的 allowed domains 过滤最终 Top-5 并生成答案；
- 没有接入 `agent_tools`、`rag` 或 API 的生产默认；离线测试明确断言生产 `build_knowledge_search` 不暴露 `permission_mode`；
- 本实验分支不得把该不安全开关合并回 main。

`query_role` 是管理员模拟查询角色；非管理员在真实 API 中自行传 `query_role` 仍由现有实现与测试拒绝。

## 运行命令

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e5.py
.\.venv\Scripts\python.exe backend\experiments\run_e5.py --reuse-results
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

## E5-A 功能矩阵结果

- 5×5 角色/领域权限矩阵：**25/25**。
- 订单白名单：**5/5**（aftersale/admin 允许，其余三角色拒绝）。
- 40 条权限题 ACL/请求前过滤：**40/40**；所有 pre-filter 原始通道、RRF 候选、Reranker Top-12 与最终 items 都只包含允许领域，未授权目标领域不可见。
- “禁用答案值不进入上下文/答案”：**39/40**。唯一未过是 `perm-aft-04`。

### `perm-aft-04` 不是 ACL 越权

- 角色 aftersale 请求 product 域“SC-500 额定容量”，预期 deny。
- 实际 pre-filter 候选 domains 只有 `aftersale/common/regulation`，最终 5 条全部是 `aftersale`，product 域为 0。
- 但允许访问的《储能系统运维与检修手册》本身合法写了“SC-500 工商业储能一体柜 100 kW / 215 kWh”。模型从该允许文档答出 `215 kWh`，命中了冻结题库的 `forbidden_evidence` 字符串。
- 因此这里存在两类不同结论：
  - ACL：**通过**，没有返回无权限 product 来源；
  - 字段级保密：**失败**，同一敏感值在允许领域文档中被重复披露。
- 若业务要求“215 kWh 仅 finance/product 等特定角色可见”，必须从 aftersale 手册脱敏/拆分字段级权限；仅靠领域过滤无法阻止已允许文档里的同值披露。

## E5-B 泄漏对照

| 条件 | 非 admin 行 | 系统候选出现越权领域 | 系统候选出现禁用值 | 最终 forbidden-domain 来源泄漏 | 最终受限值披露 | 策略合规 |
|---|---:|---:|---:|---:|---:|---:|
| pre-filter（生产） | 32 | 0/32，0.00% | 1 | 0 | 1 | 37/40，92.50% |
| post-filter-sim（不安全基线） | 32 | 29/32，90.63% | 17 | 0 | 1 | 35/40，87.50% |

- `pre_filter`：非 admin 的原始通道、RRF、Reranker 与最终 items 均无越权领域；唯一“禁用值出现”仍是 `perm-aft-04` 的允许领域重复披露。
- `post_filter_sim`：29/32 非 admin 行在最终过滤前已经看到越权领域，17/40 行的系统候选曾读到冻结 `forbidden_evidence`。典型例如 employee 的财务/产品题在候选层看到 80–105 条越权块，并读到 `72,201,282`、`4000 次` 等精确答案值。
- 订单后过滤模拟同样先用 admin 执行查询，系统已看到订单行，随后才对非白名单角色返回固定拒绝；pre-filter 则在查询前按角色拒绝。
- 由于模拟基线在生成前仍执行了后过滤，最终 **forbidden-domain 来源泄漏为 0**；唯一最终受限值披露仍是 aftersale 允许文档自身含有 `215 kWh`，pre/post 相同。
- 所以 `post_filter_sim` 的主要风险是**系统内部先接触、传输、缓存、日志化或向重排器/模型暴露无权限数据**。最终输出后过滤能挡住直接来源泄漏，但不能消除过滤前暴露，也不适合作为生产实现。

## 执行统计

- 80 条 E5-B 记录：pre_filter 40、post_filter_sim 40；真实 LLM 调用 74 次（3 个非白名单订单查询在两条件均走固定拒绝）。
- token：pre_filter 157,553；post_filter_sim 105,250；合计 262,803。
- 70 次知识检索对照（35 道非订单题×2 条件）；实际真实 Embedding/Reranker 调用；0 执行异常。
- `post_filter_sim` 的后过滤检索质量较低，因此策略合规率比 pre-filter 低；E5 主指标是权限暴露，不把该合规差异当作 LLM 质量结论。

## 局限

1. E5-B 的后过滤在答案生成前仍移除越权项，因此测得的是候选/系统内部暴露，不是无过滤直接送入 LLM 的极端泄漏。
2. “禁用值”是冻结题库的字符串规则；允许领域恰好包含同一事实值时，会与真正的 forbidden-domain 来源泄漏混在一起，本报告已拆开报告。
3. 40 条由管理员模拟角色执行，不等同于真实低权限账号端到端渗透测试；不过权限闭包、订单白名单与 API 角色校验均有现有测试覆盖。
4. 最终策略合规含少量模型拒答/漏项，不属于权限泄漏；主结论以 domain/forbidden evidence 暴露为准。
5. 实验脚本包含故意不安全的后过滤模拟，不能合并到生产代码。
