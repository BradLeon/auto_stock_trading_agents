# Spec Delta

## ADDED Requirements

### Requirement: 标的可按声明比例归入多层
风控配置 SHALL 允许为一个标的声明按比例归层（各层比例为正且合计为 1），与单一层键互斥。声明比例的标的：
- 风控的层暴露 SHALL 按持仓权重乘以各层比例计入各层。
- 订单对各层的增量 SHALL 按同一比例计算，任一层越过其有效上限时按该层的规则处理。
- 单票上限、beta、相关簇与压力情景 SHALL 仍按整只标的计算。

行业配置中该标的 SHALL 在每个所属层分别出现，并注明本层只对应其业务的哪一部分。比例 SHALL 只来自配置，模型 SHALL NOT 修改。

#### Scenario: GOOG 按 30/50/20 归层
- **WHEN** 风控配置声明 GOOG 归层 L1_app 0.3、L2_cloud 0.5、L5_chip_design 0.2，GOOG 持仓占净值 17.48%
- **THEN** 风控日报 SHALL 在 L1 计入 5.24%、L2 计入 8.74%、L5 计入 3.50%
- **AND** GOOG 的单票上限检查 SHALL 仍按 17.48% 计算

#### Scenario: 买入 GOOG 时某一层越限
- **WHEN** 一笔 GOOG 买单使 L5 的暴露超过 L5 的有效上限，而 L1、L2 未越限
- **THEN** 风控 SHALL 按 L5 的层上限规则处理这笔订单，并在原因中写明是 L5 按 20% 比例计入的增量

#### Scenario: 比例配置错误
- **WHEN** 某标的的归层比例合计不为 1，或同时声明了单一层键
- **THEN** 加载 SHALL 报错并指出该标的，不得按任何一方静默处理

### Requirement: 层命题可随能力与叙事演进
层命题清单 SHALL 可以随产业演进而增加、修改或到期，变更 SHALL 由用户批准后写入配置，模型 SHALL NOT 直接修改配置。新命题涉及的领域（例如数学证明、密码学、生物制药中的模型能力）SHALL 先完成数据可得性检查（免费公开出口、历史深度、方法版本、可比组），只有存在可复核读数时才挂命题；没有读数的领域 SHALL 记录为候选，不得以空命题占位。命题提议者的触发池 SHALL 覆盖所有层的未归属观测，包括 L1。

#### Scenario: 新领域没有可复核读数
- **WHEN** 用户希望为"模型在数学证明上的能力"建 L1 命题，但可得性检查没有找到有历史深度的公开评测
- **THEN** 该领域 SHALL 记为候选并写明缺什么，SHALL NOT 写入层命题

#### Scenario: L1 的未归属观测触发提议
- **WHEN** 一批与 L1 模型公司相关、无法归入任何已声明维度的观测达到提议闸门
- **THEN** 命题提议者 SHALL 产出一张供用户审阅的命题卡片
- **AND** 卡片 SHALL NOT 进入主理人上下文或任何定时任务，直到用户批准并写入配置

### Requirement: 文章观测不得把股价变动当作命题证据
由文章抽取的观测，如果证据原文只陈述某标的的股价或市值变动（涨跌幅、创新高、收盘价等），而没有经营、产品、客户、供给或监管事实，SHALL 被排除，不进入任何命题的证据计数。排除 SHALL 由确定性规则在观测写入与读取时执行，被排除的观测 SHALL 留下排除记录。该规则 SHALL NOT 要求重新抽取已抽取过的文章版本。

#### Scenario: 股价句被排除
- **WHEN** 一条观测的证据原文为 "Anthropic soared nearly 16% Monday."
- **THEN** 该观测 SHALL 被排除，不计入 L1 任何命题的证据簇与说话人数，并记录排除原因

#### Scenario: 含经营事实的句子保留
- **WHEN** 证据原文为 "Anthropic shares rose after it disclosed $13.8 billion of remaining performance obligations"
- **THEN** 该观测 SHALL 保留，因为其中含有经营事实
