# Spec Delta

## ADDED Requirements

### Requirement: 任务内部分来源失败不得显示为正常
一个采集任务包含多个来源时，只要有来源本次给不出数据，即使其他来源成功，运行记录 SHALL 写明失败来源，看板 SHALL 在第一次标黄、连续第二次起标红并列出来源。

#### Scenario: 组内一个来源失败
- **WHEN** 前沿实验室收入任务中 Sacra 成功而 TickerTrends 校验失败
- **THEN** 该任务 SHALL 标黄，原因中列出 TickerTrends 的来源标识

### Requirement: 逐标的任务的数据最新时间按标的取
一个任务按标的拆分、且其数据源按标的保存结构化序列时，看板的数据最新时间 SHALL 取该标的自己的最近入库时间；公司财务类数据集同时显示该标的已结束期间中最晚的数据期。该标的没有数据时 SHALL 显示"未登记"，SHALL NOT 借用同一数据源其他标的的时间。

#### Scenario: 新上市公司尚无 SEC 财务数据
- **WHEN** SEC 财务任务对 GOOG 有 10-30 入库、数据期 2026-09-30 的数据，对 ANT 没有任何数据，而 MRVL 在 12-02 有入库
- **THEN** GOOG 行 SHALL 显示"入库 10-30、数据期 2026-09-30"
- **AND** ANT 行 SHALL 显示"未登记"，SHALL NOT 显示 12-02

### Requirement: 数据期只反映已发生的期间
来源检查报告的数据期 SHALL 取已发生期间中结束日最新的一个，SHALL NOT 取预测期间或未结束年度的全年实现值。

#### Scenario: 页面含远期预测
- **WHEN** Sacra 页面同时列有 2030 年收入预测和 2026-10 的年化收入运行率
- **THEN** 数据期 SHALL 为 2026-10
