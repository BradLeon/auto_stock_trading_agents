# Spec Delta

## MODIFIED Requirements

### Requirement: 层的三重职责
一个产业链层 SHALL 同时充当：① 需求传导或执行控制面上的一个明确位置；② 同商业模式截面排序的 cohort。对于在 `sector_layer_caps` 中声明了逐层风控上限的行业（如主仓行业 `ai_hardware`），层还 SHALL 同时充当 ③ 风险预算与相关簇的独立限额单元；对于仅在 `sector_caps` 中声明全行业合并总上限而未配置 `sector_layer_caps` 的卫星行业（如 `cybersecurity`），各层仅承担 ① 与 ② 的研究与选股比较职责，风险上限统一由行业总上限管控。当某组公司在 ② 上不可比但需在同一层内叙述时，它们 SHALL 以 `subgroup` 或标的 `note` 区分敞口与定价机制。

#### Scenario: 主仓行业按定价机制拆分独立层风控上限
- **WHEN** 在声明了 `sector_layer_caps` 的主仓行业（`ai_hardware`）中，一层内的公司由互不相同的定价机制决定盈利
- **THEN** 系统 SHALL 把它们切分为不同的层，各自拥有独立的 `weight_cap` 与独立的景气结论
- **AND** 每层的截面 z 分 SHALL 只在该层内部计算

#### Scenario: 卫星行业采用研究分层与合并行业风控总顶解耦
- **WHEN** 加载仅声明 `sector_caps.cybersecurity`（0.20）而未声明 `sector_layer_caps.cybersecurity` 的 `cybersecurity` 行业配置
- **THEN** 系统 SHALL 正常为 C1–C4 各层运行命题印证与层内截面 z 分排序，且各层的 `weight_cap` 为 `None`
- **AND** 系统 SHALL NOT 因缺少子层 `weight_cap` 而报错或回退编造任意子层百分比限额

## ADDED Requirements

### Requirement: 网络安全四层控制面与只读金丝雀层结构
`cybersecurity` 行业的层结构 SHALL 按执行控制面与商业模式划分为四层：`C1_edge_net`（公网边缘与企业网闸层）、`C2_runtime_kernel`（操作系统内核与云运行时层）、`C3_identity_pam`（身份目录与特权保险箱层）与 `C4_vuln_appsec`（漏洞发现与代码扫描金丝雀层）。每层 SHALL 声明 `question`、`tickers`、`structure_notes` 与 `claims`。

层配置 SHALL 支持布尔属性 `tradable`（默认为 `true`）。`C4_vuln_appsec` SHALL 显式声明 `tradable: false`，标识其成员仅作为检验基座模型替代冲击的只读观察证人。当任何配置尝试将 `tradable: false` 层的成员同时列入 `config/pead.yaml` 的可交易 `targets` 时，配置校验器 SHALL 直接拒绝加载。

#### Scenario: 金丝雀只读层成员被误加入可交易名单时拒绝加载
- **WHEN** `C4_vuln_appsec` 声明 `tradable: false` 且包含 `TENB`，而有人将 `TENB` 加入 `config/pead.yaml` 的 `targets`
- **THEN** 配置加载器 SHALL 抛出契约冲突错误并指明 `TENB` 属于不可交易观察层

#### Scenario: 跨链竞争证人合法参与安全层风险命题
- **WHEN** `C4_vuln_appsec` 的风险命题声明 `ANTHROPIC`、`OPENAI` 为 `competitor` 证人，或 `C1–C3` 声明 `MSFT`、`GOOG` 为 `competitor` 证人
- **THEN** 命题印证引擎 SHALL 正常读取这些跨链实体在安全维度下的已归属证据簇，且不改变它们在 `ai_hardware` 中的原有层归属
