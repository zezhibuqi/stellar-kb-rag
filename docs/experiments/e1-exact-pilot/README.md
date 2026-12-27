# E1 精确匹配 pilot

分支：`exp/e1-exact-pilot`  
状态：pilot 已跑，**未观察到 hybrid 信号；不进入 v2**。  
主库 `enterprise_knowledge` 未被修改；pilot 使用独立 collection `e1_exact_pilot_v1`。

## 目的

验证一个问题：当语料包含精确型号、编码、证书号、条款号、版本号和数字时，混合检索（vector + project keyword）是否比纯向量更容易把目标 chunk 送进 Top-5。

## 规模

- 5 篇 pilot 文档：产品兼容矩阵、备件编码目录、供应商认证台账、制度条款版本表、术语缩略语；
- 30 chunks；
- 26 题：18 exact（12 code/ID + 6 numeric）+ 8 semantic；
- C1 vector / C2 FTS5 trigram BM25 / C3 project keyword / C4 hybrid；seat off，rerank on。

## 结果

| 子集 | C1 vector | C2 BM25 | C3 keyword | C4 hybrid |
|:--|--:|--:|--:|--:|
| exact (18) | 100.00% | 100.00% | 100.00% | 100.00% |
| semantic (8) | 87.50% | 50.00% | 87.50% | 87.50% |
| overall (26) | 96.15% | 84.62% | 96.15% | 96.15% |

C4 vs C1、C4 vs C3 均为 0 胜 / 0 负 / 26 平，排名也完全相同。

## 为什么没有信号

- 30 chunks 正好等于 `AGENT_RETRIEVE_K=30` 和 fusion top=30；raw Top-30 覆盖整个语料库，所有通道都能看到全部 chunk，候选生成没有竞争。
- exact 题的目标块都在唯一 chunk，bge-m3 能直接编码型号/编号；BM25 exact 也 18/18，说明题目太“干净”。
- 因此这不是“hybrid 无效”的证据，而是 pilot 太小、太容易，无法区分通道。

## 结论

**不进入 v2。** 如果继续，应先做 pilot-2：

1. 8~12 篇、>100 chunks，加入大量相似型号/编码/数字的干扰文档；
2. 目标 chunk 要在 vector raw Top-30 之外、keyword Top-80 之内；
3. 记录 raw rank，而不只看最终 Hit@5；
4. exact 题不要都落在唯一 chunk 上。

## 复现

```powershell
.\.venv\Scripts\python.exe backend\experiments\build_e1_exact_pilot.py --rebuild
.\.venv\Scripts\python.exe backend\experiments\prepare_e1_exact_pilot.py
.\.venv\Scripts\python.exe backend\experiments\run_e1_exact_pilot.py
```

产物：

- `corpus/`：5 篇 pilot 文档；
- `questions.json`：26 题原始题；
- `questions_enriched.json`：映射 gold chunk 后的题；
- `run/results.jsonl`：104 条逐题记录；
- `run/summary.json`：总体/子集/配对汇总；
- `run/report.md`：完整报告。
