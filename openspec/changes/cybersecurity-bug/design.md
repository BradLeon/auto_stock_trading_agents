# Design

## 1. 设计目标与架构定位

本变更是网络安全叙事三态演进中的**第一阶段（管住 `BUG` ETF 现仓 + 夯实多立场长期数据底座）**。核心设计遵循已对齐的四条架构原则：

1. **全角色正交分工**：
   - **账户配置层**（在途 `account-allocation-layer`）管全账户股票与卫星池总预算；
   - **技术面分析师**（日频、纯确定性）管 `BUG` 当前价格路径与恐慌度下“适不适合拿满”（七点三均线评分 + `15/VIX` 缩放 + `VIX/VIX3M ≥ 1.15` 清零 + `< SMA200` 半仓上限）；
   - **持仓论点监测**（季频复核点、确定性篮子规则 + 受限模型附注）管买入 `BUG` 的三大基本面前提（需求兑现、模型未恶化侵蚀平台、定价权留存稳定）是否仍然成立；
   - **确定性风控**在独立快照上执行单一行业总顶（`网络安全 ≤ 20% NAV`）、跨行业实测相关性聚簇（`≤ 75%`）、泡沫压测（`-35%`）与覆盖新鲜度门禁；
   - **Chief** 唯一汇总上述投影提案，经**表态关口**、**风控审查**与 **Boss 人工审批**后执行。
2. **研究分层与风控上限解耦**：风控在网络安全行业层**只设一条 `20% NAV` 行业总上限**（`BUG` 与未来切入的安全个股共享），**不设 C1–C4 子层预算上限**；漏洞发现金丝雀组（`TENB / QLYS / RPD`）仅作为只读证人，绝不进入可交易范围。
3. **数据按二阶段证人口径一步到位**：11 家代表公司横跨 C1 边缘网闸（`NET, PANW, FTNT, ZS`）、C2 内核运行时（`CRWD, S`）、C3 身份特权（`OKTA, SAIL`）与 C4 漏洞发现金丝雀（`TENB, QLYS, RPD`），二阶段 `cybersecurity-sector` 直接复用同一批序列与文档。
4. **实测先行、优雅退化**：所有外部数据源均经过 2026-12-16 真实网络只读探针验证，按实测可达性与披露口径划定硬规则与背景读数边界。

---

## 2. 2026-12-16 数据源只读实测结论（设计输入基线）

