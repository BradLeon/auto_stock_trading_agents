# Proposal

## Why

2026-12 用户新建仓网络安全 ETF `BUG`（约占账户净值 5%），核心逻辑是：AI 在编程、漏洞挖掘与自动化网络攻击上的跃迁，将迫使全球网站与软件基础设施进入一轮安全升级周期。由于尚需数据持续检验两件事——① 基座模型公司（Anthropic、OpenAI）会侵蚀哪些安全子行业、放过哪些控制面；② 网络安全控制面中谁能跑成长期寡头——短期先以 `BUG` 承接行业 Beta，待竞争格局与证据分化明确后再向控制面龙头个股提纯。

现行系统对这笔 `BUG` 持仓存在三处结构性盲区：

1. **技术面与读边界盲区**：新 Dispatcher 调度路径下，`technical-review` 的展开范围（`planning.py`）与 `portfolio` 业务读授权（`runtime_reads.py`）均只读取 `config/pead.yaml` 的 `targets`。`BUG` 是无财报 ETF，不能放入 `targets`（否则会触发信息简报、PEAD 基本面与财务报表完整性质量门失败），导致 `BUG` 每日没有 `technical_review` 投影，且 Chief 一旦对 `BUG` 提案就会触发读越界或 `technical_uncovered` 双向拒单。
2. **行业风控与监测新鲜度盲区**：`BUG` 当前在风控中属于无归属独立实体，缺少网络安全行业总预算上限（用户定为 `20% NAV`，且明确不切分 C1–C4 子层风控上限），也缺少与个股 `fundamental_uncovered` 对称的“ETF 监测过期禁加仓”门禁；同时现有监测档位校验函数要求标的必须绑定 `layer_key`，不支持按行业总上限校验 ETF。
3. **论点证伪与多立场数据底座缺失**：`agents/thesis/` 目前硬编码只服务 `ANT` 单一实验室，缺少对 ETF 代表公司篮子的多数判定与并购期口径隔离，也缺少“客观威胁现实（`regulator`）× 基模安全产品冲击（`competitor`）× 安全厂商前瞻账本（`incumbent`）”的受治理数据底座。

本变更（一阶段 `cybersecurity-bug`）完成 `BUG` 持仓的全套监控、技术面覆盖、20% 行业总顶风控与经实测验证的数据底座；所有新增数据均按二阶段 `cybersecurity-sector`（四层控制面命题与选股）可直接复用的证人口径一步建好，避免二次返工。

## What Changes

- **技术面分析师与组合读授权覆盖非 PEAD 持仓（`BUG`）**：
  - `config/technical.yaml` 的 `universe` 新增声明式列表 `extra_symbols: [BUG]`（实测 `BUG` 2 年日线 500 根 > `min_bars: 200`，1x 现货无杠杆衰减）。
  - Dispatcher 任务规划与 `technical` / `chief` 的 `portfolio` 读边界并入 `extra_symbols`，同时保持 `information-brief` 与 `fundamental-*` 仅面向 `pead.yaml` `targets`，互不污染。
- **网络安全行业总上限与 ETF 监测新鲜度风控（不设子层风控上限）**：
  - `config/risk.yaml` 新增 `sector_caps.cybersecurity: {weight_cap: 0.20}`；`instruments.BUG` 登记为 ETF 并声明 `sector: cybersecurity`（后续入选安全个股共享该 20% 池子，C1–C4 控制面不设子层风控帽）。
  - 确定性风险审查新增 `sector_total_cap` 硬规则（超限时只拦截增仓单，返回精确的 `allowed_boundary.max_additional_notional`）与 `thesis_uncovered_or_stale` 硬规则（对非 PEAD 但配置了 `config/thesis/<SYM>.yaml` 的标的，当有效监测投影缺失或超 8 天过期时，只允许持有或减仓、禁止新开或加仓）。
  - 监测档位上限校验扩展为取标的适用上限（层静态上限、行业总上限）中的最严值。
- **持仓论点监测推广与 `BUG` 观测体系**：
  - `agents/thesis/` 输入层解耦为按 `inputs` 提供方分派（`ai_lab` 默认服务 `ANT` 且保持既有配置哈希零漂移；新增 `security_basket` 服务 `BUG`）。
  - 新增确定性篮子多数恶化形状 `issuer_majority`、连续放缓形状 `growth_slowing_consecutive`、重大并购非内生隔离期 `inorganic`（`PANW` 并购 CyberArk 交割后隔离 4 季；`CRWD–ZS` 待交割后启用）以及篮子财报/基模安全产品商用满 8 周复核点。
  - 新增 `config/thesis/BUG.yaml`（三档仓位 `3% / 5% / 10%`；复用现有可选快照类别与风控前退出信号表态关口）。
