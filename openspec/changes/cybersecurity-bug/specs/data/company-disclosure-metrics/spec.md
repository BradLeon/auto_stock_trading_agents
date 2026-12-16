# Spec Delta

## ADDED Requirements

### Requirement: 网络安全证人前瞻指标采用 XBRL 标准标签优先与披露抽取互补
数据平台为网络安全证人发行人（`NET, PANW, FTNT, ZS, CRWD, S, OKTA, SAIL, TENB, QLYS, RPD`）构建季度前瞻与经营序列时，SHALL 遵循以下分层采集契约：

1. **XBRL 标准标签优先自动入库**：单季 GAAP 营收（同时覆盖 `RevenueFromContractWithCustomerExcludingAssessedTax` 与 `CRWD` 所用的 `RevenueFromContractWithCustomerIncludingAssessedTax`，并在同一发行人同一期间做无重复合并校验）、GAAP 毛利（`GrossProfit`）、流动递延收入（`ContractWithCustomerLiabilityCurrent`）与剩余履约义务 RPO（`RevenueRemainingPerformanceObligation`）SHALL 直接由受治理的 `sec_companyfacts` 管道自动提取，不调用大模型，也不产生人工确认队列。
2. **非 XBRL 专有经营指标走证据型准入**：仅对标准 XBRL 未承载的期末 `ARR`、单季账单额 `Billings` 与净收入留存率 `NRR`，按发行人在 `company_disclosure_metrics` 中显式声明的清单抽取带原文定位的候选，经自动核验与人工确认后发布。只在年报披露某指标（如部分公司仅 10-K 披露 `NRR`）的发行人，在未披露的季报期 SHALL 记录为“未披露”，SHALL NOT 插值或填零。
3. **并购退市主体序列终止不拼接**：被收购并完成交割的主体（如已被 `PANW` 收购退市的 `CYBR`，或未来完成交割的被并购方），其历史序列在交割前最后一期独立财报处终止；系统 SHALL NOT 将被收购方历史数据加总或拼接到收购方的历史序列中。

#### Scenario: CRWD 含税合同收入标签正确映射
- **WHEN** `sec_companyfacts` 采集 `CRWD` 最新 10-Q，其 XBRL 披露 `RevenueFromContractWithCustomerIncludingAssessedTax` 而未披露 `ExcludingAssessedTax`
- **THEN** 系统 SHALL 正确识别并入库 `CRWD` 当季 GAAP 营收，SHALL NOT 因单一标签名不匹配而漏采

#### Scenario: 仅年报披露 NRR 的季报期保持未披露
- **WHEN** `QLYS` 的 10-Q 未披露净收入留存率 `NRR`
- **THEN** 系统 SHALL 将该期记为“未披露”，下游查询返回未覆盖状态，SHALL NOT 沿用上一年报数值冒充当季新观测

#### Scenario: 并购交割后不拼接历史序列
- **WHEN** 查询 `PANW` 在收购 CyberArk 交割前后的营收或 ARR 序列
- **THEN** 交割前各期 SHALL 保持 `PANW` 原始独立披露值，SHALL NOT 事后混入 CyberArk 历史数值