| 数据源 | 实测状态与真实表现 | 发现的工程陷阱 | 本设计采用的定稿方案 |
|---|---|---|---|
| **11 家发行人 SEC XBRL (`companyfacts`)** | **11/11 HTTP 200**，全部已披露至 2026-09-30 或 2026-10-31 最新 10-Q；`GrossProfit` 11/11、`ContractWithCustomerLiabilityCurrent`（流动递延收入）11/11、**`RevenueRemainingPerformanceObligation`（RPO）高达 10/11 直接有标准 XBRL 序列**（仅 `RPD` 无） | **`CRWD` 不用 `RevenueFromContractWithCustomerExcludingAssessedTax`**，而用 `RevenueFromContractWithCustomerIncludingAssessedTax`（$1,583.4M）；若沿用单一标签会导致 `CRWD` 营收静默为空 | 扩展 `sec_companyfacts` 标准映射：纳入含税合同收入候选标签（带无重复期间校验），并将 `RPO` 与流动递延收入直接纳入 XBRL 自动采集；人工确认的 `company_disclosure_metrics` 收缩至 XBRL 不含的 `ARR / Billings / NRR` |
| **Global X `BUG` 持仓** | 官网 `www.globalxetfs.com/funds/bug/` 对无头请求直接返回 **`HTTP 429 Too Many Requests`**；而 **SEC EDGAR `NPORT-P`（`Global X Funds, CIK 0001432353`）返回 `HTTP 200`**（最新申报 `0002048251-26-009621`），`yfinance` `funds_data.top_holdings` 免鉴权返回最新 Top 10（`NET 6.92%` 第 1、`PANW 6.54%` 第 2、`ZS 6.51%` 第 3、`OKTA 6.44%` 第 4、`FTNT 6.01%` 第 5、`CRWD 5.52%` 第 6、`SAIL 4.97%` 第 7、`S 4.62%` 第 10） | 直接爬官网 CSV 会在定时任务中高频 429 失败 | `etf_constituent_holdings` 主源采用 **SEC EDGAR `NPORT-P` 官方全量持仓 XML** + **`var/etf_drop/BUG/*.csv` 本地覆盖口**（半年调仓时可手动放入最新全表），辅以 `yfinance` Top 10 周度交叉核验；4a 权重指标作为背景读数，不阻塞规则判定 |
| **CISA KEV 在野利用漏洞** | **HTTP 200**（`catalogVersion: 2026.12.15`，共 1,828 条）；2026-05 至 11 月新增依次为 `21, 23, 26, 31, 43, 36, 44` | 目录偶有上游勘误；须防总数异常回退 | 每日拉取官方 JSON，按 `cveID` 去重、按 `dateAdded` 聚合月度新增；目录总条目数较上一已接受快照下降时进入隔离（quarantine） |
| **SEC 8-K `Item 1.05` 安全事故** | EDGAR EFTS `search-index` **HTTP 200**；2024-01 至今全文命中 `"Item 1.05"` 共 98 条，其中结构化 `_source.items` 真正含 `"1.05"` 的为 **84 条**，且混有 `8-K` 与 `8-K/A` | 全文关键词检索会把正文中顺带提及 `Item 1.05` 的无关 8-K 算进去（误报率 ~14%），且同一事故的 `8-K/A` 补充申报会重复计数 | 适配器严格过滤 **`"1.05" in _source.items` 且 `form == "8-K"`**（`8-K/A` 仅作既有事故更新、不新增事故计数），按 `accession_number` 幂等落库 |
| **Cloudflare Radar API** | 返回 `HTTP 400 code 9106: Missing Authorization headers`，当前 `.env` 未配 Token | 无鉴权无法直调 API | 一阶段不接入结构化 Radar API（一阶段威胁侧由免鉴权的 CISA KEV + SEC Item 1.05 承担）；二阶段提供可选 Token 接入与 Cloudflare Security RSS（实测 `HTTP 200`） |
| **行情与日线历史 (`yfinance`)** | `BUG` 及 11 家代表股全部 **HTTP 200**：11 只满 500 根 2 年日线，重上市的 `SAIL` 亦有 **461 根**日线 | 无（全部远超 SMA200 所需的 `min_bars: 200`） | `BUG` 直接启用现行 `strategy: jia` |

---

## 3. 核心设计决策与计算定义

### D1 技术面分析师与组合读授权接入（`extra_symbols`）

**问题根因**：Dispatcher 的 ` WorkflowPlan` 必须在审批挂起与跨进程恢复（`decision_requirements.restore`）时保持确定性 `plan_hash`，因此 `planning.py` 不能在规划期动态读取 IBKR 实时持仓（否则一旦成交一笔新票，恢复旧审批周期就会报 `configuration drift`）。

**设计**：
1. 在 `config/technical.yaml` 的 `universe` 下新增声明式字段 `extra_symbols: [BUG]`（默认空列表 `[]`）。
2. **计划展开（`planning.py`）**：
   - `technical-review` 在 `portfolio` 作用域下的实体列表定义为：
     $$\mathcal{U}_{\text{tech}} = \text{dedup}\big(\text{pead.targets} \cup \text{technical.universe.extra\_symbols}\big) \setminus \big(\text{technical.universe.exclude} \cup \mathcal{C}_{\text{cash}}\big)$$
   - `information-brief`、`fundamental-routine`、`fundamental-event`、`fundamental-material` 保持仅展开 `pead.targets`（及事件成分开启时的链成员轻量简报），**绝不对 `extra_symbols` 创建信息或基本面任务**。
   - `technical.yaml` 本来就在 `_config_paths({"technical-review"})` 中，哈希血缘天然闭环。
3. **业务读门禁（`runtime_reads.py`）**：
   - `configured_entities(kind="portfolio", ...)` 对 `consumer in {"technical", "chief"}` 返回 $\mathcal{U}_{\text{tech}}$（即 `pead.targets ∪ extra_symbols`），使 `technical-review` 能合法拉取 `BUG` 日线、`chief` 能合法读取 `BUG` 的 `technical_review` 与 `thesis_monitor` 投影并拟定 `BUG` 订单。

### D2 确定性风控：单一行业总上限 `sector_total_cap` 与监测新鲜度门禁 `thesis_uncovered_or_stale`

#### 2.1 网络安全行业总上限（20% NAV，无子层上限）
`config/risk.yaml` 新增顶层 `sector_caps` 与标的 `sector` 属性：

```yaml
sector_caps:
  cybersecurity:
    weight_cap: 0.20

instruments:
  BUG:
    economic_entity: BUG_ETF
    label: Global X Cybersecurity ETF
    risk_symbol: BUG
    product_type: etf
    sector: cybersecurity
```

