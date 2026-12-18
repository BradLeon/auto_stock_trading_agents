# Spec Delta

## ADDED Requirements

### Requirement: 非 PEAD 可交易持仓通过声明式配置纳入技术面计划与组合读边界
系统 SHALL 允许在 `config/technical.yaml` 的 `universe.extra_symbols` 中声明不属于 `config/pead.yaml` `targets` 的可交易持仓或 ETF（例如无公司财报的主题 ETF `BUG`）。当 Dispatcher 为 `portfolio` 作用域规划 `technical-review` 任务时，展开的实体集合 SHALL 为 `pead.targets` 与 `technical.universe.extra_symbols` 的去重并集（剔除 `exclude` 与现金等价物）。该声明 SHALL 保持跨进程恢复 `WorkflowPlan` 时的 `plan_hash` 确定性，SHALL NOT 依赖规划时刻的实时券商持仓查询。

`information-brief`、`fundamental-routine`、`fundamental-event` 与 `fundamental-material` 任务 SHALL 继续仅按各自的 PEAD `targets`（或已声明的产业链轻量简报范围）展开，SHALL NOT 因某标的出现在 `technical.universe.extra_symbols` 中而为其创建信息简报或基本面任务。

业务读门禁在 `portfolio` 作用域下为 `technical` 与 `chief` 角色绑定允许读取实体时，SHALL 包含 `technical.universe.extra_symbols` 中的标的，使 `chief` 可合法读取该标的的 `technical_review` 与 `thesis_monitor` 投影并对其生成订单。

#### Scenario: 非 PEAD 的 ETF 纳入每日技术面任务但不触发基本面
- **WHEN** `config/technical.yaml` 声明 `extra_symbols: [BUG]`，且 `BUG` 不在 `config/pead.yaml` 的 `targets` 中
- **THEN** Dispatcher 规划 `portfolio` 范围的 `technical-review` 时 SHALL 生成 `entity:BUG` 的技术面任务实例并产出 `technical_review` 投影
- **AND** Dispatcher 规划 `information-brief` 或 `fundamental-routine` 时 SHALL NOT 生成 `entity:BUG` 的任务实例

#### Scenario: 审批周期跨进程恢复不因实时持仓波动漂移
- **WHEN** 一份包含 `BUG` 技术面任务的决策需求被冻结，随后账户实时持仓数量在审批等待期间发生变动
- **THEN** `decision_requirements.restore` 重建计划时 SHALL 得到完全一致的任务列表与 `plan_hash`
- **AND** SHALL NOT 触发 `configuration drift` 错误

#### Scenario: Chief 在组合作用域下读取 BUG 技术面并拟定订单
- **WHEN** `chief` 在 `portfolio` 作用域下运行且 `BUG` 已声明于 `extra_symbols`
- **THEN** 业务读门禁 SHALL 允许 `chief` 读取 `BUG` 的 `technical_review` 与 `thesis_monitor` 投影及执行参考报价
- **AND** SHALL NOT 抛出 `ReadUnavailable` 越界异常
