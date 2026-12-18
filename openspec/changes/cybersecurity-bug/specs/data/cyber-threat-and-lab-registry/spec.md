# Spec Delta

## ADDED Requirements

### Requirement: 权威威胁侧序列采集与去重质量门
系统 SHALL 建立受治理的威胁侧结构化数据集 `cyber_threat_indicators`（零模型调用），包含两条独立 `regulator` 立场时间序列：

1. **CISA KEV 月度在野被利用漏洞新增序列**：每日检查 CISA 官方 JSON 目录，按 `cveID` 全局去重、按 `dateAdded` 汇总各自然月新增条目数。若上游返回的总目录条目数较上一已接受快照出现净减少超过 5 条（异常截断），该次采集 SHALL 进入隔离并告警。当月尚未结束的自然月读数 SHALL 标记为未完结期间，趋势计算只使用已完结自然月。
2. **SEC EDGAR 8-K `Item 1.05` 上市公司重大网络安全事故季度序列**：通过官方 EDGAR 接口检索 Form 8-K，质量门 SHALL 严格验证申报元数据中的结构化条目数组包含 `"1.05"`（拒绝仅在正文文本中提及 `"Item 1.05"` 的无关申报），并 SHALL 只将首次 `8-K` 计入新增事故数（`8-K/A` 补充修订记录关联但不重复累加事故计数），按 `accession_number` 幂等去重后汇总各自然季度申报份数。

#### Scenario: 过滤仅正文提及 Item 1.05 的非事故 8-K 与 8-K/A 修订
- **WHEN** EDGAR 检索返回 3 份文件：① `form="8-K", items=["1.05", "7.01"]`；② `form="8-K/A", items=["1.05"]`；③ `form="8-K", items=["2.02"]`（正文提及 Item 1.05）
- **THEN** 只有文件 ① SHALL 计入当季重大网络安全事故新增份数（计 1 份），文件 ② 记录为修订不累加，文件 ③ 被过滤排除

#### Scenario: CISA KEV 目录异常缩水时触发隔离
- **WHEN** 上一已接受快照含 1,828 条漏洞，而本次响应仅含 200 条
- **THEN** 采集器 SHALL 拒绝覆盖默认序列并将本次原始响应隔离留痕

### Requirement: 基座模型安全产品商用登记与时点回放
系统 SHALL 维护受治理登记表 `config/data/security_product_registry.yaml`，登记前沿模型实验室（`ANTHROPIC, OPENAI, GOOGLE`）面向网络安全领域发布的产品或功能。每条记录 SHALL 包含唯一标识、实验室实体、产品名称、阶段（`preview | ga`）、状态生效日期、对标控制面（`C1_edge_net | C2_runtime_kernel | C3_identity_pam | C4_vuln_appsec`）、收费形态说明以及可核验的官方一手公告 URL。缺少官方公告 URL 或生效日期晚于登记时点的条目 SHALL 在校验时拒绝加载；按 `as_of` 查询时 SHALL 只返回 `announced_at <= as_of` 的记录。

#### Scenario: 缺少官方一手链接的登记条目拒绝加载
- **WHEN** 登记表中新增一条 OpenAI 安全产品记录但 `source_url` 为空或为二手社交媒体转述
- **THEN** 登记表校验器 SHALL 拒绝通过并指明缺失官方来源链接

#### Scenario: GA 满 8 周时点可精确重放
- **WHEN** 某产品登记 `stage: ga`、`effective_date: 2027-01-14`，监测引擎在 `as_of = 2027-03-13`（满 58 天）运行
- **THEN** 查询 SHALL 返回该 GA 记录并使引擎识别已跨越 56 天复核窗口；而在 `as_of = 2027-02-15` 回放时 SHALL 判定未满 8 周
