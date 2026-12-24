# E1-S 关键词席位策略消融

## 目的

区分当前关键词席位负收益来自“第 2、4 位插队”“缺少字面门槛”“重复插入”还是
“挤占自然 Top-5”，并决定生产默认。

## 数据与冻结门槛

- test：`docs/experiments/datasets/qa_v2_clean_e1.json`（90 条）
- dev：`docs/golden_set.json`（旧 75 题，仅用于门槛校准）
- 条件：C4 混合检索（主）、C3 项目关键词（辅）
- 门槛：`seat-gate-v1`，高 IDF 词要求 `df <= 8`，排除宽泛词，并保护型号、
  带单位数字、引号词；阈值在测试前冻结。
- 代码提交：`67527d35a5ce74de6eb3d4bff079a09c67f954e0`

## 协议

每个通道 ×90 题仅调用一次 Reranker，捕获 `pre_seat_ranked` Top-12；S0–S5
通过纯函数离线回放，同一题使用同一份重排结果。共 180 次捕获、1080 条回放结果。

## 运行命令

```powershell
.\.venv\Scripts\python.exe backend\experiments\run_e1_seat.py `
  --test-dataset docs\experiments\datasets\qa_v2_clean_e1.json `
  --out-dir docs\experiments\e1-seat `
  --pace-seconds 0.6 --max-retries 5
```

## 结果摘要

| 条件 | C4 Gold Chunk Hit@5 | C4 MRR@5 | C3 Gold Chunk Hit@5 | C3 MRR@5 |
| --- | ---: | ---: | ---: | ---: |
| S0 off | 95.56% | 0.7933 | 88.89% | 0.7661 |
| S1 legacy_early | 92.22% | 0.7724 | 86.67% | 0.7526 |
| S2 gated_early | 94.44% | 0.7881 | 88.89% | 0.7631 |
| S3 ungated_last | 94.44% | 0.7911 | 87.78% | 0.7639 |
| S4 gated_last | 95.56% | 0.7933 | 87.78% | 0.7639 |
| S5 extra_context | 95.56% | 0.7933 | 88.89% | 0.7661 |

- C4 的 S4 仅追平 S0，未超过 S0；C3 的 S4 低于 S0。
- C4 的 S5 将 Gold Chunk in Context 从 95.56% 提到 96.67%，但不改变 Hit@5，
  平均多注入约 388 字符。
- 生产默认建议保持 `keyword_seat=False / seat_strategy="off"`。
- S5 的答案级收益仍需 E2 验证。

## 产物

- `results.jsonl`：1080 条 S0–S5 逐题结果及席位审计。
- `metadata.json`：dev 门槛校准、策略、对账与执行环境。
- `report.md`：总体、2×2、配对比较、席位审计与案例。
