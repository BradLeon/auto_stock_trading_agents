# Spec Delta

## ADDED Requirements

### Requirement: ETF 成分与权重快照采用法定 NPORT-P 主源与本地覆盖双轨采集
系统 SHALL 建立受治理数据集 `etf_constituent_holdings`，用于持久化存储主题 ETF（首期覆盖 `BUG`）的成分证券标识、名称、占净值权重（百分比）、报告截止日（`period_end`）与信息公开时点（`known_at`），并支持按 `as_of` 回放。

鉴于发行商官网直连存在反爬限流（实测 HTTP 429），采集适配器 SHALL 以 **SEC EDGAR `NPORT-P` 法定持仓申报 XML**（如 `Global X Funds, CIK 0001432353` 下属对应系列基金）为权威全量主源，同时支持读取本地受控目录 `var/etf_drop/<ETF>/*.csv` 中人工投递的官方持仓 CSV 作为高时效补充 vintage（保留各自来源标识与 `known_at`，不互相覆盖），并可选以公开 Top-10 持仓接口做交叉一致性提示。

每次入库 SHALL 通过以下质量门，任一不通过则整批隔离（quarantine）并保留上一有效版本：
1. 股票与现金等价物成分权重之和位于 `[95%, 105%]`（剔除衍生品名义行后股票持仓权重合计清晰可核）；
2. 成分股数量不少于 15 只，且与上一已接受快照相比单次成分数变动不超过 35%（超出时须经人工确认调仓）；
3. 报告截止日与披露时点（`known_at`）完整且 `known_at >= period_end`（严禁未来数据穿越）。

#### Scenario: 从 SEC NPORT-P 解析并准入 BUG 全量持仓
- **WHEN** 采集器发现 Global X Cybersecurity ETF 发布了新的 `NPORT-P` 申报且权重合计为 99.8%、成分股 34 只
- **THEN** 系统 SHALL 将全部成分股及权重作为新 vintage 写入 `etf_constituent_holdings`，记录 `accession_number`、`period_end` 与 `known_at`

#### Scenario: 权重合计异常进入隔离而不覆盖旧快照
- **WHEN** 一份候选持仓文件解析出的总权重仅为 42%（文件截断或格式漂移）
- **THEN** 质量门 SHALL 拒绝发布并写入 quarantine 及原因码
- **AND** 下游按最新 `as_of` 查询时 SHALL 继续读到上一份已通过准入的持仓快照

#### Scenario: 按历史时点回放不发生未来穿越
- **WHEN** 以 `--as-of 2026-10-01T00:00:00Z` 查询 `BUG` 持仓，而 `period_end = 2026-08-31` 的 `NPORT-P` 实际申报日 `known_at` 为 `2026-10-29`
- **THEN** 查询 SHALL NOT 返回该份尚未公开的 `2026-10-29` 申报数据