**确定性计算公式**：
对任一在 `sector_caps` 中声明了 `weight_cap` 的行业 $S$，定义其成员实体集 $\mathcal{E}_S$ 为所有满足 `instrument.sector == S`（或二阶段归属于 `config/sectors/<S>.yaml` 任一层）的经济实体：

$$W_S = \sum_{e \in \mathcal{E}_S} \max(0,\ w^{\text{net\_delta}}_e)$$

其中 $w^{\text{net\_delta}}_e = \text{equity\_delta\_weight}_e + \text{option\_delta\_weight}_e$（同实体内的多空对冲先净额化；不同实体的多头敞口相加，空头不抵消另一实体的多头集中度）。

- **组合画像（`risk/assess.py`）**：新增 `sector_exposures` 列表记录 `(sector, weight, cap, breached)`；当 $W_S > \text{cap}_S$ 时记入 `breaches`（动作：禁止增加该行业敞口的新买单，从不强制卖出）。
- **边际利用率（`risk/marginal.py`）**：`risk_utilizations` 新增键 `f"sector:{S}": W_S / cap_S`，使 `REPAIR_ONLY / EMERGENCY` 状态下的“不得恶化任一风险指标”自动覆盖行业总顶。
- **修订审查（`risk/checks.py`）**：当整条修订合并执行后 $W^{\text{post}}_S > \text{cap}_S$ 且 $W^{\text{post}}_S > W^{\text{pre}}_S + 10^{-6}$ 时，整条修订中所有使 $W_S$ 增加的订单判为硬违规 `rule_id = "sector_total_cap"`，并返回结构化允许边界：
  $$\text{max\_additional\_notional}_S = \max\big(0,\ (\text{cap}_S - W^{\text{pre}}_S) \times \text{NLV}\big)$$

#### 2.2 监测型 ETF 新鲜度门禁（`thesis_uncovered_or_stale`）
- **对称性原则**：PEAD 个股缺失新近基本面时命中 `fundamental_uncovered`（只许持有或减仓，禁止新开或加仓）。`BUG` 不在 `pead.targets` 中，其基本面契约由 `config/thesis/BUG.yaml` 承担。
- **规则定义**：对任何满足 `symbol not in pead.targets` 且存在 `config/thesis/<SYM>.yaml` 的标的，Chief 快照构建时将未进入有效 `optional_items[thesis_monitor]`（即缺失、未发布、晚于截止时间或距今超过 8 天被列入 `optional_excluded`）的标的集合作为 `uncovered_thesis` 传入 `review_revision()`。
- 若 `sym in uncovered_thesis` 且 `is_increasing_action(decision.action)`，判为硬违规 `rule_id = "thesis_uncovered_or_stale"`，驳回一切新开或加仓动作；持有与减仓完全放行。

#### 2.3 监测仓位档位上限校验扩展
`config._check_tiers_within_layer_cap` 扩展为 `_check_tiers_within_cap`：对 `config/thesis/<SYM>.yaml` 的最大档位 $\max(\text{tiers})$，收集该标的适用的所有静态上限——① 若有 `layer_key` 则取对应层的静态 `weight_cap`；② 若有 `instrument.sector` 且在 `sector_caps` 中有定义则取行业 `weight_cap`。至少须命中一项且 $\max(\text{tiers}) \le \min(\text{适用上限})$，否则配置加载直接失败。对 `BUG`：$\max(0.03, 0.05, 0.10) = 0.10 \le 0.20$，校验通过。

---

### D3 持仓论点监测解耦与篮子判定引擎

#### 3.1 多提供方分派且保持 `ANT` 配置哈希不变
- `ThesisConfig` 新增可选字段 `inputs: Literal["ai_lab", "security_basket"] = "ai_lab"`。
- `agents/thesis/inputs.py` 拆分为 `AiLabInputs`（原 `ANT` 逻辑一字不改）与 `SecurityBasketInputs`（读取安全证人篮子的 XBRL 营收/毛利/RPO/递延收入、披露指标 `ARR/Billings/NRR`、`BUG` 持仓权重、CISA KEV、SEC 8-K `Item 1.05` 及实验室安全产品登记）。
- **哈希零漂移保护**：当 `inputs == "ai_lab"` 且 YAML 原文未显式写出 `inputs` 键时，配置序列化与哈希与现有 `ANT.yaml` 完全一致，任何已冻结周期不会发生哈希漂移。

