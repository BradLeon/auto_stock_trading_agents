# Spec Delta

## ADDED Requirements

### Requirement: 决策档案支持多行业聚合与新行业影子观察模式
`config/workflow/decision_profiles.yaml` SHALL 支持组合级多行业决策：一个决策档案可声明一个或多个必需行业（`sectors: [ai_hardware, ...]`），并可在顶层 `optional_sectors` 中声明处于上线观察期的新行业（如上线初期的 `cybersecurity`）。

1. **影子观察期（`optional_sectors`）**：快照构建时，系统 SHALL 尝试读取该行业最新的 `layer_analysis`（全部非空层）与 `sector_allocation` 投影；齐备且未过期时冻结入 `optional_items` 供 Chief 参考，存在缺失或过期时将原因写入 `optional_excluded`，**SHALL NOT 计入必需缺口、也 SHALL NOT 阻断主仓行业的日常决策周期**。
2. **正式必需期（迁入 `sectors` 后）**：所有声明在 `sectors` 列表中的行业，其全部非空层的 `layer_analysis` 与该行业的 `sector_allocation` 均 SHALL 纳入必需完备性校验；任一必需行业的层或行业配置缺失、过期或配置漂移时，运行状态 SHALL 判为 `incomplete` 并阻断自动交易。

#### Scenario: 影子观察期内新行业缺口不阻断主仓决策
- **WHEN** `cybersecurity` 列于 `optional_sectors`，某周六 `C3_identity_pam` 层评审超时失败，而 `ai_hardware` 六类必需投影全部新鲜有效
- **THEN** `chief-daily` 快照 SHALL 判定为完整并正常开启决策周期，`cybersecurity` 的缺口记录在 `optional_excluded` 中

#### Scenario: 正式并入必需行业后缺口严格阻断
- **WHEN** `cybersecurity` 已从 `optional_sectors` 迁入正式 `sectors`，且 `cybersecurity` 的 `sector_allocation` 已过期
- **THEN** 快照完备性门禁 SHALL 标记为 `incomplete` 并拒绝创建 `decision_cycle`
