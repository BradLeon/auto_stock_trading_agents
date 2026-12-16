# Spec Delta

## MODIFIED Requirements

### Requirement: 配置结论绑定预算且护栏只降不升
对于配置了逐层 `weight_cap` 的行业，行业分析师的层配置结论（`超配 | 标配 | 低配 | 清仓`）SHALL 映射为该层的预算使用率，该层截面 basket 的权重之和 SHALL 等于 `weight_cap × 预算使用率`，且使用率只能下调、不得突破 `weight_cap`。

对于采用合并行业总上限、未配置逐层 `weight_cap`（即层 `weight_cap` 为 `None`）的行业（如 `cybersecurity`），行业分析师 SHALL 照常为行业与每一层产出 `超配 | 标配 | 低配 | 清仓` 配置档位、风险下调记录（`downgrade_reasons`）、跨层轮动方向以及可交易层的层内截面复合排名，并将每层的 `budget` 与逐票机械分配权重置为 `None`；对标记为 `tradable: false` 的只读观察层（如 `C4_vuln_appsec`），其标的结论 SHALL 统一固定标注为只读观察且不产出买入倾向。

#### Scenario: 有逐层上限时低配收缩子层预算
- **WHEN** `ai_hardware` 某层 `weight_cap` 为 20% 且配置结论为“低配”（使用率 30%）
- **THEN** 该层 basket 的权重之和 SHALL 为约 6% NAV，且层内相对排序保持不变

#### Scenario: 无逐层上限时产出定性配置档位与截面排序而不伪造子层预算
- **WHEN** `cybersecurity` 各层 `weight_cap` 为 `None`，行业评审完成 C1–C4 分析
- **THEN** `SectorAllocation` 投影 SHALL 包含 C1–C4 各层的配置档位、`confidence`、`downgrade_reasons` 与 C1–C3 截面排序，且各层 `budget` 为 `None`
- **AND** `C4_vuln_appsec`（`tradable: false`）下所有成员 SHALL 标记为只读观察，不输出增持建议
