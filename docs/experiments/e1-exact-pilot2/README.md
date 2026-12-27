# E1 精确匹配 pilot2

分支：`exp/e1-exact-pilot`  
状态：pilot2 已跑，**仍无 hybrid 信号；不进入 v2**。  
主库 `enterprise_knowledge` 未修改；pilot2 使用独立 collection `e1_exact_pilot2_v1`。

## 目的

pilot1 的问题是语料只有 30 chunks，raw Top-30 覆盖全库，无法区分通道。pilot2 扩到：

- 5 篇基础文档 + 7 篇干扰文档；
- 13 篇 / 102 chunks；
- 干扰内容包括区域型号、历史备件、供应商归档、旧版制度、术语别名、历史项目合同、历史财务表；
- 26 题不变：18 exact（12 code/ID + 6 numeric）+ 8 semantic。

## 结果

| 子集 | C1 vector | C2 BM25 | C3 keyword | C4 hybrid |
|:--|--:|--:|--:|--:|
| exact（18） | 100.00% | 100.00% | 100.00% | 100.00% |
| semantic（8） | 87.50% | 50.00% | 87.50% | 87.50% |
| overall（26） | 96.15% | 84.62% | 96.15% | 96.15% |

C4 vs C1、C4 vs C3 均为 0 胜 / 0 负 / 26 平；目标块排名完全相同。

## 诊断

- 102 chunks 已大于 top30，但 vector raw Top-30 在 exact 子集仍是 100%；
- bge-m3 对型号、证书号、条款号、精确数字的编码能力比预期强，相似干扰没有把目标挤出候选；
- 因此 RRF 没有可补的缺口；
- 继续靠加普通语料制造 hybrid 优势，会变成人为构造 vector 失败场景。

## 结论

**pilot2 仍无信号，不进入 v2。**  
hybrid 可以作为可配置能力保留，但论文不应写成“混合检索显著优于纯向量”；更稳的写法是：

> 在当前 bge-m3 + bge-reranker 组合下，精确标识符/数字题的候选召回已接近饱和，混合检索没有显著增益；混合检索更适合作为精确字面场景的可选通道，而不是默认最优。

如果未来还要验证 hybrid，应先找到真实查询中“语义相似但精确 token 不同、reranker 也救不回”的失败样本，而不是继续加语料。

## 复现

```powershell
.\.venv\Scripts\python.exe backend\experiments\build_e1_exact_pilot2.py --rebuild
.\.venv\Scripts\python.exe backend\experiments\prepare_e1_exact_pilot2.py
.\.venv\Scripts\python.exe backend\experiments\run_e1_exact_pilot2.py
```

产物：

- `corpus/`：13 篇 pilot2 文档；
- `questions.json`：26 题；
- `questions_enriched.json`：映射 gold chunk 后的题；
- `run/results.jsonl`：104 条逐题记录；
- `run/summary.json`：总体/子集/配对汇总；
- `run/report.md`：完整报告。
