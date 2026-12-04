# Spec Delta

## ADDED Requirements

### Requirement: 任务内部分来源失败不得显示为正常
一个采集任务包含多个来源时，只要有来源本次给不出数据，即使其他来源成功，运行记录 SHALL 写明失败来源，看板 SHALL 在第一次标黄、连续第二次起标红并列出来源。

#### Scenario: 组内一个来源失败
- **WHEN** 前沿实验室收入任务中 Sacra 成功而 TickerTrends 校验失败
- **THEN** 该任务 SHALL 标黄，原因中列出 TickerTrends 的来源标识

### Requirement: 数据期只反映已发生的期间
来源检查报告的数据期 SHALL 取已发生期间中结束日最新的一个，SHALL NOT 取预测期间或未结束年度的全年实现值。

#### Scenario: 页面含远期预测
- **WHEN** Sacra 页面同时列有 2030 年收入预测和 2026-10 的年化收入运行率
- **THEN** 数据期 SHALL 为 2026-10
