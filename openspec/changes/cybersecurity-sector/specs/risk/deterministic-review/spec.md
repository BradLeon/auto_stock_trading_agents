# Spec Delta

## ADDED Requirements

### Requirement: 不可交易观察层标的硬性禁止新增风险敞口
对于在任一已加载行业配置中归属于 `tradable: false` 层（如 `C4_vuln_appsec` 金丝雀观察层）的经济实体，确定性风险审查 SHALL 对任何增加该实体净经济敞口的指令（买入正股、买入看涨期权、卖出看跌期权等）直接判定为硬违规（`rule_id = "non_tradable_layer_blocked"`）并驳回。

#### Scenario: 误对金丝雀层标的提交买单被风控硬拦截
- **WHEN** 某条提案包含买入 `TENB`（归属 `C4_vuln_appsec`, `tradable: false`）的指令
- **THEN** 风险审查 SHALL 判定为驳回并记录 `rule_id = "non_tradable_layer_blocked"`

### Requirement: 风险与对账日报披露 ETF 与直持个股的底层合并穿透权重
当账户同时持有主题 ETF（如 `BUG`）以及属于同一行业的直接个股持仓（如 `NET` 或 `CRWD`），且受治理数据集 `etf_constituent_holdings` 中存在该 ETF 的有效成分权重快照时，组合风险画像与日报 SHALL 附加披露底层合并穿透视图（`直持净敞口权重 + ETF 净敞口权重 × 成分占比`）及所用持仓快照的 `period_end` 与来源。该穿透视图用于透明揭示换仓并存期的单一公司真实集中度，当持仓快照缺失时 SHALL 显式标注“穿透快照未覆盖”而非按 0% 计算。

#### Scenario: 换仓并存期正确输出直持加 BUG 穿透占比
- **WHEN** 账户持有 `BUG` 占净值 5.0%、直接持有 `NET` 占净值 6.0%，且最新准入的 `BUG` 持仓快照中 `NET` 权重为 6.9%
- **THEN** 风险日报穿透栏 SHALL 显示 `NET` 合并穿透敞口为 `6.35%`（直持 `6.00%` + `BUG` 穿透 `0.35%`）并注明快照截止日期