#### 3.2 篮子多数判定（`issuer_majority`）与并购隔离（`inorganic`）
新增封闭数值判定形状 `issuer_majority` 与单公司连续放缓形状 `growth_slowing_consecutive`：

1. **并购非内生隔离（`basket.inorganic`）**：
   - 配置声明 `{issuer: PANW, effective_quarter: "2026Q3_FY26", quarters: 4, reason: "收购 CyberArk 并表"}`（交割生效季起连续 4 个财季）。
   - 处于隔离窗口内的发行人，其同比增速（YoY）与环比净增量（Net New ARR）受并表扭曲，**自动从当期 `issuer_majority` 分母中剔除**，并在监测报告明细中单列数值与 `"并购隔离期（不计入多数表决）"` 标注。
   - 被收购退市主体（如 `CYBR`，以及未来若完成交割后的 `ZS`）在交割日后序列终止，绝不与收购方序列前后拼接。
2. **严格过半判定公式**：
   对组 $G$ 内的每个成员 $i$，独立评估子形状 `shape`：
   - 令 $N_{\text{valid}}$ 为本期不在并购隔离期内、且历史期数满足子形状要求的成员数；
   - 若 $N_{\text{valid}} < \text{min\_issuers}$，该篮子指标整体返回 **`未覆盖`（`uncovered`）**（按既有规格：未覆盖不当作正常，不能触发恶化，也会使含该项的 `all_of` 加仓条件判不满足）；
   - 若 $N_{\text{valid}} \ge \text{min\_issuers}$，令命中恶化的成员数为 $N_{\text{hit}}$：当且仅当 **$2 \times N_{\text{hit}} > N_{\text{valid}}$（严格过半）** 时判为 `恶化`（`deteriorated`），否则判为 `正常`（`normal`）。

#### 3.3 篮子复核点（Review Points）
`BUG` 的监测每周六随 `thesis-monitor` 运行，但仅在以下两类**复核点**上将退出/加减仓信号标为“可行动”（非复核点结论恒为“观察中”）：
1. **财报季篮子复核点**：当最新一个日历财报季内，`平台组` 可判定成员中**严格过半（$> 50\%$）**已完成本季财报（10-Q/10-K 或 8-K 业绩稿 + XBRL 核心指标）入库后的**首次运行**（每季至多触发一次，按 `(quarter_anchor, "basket_earnings")` 记录已复核台账防重）。
2. **跨界产品冲击复核点**：`config/data/security_product_registry.yaml` 中任一基座模型实验室（`ANTHROPIC / OPENAI / GOOGLE`）状态为 `GA`（正式商用）的安全产品，距其 `ga_date` **满 8 周（56 天）后的首次运行**。

---

### D4 `BUG` 观测体系设计（写入 `config/thesis/BUG.yaml` 前须用户签字）

#### 证人分组（共 11 家，对齐二阶段四层控制面）
- **平台与控制面组（`platform`，6 家）**：`NET, PANW, FTNT, ZS, CRWD, S`（涵盖 C1 边缘网闸 + C2 内核运行时；其中 `PANW` 当前处于 CyberArk 并购隔离期，实效表决基数为其余 5 家）。
- **身份控制面组（`identity`，2 家）**：`OKTA, SAIL`（一阶段作辅助观察与二阶段数据预热；因满 7 季可比披露后再入表决，一阶段先作背景读数）。
- **漏洞发现金丝雀组（`discovery`，3 家）**：`TENB, QLYS, RPD`（对应 C4，检验基座模型代码推理是否侵蚀传统漏扫）。

#### 问题、指标与 E/R/A 规则

