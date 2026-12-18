# Spec Delta

## ADDED Requirements

### Requirement: 公司披露口径作为独立序列与第一方说话人
商业化观察器 SHALL 把公司在注册文件与定期报告中披露、并经人工确认发布的收入与年化运行率，作为独立于第三方估算和媒体披露的比较单元，说话人为该公司本身（立场 incumbent，观测类型 reported_actual）。公司披露序列 SHALL NOT 与第三方或媒体序列拼接、平均或互相补点。公司披露序列满足趋势最小点数与天数时，SHALL 产出带方向的观测；不满足时 SHALL 不产出观测，并在报告中写明"公司披露：历史不足"。第三方与公司披露的方向不一致时，二者 SHALL 并列呈现，不做归因。

#### Scenario: Anthropic 公司披露成为证人
- **WHEN** Anthropic 的公司披露收入序列有至少 3 个点且跨度不少于 60 天，趋势判定为 expanding
- **THEN** 观察器 SHALL 产出说话人为 ANTHROPIC、立场 incumbent 的观测
- **AND** L1 商业化命题 SHALL NOT 再把 ANTHROPIC 列为未发声的证人

#### Scenario: 公司披露点数不足
- **WHEN** 公司披露序列只有 2 个点
- **THEN** 观察器 SHALL 不为其产出观测，报告 SHALL 写明"公司披露：历史不足"，第三方序列照常判定
