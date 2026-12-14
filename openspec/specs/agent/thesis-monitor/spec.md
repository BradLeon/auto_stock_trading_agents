# agent/thesis-monitor Specification

## Purpose
持仓论点监测把用户为某只持仓预先登记的观测体系与行动规则，按时、可审计地计算出来：确定性部分由代码算，语义部分由受限的模型判读并留痕，结果作为研究投影交给主理人。

## Requirements

### Requirement: 监测只读受治理数据与日历
监测 SHALL 只读取受治理的数据产品、模型发布登记、事件日历和自身配置。它 SHALL NOT 读取其他分析师的投影观点（信息简报的结论、层次与行业判断、基本面评审、技术面、宏观），SHALL NOT 读取账户持仓、成本、盈亏或订单。

#### Scenario: 组装输入
- **WHEN** 监测为 ANT 组装本期输入
- **THEN** 输入 SHALL 只含受治理数据、发布登记、日历与 `config/thesis/ANT.yaml`
- **AND** SHALL NOT 含任何分析师投影的观点或账户数据

### Requirement: 配置镜像用户的观测体系
监测配置 SHALL 声明问题、指标（数据来源、口径、频率）、每个指标的恶化条件、E/R/A 规则、信号优先级与执行纪律，并 SHALL 与用户的人读文稿一一对应。配置变更 SHALL 只由用户发起；每次运行 SHALL 记录所用配置的版本哈希。模型 SHALL NOT 修改配置。

#### Scenario: 用户调整阈值
- **WHEN** 用户把 E1 的"领先 90 天"改为"领先 60 天"
- **THEN** 下一次运行 SHALL 使用新阈值，投影 SHALL 记录新的配置哈希
- **AND** 历史运行 SHALL 仍可按旧配置重放

### Requirement: 数值恶化条件由代码判定
配置中以数值表达的恶化条件（例如连续两季上升、连续三个月下跌、单季降幅扩大）SHALL 由确定性计算判定，判定结果 SHALL 附带所用读数、期数和数据 vintage。同样的输入与配置 SHALL 产生同样的判定。

#### Scenario: 推理算力占比连续两季上升
- **WHEN** ANT 的推理算力费用占收入比连续两个季度上升
- **THEN** 指标 1a.a SHALL 判定为恶化，并列出两个季度的读数与来源观测标识

### Requirement: 未覆盖的指标不参与判定
数据缺失、历史不足或来源处于未覆盖状态的指标 SHALL 标为"未覆盖"并写明原因。未覆盖的指标 SHALL NOT 被当作持平或正常，SHALL NOT 使依赖它的规则成立；需要"全部满足"的加仓条件中有未覆盖项时，该条件 SHALL 判为不满足。

#### Scenario: GPU 租赁价格未覆盖
- **WHEN** GPU 租赁价格处于未覆盖状态
- **THEN** 指标 1b.a SHALL 显示"未覆盖"及原因
- **AND** 依赖它的减仓信号 R2 SHALL 只按其他输入判定，SHALL NOT 因缺这一项而成立

#### Scenario: 加仓条件含未覆盖项
- **WHEN** A1 所需的领先窗口无法计算
- **THEN** A1 SHALL 判为不满足，原因为未覆盖

### Requirement: E/R/A 规则按配置计算
退出条件任一成立 SHALL 判为退出信号；减仓信号 SHALL 按所属问题归组，两个不同问题同时有信号时 SHALL 判为降档信号，只有一个问题有信号时 SHALL 判为"记录待复核"；加仓条件全部满足 SHALL 判为升档信号。监测 SHALL NOT 计算竞品发布后的份额回撤（原指标 4a，用户 2026-12-03 放弃）；E1、E3、A4 里的份额读数 SHALL 取自 Ramp 企业采用率（月）与 OpenRouter 份额（周）两个指标，问题 4 的减仓信号 R7 SHALL 只看净收入留存。A4 SHALL 在 Ramp 与 OpenRouter 份额都没有持续下降时才满足；OpenRouter 估算花费份额未覆盖时 SHALL 按 token 份额判定。

#### Scenario: 只有一个问题有减仓信号
- **WHEN** 本期只有 R3（问题 2a）成立
- **THEN** 结果 SHALL 为"记录待复核"，SHALL NOT 为降档信号

#### Scenario: 一条份额序列持续下降
- **WHEN** Ramp 份额没有持续下降，而 OpenRouter token 份额持续下降
- **THEN** E1、E3 的份额部分 SHALL 判为成立，A4 SHALL 判为不满足

### Requirement: 只在复核点给出可行动结论
监测 SHALL 判断本期是否为复核点：财报发布并入库后的首次运行，或模型发布登记中某旗舰发布满 8 周后的首次运行。非复核点的运行 SHALL 只记录读数和信号，结论 SHALL 标为"观察中"。退出、降档与升档信号 SHALL 只在复核点标为可行动。

#### Scenario: 周度数据单独变化
- **WHEN** 非复核点的周六运行中，OpenRouter 份额连续下降
- **THEN** 结论 SHALL 为"观察中"，信号 SHALL 记录但不标为可行动

### Requirement: 标注加仓禁止窗口
监测 SHALL 根据执行纪律标注当期是否处于加仓禁止窗口：首份季报入库之前，以及风控配置 `event_windows` 登记的每个解禁窗口（与风控同一来源）。处于窗口内时，升档信号 SHALL 标为"不可执行"并写明窗口原因。

#### Scenario: 解禁窗口内
- **WHEN** 本期运行日落在风控登记的解禁窗口内（例如解禁日 2026-12-15 前 3 天）
- **THEN** 结果 SHALL 标注处于加仓禁止窗口，升档信号即使成立也 SHALL 标为不可执行

### Requirement: 模型判读受限且留痕
模型判读 SHALL 只看到本期读数、判定结果、命中规则，以及定性指标所需的已准入文档片段；SHALL NOT 看到价格、持仓、盈亏或上一次结论。它 SHALL 对每个定性指标给出结论和一句理由，对每个命中写一句解释，并标注口径变化或一次性因素；它 SHALL NOT 改变代码算出的判定或规则结果。

#### Scenario: 模型认为命中是口径变化造成的
- **WHEN** 1a.a 判定为恶化，模型判读发现本季费用拆分口径改变
- **THEN** 报告 SHALL 同时显示代码判定"恶化"和模型的口径提示及原文位置
- **AND** 规则结果 SHALL 保持不变

### Requirement: 产出报告、看板与状态变化推送
每次运行 SHALL 发布监测投影与中文报告「持仓论点监测-ANT-<日期>.md」，报告 SHALL 分开呈现代码算出的结果与模型的解释。看板 SHALL 展示最新一期。只有在任一指标状态、规则结果或复核点标记较上期变化时，SHALL 推送飞书消息。

#### Scenario: 状态没有变化
- **WHEN** 本期所有指标状态与规则结果都与上期相同
- **THEN** 系统 SHALL 发布报告和投影，SHALL NOT 推送飞书
