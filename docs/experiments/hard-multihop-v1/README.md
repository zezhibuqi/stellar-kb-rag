# hard-multihop-v1：高难度链式/多跳题集

分支：`exp/e1-exact-pilot`  
状态：**题集与独立语料已冻结**；dev 准入通过；其中 15 题已纳入 `combined-e2-v1` 的 E2 pilot，结果见该目录；独立第二次 E3 尚未正式运行。  
用途：在 pilot1+pilot2 合并语料上，做第二轮 E3（链式触发）与 E2（多跳答案质量）。

## 1. 语料

- 来源：pilot1 + pilot2 合并；pilot2 已包含 pilot1 的 01~05，故基础为 13 篇。
- 拆分为 **14 篇 / 110 chunks**：
  - 原 `03_supplier_cert_registry.md` 拆成：
    - `03a_supplier_directory.md`：供应商、编码、合同，不写证书号；
    - `03b_supplier_certificates.md`：证书编号，不写产品型号/SC-500，避免首轮泄漏；
  - 原 `04_policy_clauses_versions.md` 替换为：
    - `04a_policy_current.md`：当前版本与当前数值，不写旧版数值；
  - 旧版数值继续放在 `09_policy_archive_old_versions.md`。
- 独立 collection：`hard_multihop_v1`；独立库：`backend/data/hard-multihop-v1`；**不修改主 Chroma**。

## 2. 题集

共 **19 题**：

| 类型 | 数量 | 题号 | 用途 |
|:--|--:|:--|:--|
| sequential_dependency | 8 | HS-01 ~ HS-08 | E3 链式正例 |
| multi_fact_parallel | 7 | HM-01 ~ HM-07 | E2 高难度多跳/多事实 |
| single_hop | 4 | HC-01 ~ HC-04 | E3 单跳负例 |

链式题统一采用“产品/部件 → 供应商 → 证书”二跳模板：

- 第一跳：从《产品兼容性矩阵》或《供应商目录》确定 PCS/液冷板/消防系统的供应商；
- 第二跳：从《供应商认证证书清单》取该供应商的证书编号；
- 证书清单不写 SC-500/PCS 型号，因此首轮不会直接泄漏第二跳目标。

多跳题覆盖：

- 产品矩阵 + 备件目录（HM-02、HM-05）；
- 备件寿命差（HM-03）；
- 制度当前值（HM-04）；
- 制度版本差（HM-07）；
- 历史财务表（HM-06）。

## 3. dev 准入结果

- 中间实体可见：8/8；
- 首轮目标泄漏：**0/8**；
- 规划运行：24 次（8 题 × 3 次）；
- 稳定产出 `depends_on`：**8/8**；
- 依赖占位符：全部使用 `{id}`。

详见 [dev/report.md](dev/report.md)。

## 4. 视图

- [questions.json](questions.json)：原始题 + gold anchors；
- [questions_enriched.json](questions_enriched.json)：映射 gold chunks 后的题；
- [questions_e3.json](questions_e3.json)：19 题，E3 视图；
- [questions_e2.json](questions_e2.json)：19 题，E2 视图；
- [manifest.json](manifest.json)：语料/题集/dev gate/hash 冻结信息；
- [build.json](build.json)：14 docs / 110 chunks 构建记录。

## 5. 怎么用

### 第二次 E3

- 数据：`questions_e3.json`；
- 条件：Before `coverage_only + chain off`，After `explicit + chain on`；
- 建议先跑 dev：确认 8 条链式题仍稳定产出依赖、0 泄漏；
- 控制：4 条单跳不应触发；7 条多跳题用于观察是否被误建依赖。

### 第二次 E2

- 数据：`questions_e2.json`；
- 判分：`required_all` 完整命中为 4 分；缺项按 3/2/1 分档；
- 重点看：多跳题是否完整回答，而不是只答到一个子项；
- 可与标准模式/增强模式对比，但本次题集是 hard subset，不是全量 E2。

## 6. 限制

- 8 条链式题都是供应商-证书二跳模板，题型集中；不能代表所有链式类型。
- 语料是 pilot1+pilot2 合并后的人工诊断语料，不是生产主库。
- 独立第二次 E3 尚未正式运行；E2 已通过 `combined-e2-v1` 完成单次配对 pilot，不能与本目录 dev gate 混为正式 E3 结论。
- 多跳题 HM-01~HM-07 未做 E3 依赖检查；它们主要用于 E2。

## 7. 复现

```powershell
.\.venv\Scripts\python.exe backend\experiments\build_hard_multihop.py --rebuild
.\.venv\Scripts\python.exe backend\experiments\prepare_hard_multihop.py
.\.venv\Scripts\python.exe backend\experiments\run_hard_multihop_dev.py
.\.venv\Scripts\python.exe backend\experiments\freeze_hard_multihop.py
```