| 问题 | 指标键 | 口径与恶化判据（确定性代码计算，除非注明 `judged`） | 最低历史 / 覆盖要求 |
|---|---|---|---|
| **1. 需求兑现**<br/>（AI 攻击升级是否转化为控制面订单与收入？） | `1a_平台组营收或RPO增速` | 对 `platform` 组每家取 SEC XBRL 单季 GAAP 营收同比增速 $g_{i,t}$；单家连续两季放缓（$g_{i,t} < g_{i,t-1} < g_{i,t-2}$）计命中；`issuer_majority(group=platform, min_issuers=3)` | 7 季 XBRL 单季营收（上线即满足） |
| | `1b_平台组前瞻订单动能` | 优先取 XBRL `RPO` 同比增速（`NET, FTNT, ZS, CRWD, S` 实测均有 XBRL RPO）或已发布披露 `ARR` 净增同比；单家连续两季同比放缓且最新一季低于自身营收增速（订单蓄水池枯竭）计命中；`issuer_majority(group=platform, min_issuers=3)` | 7 季同口径 RPO 或 ARR |
| | `1c_客观威胁烈度`（背景） | CISA KEV 月新增数、SEC 8-K `Item 1.05` 季度首次申报数（仅作背景对照，不直接触发规则） | 实时累计 |
| **2. 价值归属**<br/>（安全预算是否在向基座模型外流？） | `2a_发现组与平台组增速剪刀差` | $\text{gap}_t = \text{median}_{j \in \text{discovery}}(g^{\text{rev}}_{j,t}) - \text{median}_{i \in \text{platform}}(g^{\text{rev}}_{i,t})$（全用 XBRL 单季 GAAP 营收同比，并购隔离期成员同样剔除）；$\text{gap}_t < \text{gap}_{t-1} < \text{gap}_{t-2}$（负剪刀差连续两季扩大）判恶化 | 7 季 XBRL 单季营收（上线即满足） |
| | `2b_发现组净留存率` | `discovery` 组有季报披露公司的 `NRR` 中位数连续两季下降（仅年报披露公司标未覆盖，`min_issuers=2`） | 3 季同口径 NRR |
| | `2c_基模原生安全产品冲击` | `judged: true`（受限模型仅根据 `security_product_registry` 新增 GA 条目与已准入季报原文片段，标注基模产品是否已进入与篮子成员同类的按席位/资产收费生产替代，不改数值规则结论） | 事件驱动 |
| **3. 定价权与留存**<br/>（控制面寡头护城河是否稳固？） | `3a_平台组净留存率` | `platform` 组有季报披露公司的 `NRR` 中位数连续两季下降（`min_issuers=2`），或单季中位数跌破 `105%` | 3 季同口径 NRR |
| | `3b_平台组GAAP毛利率`（背景） | `platform` 组 XBRL 单季 GAAP 毛利率中位数（背景读数） | 7 季 XBRL |
| **4. ETF 持仓结构**（背景） | `4a_BUG成分层分布` | 基于 `etf_constituent_holdings` 最新快照，输出 `BUG` 中 `platform / identity / discovery / 未分组` 四块权重合计（背景读数） | 最新一期 `NPORT-P` 或 CSV |

- **退出规则（任一在复核点成立 → 触发清仓表态关口）**：
  - `E1`（升级需求证伪）：`1a_平台组营收或RPO增速` 恶化 **且** `1b_平台组前瞻订单动能` 恶化；
  - `E2`（模型侵蚀扩散至平台层）：`2a_发现组与平台组增速剪刀差` 恶化 **且** `3a_平台组净留存率` 恶化。
- **减仓规则（两个不同问题同时命中 → 降一档；仅一个问题命中 → 记录待复核）**：
  - `R1`（问题 1）：`1a` 或 `1b` 恶化；
  - `R2`（问题 2）：`2a` 或 `2b` 恶化；
  - `R3`（问题 3）：`3a` 恶化。
- **加仓规则（全部正常且无未覆盖、当期无任何 R 信号 → 升一档）**：
  - `A1`：`1a` 正常 且 `1b` 正常；
  - `A2`：`2a` 正常 且 `3a` 正常；
  - `A3`：当期 `R1, R2, R3` 均未命中。
- **仓位档位**：`tiers: {observe: 0.03, standard: 0.05, target: 0.10}`（当前约 5% 对应 `standard`，上方留 10% 目标档，并在 20% 行业总顶内为二阶段个股预留充足空间）。

---

## 4. 风险、权衡与回滚设计

1. **避免污染现有 AI 硬件链**：11 家安全公司在一阶段**绝不加入 `config/pead.yaml` 的 `targets` 或 `observe`**。财报文件与日历通过数据刷新任务按安全证人独立名单拉取，不会触发 `chain_evidence_daily` 去按半导体命题浪费模型调用，也不会增加 `chief-daily` 必需的 `pead_target_entities` 阻塞点。
2. **回滚机制**：
   - `technical.yaml` 的 `extra_symbols` 清空即退回原有 `targets`-only 范围；
   - 删除或移走 `config/thesis/BUG.yaml` 即停用 `BUG` 论点监测与 `thesis_uncovered_or_stale` 门禁，不影响 `ANT`；
   - `sector_caps` 为纯增量配置，不改变 `ai_hardware` 八层任何静态或动态上限。