- **经 2026-12-16 只读实测校准的数据底座**：
  - **11 家安全证人 XBRL 扩充 + 披露指标**：覆盖平台组（`NET, PANW, FTNT, ZS, CRWD, S`）、身份组（`OKTA, SAIL`）与漏洞发现金丝雀组（`TENB, QLYS, RPD`）。`sec_companyfacts` 补齐 `RevenueFromContractWithCustomerIncludingAssessedTax`（实测修复 `CRWD` 营收映射缺口）、流动递延收入 `ContractWithCustomerLiabilityCurrent`（11/11 覆盖）与剩余履约义务 `RevenueRemainingPerformanceObligation`（实测 10/11 直接覆盖，仅 `RPD` 缺）；`company_disclosure_metrics` 仅抽取 XBRL 之外的 `ARR`、单季账单额 `Billings` 与 `NRR`，大幅压降人工核对负担。同步接入 11 家 SEC 财报文件与日历（一阶段**不进 `pead.yaml` `observe`**，避免误触 AI 硬件命题抽取）。
  - **ETF 成分与权重快照（`etf_constituent_holdings`）**：实测 Global X 官网直连返回 `HTTP 429` 限流；改以 **SEC EDGAR `NPORT-P`（`Global X Funds, CIK 0001432353`，实测 HTTP 200）法定全量持仓为主源**，辅以 `yfinance` `funds_data.top_holdings`（实测免鉴权返回 Top 10，`NET` 占 6.92% 居首）与 `var/etf_drop/BUG/*.csv` 本地手动投递覆盖口。
  - **威胁侧 `regulator` 序列**：接入 `cisa_kev`（CISA 官方 JSON，实测 HTTP 200、1,828 条，按 `dateAdded` 计月新增）与 `sec_cyber_incidents`（EDGAR EFTS 8-K `Item 1.05`，实测须校验结构化 `"1.05" in _source.items` 且排除 `8-K/A` 修订重复计数）。
  - **基座模型安全产品登记**：新增受治理登记表 `config/data/security_product_registry.yaml`（记录 `ANTHROPIC / OPENAI / GOOGLE` 安全产品的预览/GA 日期、对标控制面与官方公告链接）。

## Capabilities

### New Capabilities
- `data/etf-holdings`：基于 SEC `NPORT-P` 法定披露、本地 CSV 覆盖与 Top-10 校验的 ETF 成分权重采集、质量门与按时点回放。
- `data/cyber-threat-and-lab-registry`：CISA KEV 月新增数、SEC 8-K `Item 1.05` 结构化去重申报序列，以及基座模型安全产品发布登记与回放。

### Modified Capabilities
- `workflow/dispatcher-runtime`：支持声明式 `technical.yaml` `extra_symbols` 进入每日 `technical-review` 任务规划与 `technical` / `chief` 组合读范围，且不触发 PEAD 文本/基本面任务。
- `risk/deterministic-review`：新增行业总上限硬规则 `sector_total_cap`、监测型 ETF 新鲜度禁加仓规则 `thesis_uncovered_or_stale`，以及无层归属标的按行业总上限校验监测档位。
- `agent/thesis-monitor`：多标的输入提供方分派（保持 `ANT` 配置哈希兼容）、篮子多数判定 `issuer_majority`、并购期剔除与篮子复核点。
- `data/company-disclosure-metrics`：扩展安全行业发行人前瞻指标清单，确立 XBRL 标准标签（营收、毛利、`RPO`、递延收入）自动优先、非 XBRL 指标走证据核验，以及并购被收购方序列终止不拼接规则。

## Impact

- **配置**：`config/technical.yaml`、`config/risk.yaml`、`config/entities.yaml`（实体与防歧义基础登记）、`config/thesis/BUG.yaml`、`config/data/structured.yaml`、`config/data/schedules.yaml`、`config/data/security_product_registry.yaml`、`config/events.yaml`。
- **代码**：`src/ats/workflow/planning.py`、`src/ats/workflow/runtime_reads.py`、`src/ats/config.py`、`src/ats/risk/assess.py`、`src/ats/risk/checks.py`、`src/ats/risk/marginal.py`、`src/ats/agents/thesis/`（`inputs.py`、`shapes.py`、`engine.py`）、`src/ats/data/sources/`（`etf_holdings.py`、`cisa_kev.py`、`sec_cyber_incidents.py` 及 XBRL 映射扩展）。
- **模型与运维成本**：
  - `technical-review`、CISA KEV、SEC 8-K `Item 1.05`、SEC `NPORT-P` ETF 持仓、SEC XBRL（营收/毛利/递延收入/10 家 `RPO`）均**零模型调用、零人工确认**；
  - `ThesisMonitor (BUG)` 每周 1 次受限解释调用；
  - 人工确认仅限于 XBRL 未覆盖的 `ARR / Billings / NRR` 季报抽取候选（稳态每季约 20–27 条；历史回填最近 4 季约 80–100 条）。
- **本阶段明确不做（留归二阶段分支 `feat/cybersecurity-sector`）**：不建 `config/sectors/cybersecurity.yaml` 四层命题与截面选股，不改造 `layer-review` / `sector-review` / 链证据抽取的多行业路由，也不将 11 家安全公司放入 `pead.yaml` 的 `targets` 或 `observe`。
