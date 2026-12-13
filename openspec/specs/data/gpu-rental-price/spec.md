# data/gpu-rental-price Specification

## Purpose
为"算力投入是前瞻投资还是过剩"提供 GPU 租赁价格的趋势读数；只接免费、可追溯的来源，拿不到时显式报告未覆盖，而不是给出替代数字。

## Requirements

### Requirement: 只接免费且可追溯的来源
GPU 租赁价格 SHALL 只从经用户批准的来源采集；未经批准 SHALL NOT 接入付费来源。每个观测 SHALL 记录来源、GPU 型号、计价单位（美元/GPU 小时）、租赁形态（按需、现货、长约）与采集时间。不同来源或不同租赁形态的价格 SHALL NOT 合并成一条序列。

#### Scenario: 公开按需价格
- **WHEN** 某免费来源公布 H100 按需价格
- **THEN** 系统 SHALL 以来源、型号、按需形态分开保存该价格

### Requirement: 没有合格来源时显式标为未覆盖
可得性检查未找到合格的免费来源时，系统 SHALL 把该指标的状态标为"未覆盖"，并附检查过的来源清单与未采用原因；付费选项 SHALL 列出价格与覆盖范围，供用户决定。下游 SHALL 能读到这一状态，SHALL NOT 把它当作价格持平。

#### Scenario: 免费来源均不合格
- **WHEN** 检查过的免费来源都没有可追溯的历史价格
- **THEN** 指标状态 SHALL 为"未覆盖"，并附检查记录与付费选项清单

### Requirement: 按需价用于判读，现货价与预订价只作旁证
指标的判读序列 SHALL 是按需价，覆盖状态 SHALL 只由按需价决定。现货价与 12 个月预订价 SHALL 作为独立序列提供并标明旁证角色，SHALL NOT 用于触发趋势规则。旁证缺失或旁证行数值异常 SHALL NOT 阻止按需价入库；异常行 SHALL 被隔离并记录原因。

#### Scenario: 旁证行数值异常
- **WHEN** 周度文件里某型号的现货行数值异常，按需行正常
- **THEN** 按需价 SHALL 照常入库，该现货行 SHALL 被隔离并记录原因

#### Scenario: 旁证停更
- **WHEN** 某型号的现货序列过期，按需序列未过期
- **THEN** 指标状态 SHALL 为已覆盖，现货旁证 SHALL 标为数据过期

### Requirement: 价格趋势只用可比序列计算
月度趋势 SHALL 只在同一来源、同一型号、同一租赁形态的序列内计算，SHALL 至少需要三个月的连续观测；不满足时趋势 SHALL 为"历史不足"。

#### Scenario: 刚接入两个月
- **WHEN** 某序列只有两个月观测
- **THEN** 趋势 SHALL 返回"历史不足"，SHALL NOT 返回上涨或下跌
