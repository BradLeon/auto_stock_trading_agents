# Spec Delta

## ADDED Requirements

### Requirement: 监测输入层按标的声明分派且保持既有配置哈希兼容
持仓论点监测配置 SHALL 支持通过可选字段 `inputs` 声明受治理输入提供方（默认值为 `ai_lab`，新增 `security_basket`）。每个提供方 SHALL 拥有各自封闭的合法序列名集合；配置若引用不属于其声明提供方的序列名，配置加载 SHALL 直接失败。未显式书写 `inputs` 字段的既有 `ai_lab` 配置（如 `config/thesis/ANT.yaml`）SHALL 保持原有规范化内容哈希不变，不得导致已冻结决策周期在恢复时产生配置漂移。

#### Scenario: 引用跨提供方序列名时加载失败
- **WHEN** `config/thesis/BUG.yaml` 声明 `inputs: security_basket`，却在某指标中引用 `ai_lab` 专属的 `gpu_rental_h100_monthly`
- **THEN** 配置校验 SHALL 在加载阶段拒绝并指明非法序列名

#### Scenario: ANT 既有配置哈希保持不变
- **WHEN** 在不修改 `config/thesis/ANT.yaml` 文件内容的前提下升级监测输入分派器
- **THEN** `ANT.yaml` 计算出的配置版本哈希 SHALL 与升级前完全一致

### Requirement: 篮子多数恶化判定与重大并购非内生隔离
监测引擎 SHALL 支持确定性篮子判定形状 `issuer_majority`，对配置中指定发行人组（`group`）内的每家公司独立运行子形状判定，并遵守重大并购非内生隔离规则（`basket.inorganic`）：

1. 凡在 `basket.inorganic` 中登记了并购生效财季的公司，自该生效财季起连续 `quarters`（默认 4）个财季内，其同比增速与净增量指标 SHALL 自动从 `issuer_majority` 与跨组增速中位数比较的有效样本分母中剔除，并在报告中单独列出读数及并购隔离原因。
2. 剔除并购隔离期、历史不足与未覆盖公司后，若剩余可判定公司数少于 `min_issuers`，该篮子指标 SHALL 判为“未覆盖”。
3. 可判定公司数达到 `min_issuers` 时，当且仅当命中子形状恶化的公司数严格大于可判定公司数的一半（`2 * hit_count > valid_count`）时，该篮子指标 SHALL 判为“恶化”，否则判为“正常”。

#### Scenario: 并购隔离期剔除后严格过半判定
- **WHEN** `platform` 组声明 6 家公司，其中 `PANW` 处于并购 CyberArk 的 4 季隔离期内，`min_issuers` 为 3，其余 5 家均有完整 7 季数据且有 2 家连续两季增速放缓
- **THEN** 有效分母 SHALL 为 5 家（`PANW` 单列并标注并购隔离），`2 * 2 = 4 <= 5`，该指标 SHALL 判为“正常”
- **AND** 当有 3 家命中放缓时（`2 * 3 = 6 > 5`），该指标 SHALL 判为“恶化”

#### Scenario: 有效公司数不足最小门槛
- **WHEN** 因并购隔离与披露缺失导致某组可判定公司仅剩 2 家，而 `min_issuers` 为 3
- **THEN** 该篮子指标 SHALL 判为“未覆盖”，SHALL NOT 判为“正常”或“恶化”

### Requirement: 篮子财报过半入库与跨界安全产品商用满 8 周构成复核点
使用 `security_basket` 的监测配置 SHALL 在以下任一条件成立后的首次运行时标记本期为复核点（`is_review_point = true`）：
1. 当前财报季内，`platform` 组非隔离成员中严格过半（`> 50%`）已完成当季定期报告（或业绩 8-K）及核心财务指标入库；同一财报季该类复核点 SHALL 至多触发一次。
2. 受治理的 `security_product_registry` 中，任一基座模型实验室安全产品进入 `GA`（正式商用）状态满 8 周（56 天）；同一产品 GA 事件 SHALL 至多触发一次 8 周复核点。

非复核点运行时，即使某项指标恶化或满足规则条件，监测结论也 SHALL 标为“观察中”，信号不标为可行动。

#### Scenario: 平台组过半财报入库首次运行触发复核点
- **WHEN** 本财季 `platform` 组 5 家有效成员中已有 3 家完成最新季报入库，且本财季尚未触发过财报复核点
- **THEN** 本次 `thesis-monitor` 运行 SHALL 标记为复核点，成立的 E/R/A 信号 SHALL 标为可行动
- **AND** 下一周六再次运行时（无新跨界 GA 满 8 周事件）SHALL 不再重复标记同一财报复核点
