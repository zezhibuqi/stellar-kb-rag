# 星辰科技集团技术术语与缩略语手册（V1.2）

> 维护部门：技术管理部  
> 生效日期：2026-01-10  
> 适用范围：储能产品规格书、投标文件、售后手册中的缩略语与术语解释

## 1. 常用缩略语

| 缩略语 | 英文全称 | 中文名称 | 说明 |
|---|---|---|---|
| RTE | Round-Trip Efficiency | 系统往返效率 | 充电与放电全流程的能量效率 |
| SOH | State of Health | 电池健康度 | 当前可用容量与额定容量之比 |
| SOC | State of Charge | 荷电状态 | 当前剩余电量与额定容量之比 |
| BMS | Battery Management System | 电池管理系统 | 负责电压、电流、温度采集与保护 |
| PCS | Power Conversion System | 储能变流器 | 实现直流与交流之间的双向变换 |
| EMS | Energy Management System | 能量管理系统 | 负责策略、监控与调度 |
| VOC | Volatile Organic Compounds | 挥发性有机物 | 消防探测中的特征气体 |
| CCCF | China Certification Center for Fire Products | 消防产品认证 | 消防产品强制性认证 |

## 2. RTE 与 SOH

RTE 是 Round-Trip Efficiency 的缩写，中文为“系统往返效率”，指储能系统从电网充电、再放电到电网的全流程效率。SC-500 系统 RTE 为 ≥90%（AC-AC）；SC-300 电芯的 RTE 为 ≥96.5%（电芯级），两者口径不同，不能直接比较。

SOH 是 State of Health 的缩写，中文为“电池健康度”。星辰储能系统以 SOH 低于 70% 作为寿命终止条件；质保条款中的“10 年或 8000 次循环”与 SOH 70% 门槛同时适用，以先到为准。

## 3. BMS、PCS、EMS 的型号对应

BMS 是 Battery Management System，SC-500 使用 BMS-500，长循环项目使用 BMS-500L。PCS 是 Power Conversion System，SC-500 使用 PCS-100。EMS 是 Energy Management System，SC-500 使用 EMS-PRO-2。

注意：BMS-500 与 BMS-500L 都是 SC-500 可用型号，但标准 BOM 写 BMS-500；BMS-300 只用于 SC-300，不能用于 SC-500。

## 4. SOC 与消防探测

SOC 是 State of Charge，中文为“荷电状态”。星辰 EMS 建议日常运行区间为 10%~90% SOC，避免长期满充或深度放电。

VOC 是 Volatile Organic Compounds，中文为“挥发性有机物”。SC-500 消防系统使用 VOC 气体传感器，备件编码为 SP-SENSOR-VOC，建议每 12 个月校准一次。

## 5. 术语使用规则

1. 首次出现缩略语时，应写“中文名称（英文全称，缩略语）”。
2. 同一文档中缩略语保持一致，不要混用 RTE 与“往返效率”作为两个不同指标。
3. 电芯级 RTE 与系统级 RTE 必须注明口径，不能直接比较数值。
4. 型号类缩略语（BMS-500、PCS-100、EMS-PRO-2）必须逐字匹配，不能用 BMS-500L 代替 BMS-500 写入标准 BOM。
