# Spec Delta

## ADDED Requirements

### Requirement: 确定性风险审查必须执行行业总上限硬规则
风险规则配置 SHALL 支持通过 `sector_caps.<sector>.weight_cap` 为指定行业声明全行业净经济敞口总上限，而不强制要求该行业在 `sector_layer_caps` 中切分子层风控上限。凡在 `instruments.<SYM>.sector` 中归属该行业（或在后续行业配置中归属该行业任一层）的经济实体，其正净经济敞口（股票市值敞口与期权 Delta 名义敞口合并后乘以产品内嵌杠杆倍数，除以账户净清算值）之和 SHALL 计入该行业总敞口。

当一条修订执行后的行业总敞口超过 `sector_caps.<sector>.weight_cap` 且较执行前增加时，风险审查 SHALL 将该修订中所有增加该行业敞口的订单判定为硬违规（`rule_id = "sector_total_cap"`），并在结构化 `allowed_boundary` 中返回允许的最大新增名义金额 `max(0, (weight_cap - pre_trade_sector_weight) * net_liquidation)`。仅维持或降低该行业敞口的持有/减仓订单 SHALL NOT 受此规则拦截，系统也 SHALL NOT 因行业总敞口超限而自动生成强制卖单。

#### Scenario: 买入 BUG 超出网络安全行业 20% 总上限
- **WHEN** `sector_caps.cybersecurity.weight_cap` 为 0.20，账户净清算值为 $1,000,000，当前持有 `BUG` $50,000（5%），且修订提案买入 `BUG` $160,000（执行后 21%）
- **THEN** 风险审查 SHALL 驳回该修订并记录 `rule_id = "sector_total_cap"`、限额 0.20、执行后值 0.21
- **AND** `allowed_boundary.max_additional_notional` SHALL 返回 $150,000

#### Scenario: 行业已超限时执行减仓
- **WHEN** 因市值上涨使 `cybersecurity` 行业当前总敞口达到 22%（高于 20% 上限），且修订仅包含卖出 `BUG` 的减仓指令
- **THEN** `sector_total_cap` 规则 SHALL NOT 产生违规，审查 SHALL 放行该减仓修订

### Requirement: 无基本面覆盖的监测型 ETF 必须遵守监测新鲜度禁加仓门禁
对于不在 `config/pead.yaml` `targets` 中（即不适用公司财报 PEAD 基本面覆盖）、但在 `config/thesis/<SYM>.yaml` 中声明了持仓论点监测配置的标的（如主题 ETF `BUG`），风险审查 SHALL 检查本轮决策快照中该标的是否具有有效（已发布且未超出 8 天有效期）的 `thesis_monitor` 投影。

当该标的缺少有效 `thesis_monitor` 投影时，风险审查 SHALL 对任何增加该标的净经济敞口的订单（买入正股、买入看涨期权、卖出看跌期权等）判定为硬违规（`rule_id = "thesis_uncovered_or_stale"`）并驳回；仅维持或降低敞口的订单 SHALL 正常放行。

#### Scenario: BUG 监测投影过期时提案加仓
- **WHEN** `BUG` 不在 `pead.targets` 中但存在 `config/thesis/BUG.yaml`，其最新一份 `thesis_monitor` 投影距今已超过 8 天被快照排除，且 Chief 提案加仓 `BUG`
- **THEN** 风险审查 SHALL 驳回该订单并记录 `rule_id = "thesis_uncovered_or_stale"`

#### Scenario: BUG 监测投影过期时提案减仓或清仓
- **WHEN** `BUG` 的 `thesis_monitor` 投影缺失或过期，且 Chief 因技术面破位或风控降险提案减仓 `BUG`
- **THEN** `thesis_uncovered_or_stale` SHALL NOT 拦截该减仓订单

### Requirement: 监测仓位档位校验兼容行业总上限
加载 `config/thesis/<SYM>.yaml` 时，系统 SHALL 取该标的适用的所有静态风控上限（若声明了 `layer_key` 则含对应层的静态 `weight_cap`；若声明了 `instrument.sector` 则含 `sector_caps.<sector>.weight_cap`）中的最小值校验 `tiers`。最大档位超过该最小值、或标的既无层上限也无行业总上限时，配置加载 SHALL 直接失败。

#### Scenario: 无子层归属但有行业总上限的 ETF 档位校验通过
- **WHEN** `BUG` 未配置 `layer_key`，但配置了 `sector: cybersecurity`（`weight_cap: 0.20`），且 `config/thesis/BUG.yaml` 声明 `tiers: {observe: 0.03, standard: 0.05, target: 0.10}`
- **THEN** 配置加载 SHALL 通过校验（0.10 ≤ 0.20）

#### Scenario: 档位超出行业总上限时拒绝加载
- **WHEN** `BUG` 的行业总上限为 0.20，而 `config/thesis/BUG.yaml` 将 `target` 误设为 0.25
- **THEN** 配置加载 SHALL 抛出校验错误并拒绝启动该监测配置
