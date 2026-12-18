# Spec Delta

## ADDED Requirements

### Requirement: 指数纳入事件以人工登记进入日历且只作展示
日历 SHALL 支持 `index_inclusion` 事件类型，记录指数名称、标的、宣布日、调仓日（指数基金按收盘价调仓的交易日）与生效日（开盘前生效的交易日），时间按交易所时区保存。该类事件 SHALL 由人工登记，登记 SHALL 附来源链接与登记人，并沿用人工覆盖的留痕与撤回规则。调仓日与生效日在未来 14 个自然日内的事件 SHALL 出现在主理人上下文的“日历事件（只显示）”块和风控日报结论段的“日历事件”行中。该类事件 SHALL NOT 触发任何工作流，SHALL NOT 产生交易规则或驳回。

#### Scenario: 登记 ANT 纳入 Nasdaq-100
- **WHEN** 操作人登记 ANT 纳入 Nasdaq-100，宣布日 2026-12-03、调仓日 2026-12-18、生效日 2026-12-21，并附 Nasdaq 公告链接
- **THEN** 日历 SHALL 发布一条 `index_inclusion` 事件，带三个日期、来源与登记人
- **AND** 2026-12-07 起的主理人上下文 SHALL 显示该事件，风控日报 SHALL 列出调仓日与生效日

#### Scenario: 事件不触发工作流
- **WHEN** 调仓日到达
- **THEN** Dispatcher SHALL NOT 因该事件启动任何工作流
- **AND** 风控 SHALL NOT 因该事件驳回任何订单

#### Scenario: 撤回登记
- **WHEN** 指数方取消纳入，操作人撤回该事件并写明理由
- **THEN** 日历 SHALL 保留原登记与撤回记录，主理人上下文与风控日报 SHALL 不再显示该事件
