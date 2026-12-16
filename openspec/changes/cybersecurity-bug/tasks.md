# Tasks — 一阶段 `cybersecurity-bug`（分支 `feat/cybersecurity-bug`）

> **目标边界**：在不改动任何现有 AI 硬件分析结论的前提下，让系统完整接管 `BUG` ETF 持仓（每日技术面保护 + 20% 网络安全行业总顶风控 + 监测过期禁加仓 + 篮子论点监测），并按二阶段可直接复用的证人口径建好 11 家安全代表公司与客观威胁数据底座。
>
> **常驻服务安全红线（`docs/DEVELOPMENT.md` §9）**：在 **第 6 组集成回归全绿并经用户确认** 之前，新采集任务与 `BUG.yaml` 一律不挂入 `com.ats.data-refresh` / `com.ats.dispatcher` 生产定时开关；落盘 `src/ats/` 后须在调度间隙显式 `kickstart -k` 重启常驻进程。
>
> **统一证据归档**：每组验收输出均写入 `openspec/changes/cybersecurity-bug/verification.md`。

---

## 0. 工作顺序与阶段依赖关系（必须严格按序推进）

```mermaid
flowchart LR
    G1["第 1 组: 技术面与组合读授权\n(可独立先行)"] --> G5
    G2["第 2 组: 行业总顶与风控门禁\n(可与第 1、3 组并行)"] --> G4
    G3["第 3 组: 四个受治理数据源与回填\n(可与第 1、2 组并行)"] --> G4
    G4["第 4 组: 论点监测引擎推广与 BUG.yaml 签字\n(依赖第 2 组档位校验 + 第 3 组真实数据回放)"] --> G5
    G5["第 5 组: Chief 快照、表态关口与全链路演练\n(依赖第 1、2、4 组全部完成)"] --> G6
    G6["第 6 组: 全量测试基线门禁与上线切换\n(最终放行关口)"]
```

- **并行段**：第 1 组（技术面 `extra_symbols`）、第 2 组（风控 `sector_total_cap` + 档位校验）、第 3 组（XBRL 扩充 + NPORT-P + KEV/1.05 + 实验室登记）彼此代码无耦合，可按 G1 → G2 → G3 顺序或并行开发单测。
- **汇合门禁 1（进第 4 组前）**：第 2 组的档位上限校验与第 3 组的 11 家 XBRL 7 季回填必须先就位，第 4 组才能在真实历史数据上回放 `BUG` 规则触发频率供用户签字。
- **汇合门禁 2（进第 6 组上线前）**：第 5 组的隔离环境 Chief + 风控 + 表态关口 dry-run 演练通过，且 `./scripts/run_tests.sh` 对比 `docs/TEST_BASELINE.md` 新增失败为 **0**，方可开启生产调度开关。

---

## 1. 技术面分析师与组合读边界接入（修复 `BUG` 技术面盲区）

- [ ] **1.1 声明式 `extra_symbols` 配置与计划展开**
  - **动作**：在 `config/technical.yaml` 的 `universe` 下新增 `extra_symbols: [BUG]`；修改 `src/ats/workflow/planning.py` 中 `_scopes("technical-review", ...)`，使其在 `portfolio` 作用域下返回 `dedup(pead.targets ∪ technical.universe.extra_symbols) - exclude - cashlike`，同时确保 `information-brief` 与 `fundamental-*` 仍严格只展开 `pead.targets`。
  - **验收标准**：
    1. 单测断言：`extra_symbols: [BUG]` 时，`build_plan(requested_tasks=["technical-review"], scope=portfolio)` 包含 `entity:BUG`，而 `information-brief` / `fundamental-routine` 计划中**不含** `BUG`；
    2. 单测断言：模拟账户持仓变化前后，`decision_requirements.restore` 重建的 `plan_hash` 100% 恒定，不报 `configuration drift`。
- [ ] **1.2 业务读门禁放行与 `BUG` 实盘只读探针**
  - **动作**：修改 `src/ats/workflow/runtime_reads.py` 的 `configured_entities`，使 `consumer in {"technical", "chief"}` 在 `portfolio` 作用域下包含 `extra_symbols`；在隔离库执行一次 `technical-review` 单任务。
  - **验收标准**：
    1. 单测覆盖 `chief` 读取 `BUG` 的 `technical_review` 投影与参考报价时不抛 `ReadUnavailable`，而未配置的陌生代码仍被 `ReadUnavailable` 拦截；
    2. 隔离运行实测产出 `BUG` 七点评分、SMA20/50/200、VIX 缩放与建议敞口（日线根数 ≥ 200，`stale=False`），结果贴入 `verification.md`。

---

## 2. 网络安全行业总上限与 ETF 监测新鲜度风控（不设子层上限）

- [ ] **2.1 `sector_caps` 配置解析、工具归属与监测档位上限校验**
  - **动作**：`src/ats/config.py` 与 `schemas/risk.py` 新增 `sector_caps`（`cybersecurity.weight_cap: 0.20`）及 `instruments.<SYM>.sector` 解析；在 `config/risk.yaml` 登记 `BUG`（`economic_entity: BUG_ETF, product_type: etf, sector: cybersecurity`）；将 `_check_tiers_within_layer_cap` 升级为取标的适用静态上限（层上限、行业总上限）中的最严值。
  - **验收标准**：
    1. 单测覆盖：① 无 `layer_key` 但有 `sector: cybersecurity (0.20)` 且 `tiers` 最大为 `0.10` 时加载通过；② `tiers` 最大为 `0.25 > 0.20` 时加载失败；③ 既无层上限也无行业上限时加载失败；
    2. 确认 `ruleset_version()` 因 `risk.yaml` 变更产生新稳定哈希。
- [ ] **2.2 组合画像与修订审查硬规则 `sector_total_cap`**
  - **动作**：在 `src/ats/risk/assess.py`、`marginal.py`、`checks.py` 实现行业总敞口聚合与 `sector_total_cap` 硬规则（只拦截使超限行业敞口增加的订单，返回精确 `allowed_boundary.max_additional_notional`）。
  - **验收标准**：
    1. 单测精确复现设计文档数值例：NLV $1,000,000、现持 `BUG` 5%（$50,000）时，买 $160,000 被驳回且 `max_additional_notional == 150000`；买 $140,000 通过；现持 22% 时卖出 $30,000 减仓单顺利通过；
    2. 单测验证多笔同行业订单（如同时买 `BUG` 与另一标记 `sector: cybersecurity` 标的）各自不超限、合并超 20% 时整条修订被驳回；
    3. 单测验证 `REPAIR_ONLY / EMERGENCY` 状态下 `sector:cybersecurity` 利用率纳入“不得恶化”检查。
- [ ] **2.3 监测型 ETF 新鲜度禁加仓规则 `thesis_uncovered_or_stale`**
  - **动作**：在 Chief 快照组装与 `risk/checks.py::review_revision` 之间传递 `uncovered_thesis`（对不在 `pead.targets` 但存在 `config/thesis/<SYM>.yaml`、且无 8 天内有效 `thesis_monitor` 投影的标的）；命中且动作为增仓时判硬违规 `thesis_uncovered_or_stale`。
  - **验收标准**：
    1. 单测覆盖：`BUG` 监测缺失或满 9 天过期时，买单与卖 Put 被 `thesis_uncovered_or_stale` 驳回，卖单与持有正常通过；
    2. 已有 `ANT`（同时在 `pead.targets` 内）既有 `fundamental_uncovered` 行为不受影响。

---

## 3. 受治理数据底座建设与历史回填（按实测口径落地）

- [ ] **3.1 11 家安全证人实体注册与 SEC XBRL 标签扩充（零模型调用）**
  - **动作**：在 `config/entities.yaml` 注册 `BUG` 及 11 家证人（`NET, PANW, FTNT, ZS, CRWD, S, OKTA, SAIL, TENB, QLYS, RPD`），其中 **`S` 与 `NET` 强制开启 `code_ambiguous: true` + `association_scope: headline`**；在 `sec_companyfacts` 映射中补入 `RevenueFromContractWithCustomerIncludingAssessedTax`（修复 `CRWD` 营收）、`ContractWithCustomerLiabilityCurrent`（流动递延收入）与 `RevenueRemainingPerformanceObligation`（RPO），并在隔离/生产库回填 11 家最近 7 个季度 XBRL 数据。
  - **验收标准**：
    1. 单测断言：正文中含普通英文 `"s"`、`".net"`、`"net income"` 的无关文章**不会**误关联到 `S` 或 `NET`；
    2. 验收查询断言：11/11 家最近 7 季单季 GAAP 营收、毛利、流动递延收入齐全无缺（特别核验 `CRWD` 最新季营收为 ~$1,583.4M 而非空值），10/11 家（除 `RPD` 外）XBRL `RPO` 序列可查询且带完整血缘；覆盖矩阵写入 `verification.md`。
- [ ] **3.2 ETF 成分权重适配器 `etf_constituent_holdings`（SEC `NPORT-P` 主源 + 本地 CSV 覆盖）**
  - **动作**：实现 `src/ats/data/sources/etf_holdings.py` 与质量门（权重和 `[95%, 105%]`、成分数 `≥ 15` 且环比变动 `≤ 35%`、`known_at >= period_end`），接入 `Global X Funds (CIK 0001432353)` 的 `BUG` `NPORT-P` 申报并支持 `var/etf_drop/BUG/*.csv` 覆盖。
  - **验收标准**：
    1. 单测覆盖权重残缺隔离、未来 `as_of` 不穿越、重复拉取 `no_change` 不造新 vintage；
    2. 真实拉取最新一期 `BUG` `NPORT-P`，成功解析全部 ~34 只成分股与权重，准确算出 `platform / identity / discovery / 未分组` 四块权重合计，结果写入 `verification.md`。
- [ ] **3.3 权威威胁侧适配器（`cisa_kev` + `sec_cyber_incidents`）与实验室安全产品登记**
  - **动作**：实现 `cisa_kev.py`（CISA JSON 月度新增 + 目录缩水隔离）、`sec_cyber_incidents.py`（EDGAR 8-K 严格校验 `"1.05" in items` 且 `form == "8-K"` 去重季度计数），以及 `config/data/security_product_registry.yaml` 加载校验器（含已公开发布的 Claude Code Security 等初始权威条目）。
  - **验收标准**：
    1. 单测验证 `sec_cyber_incidents` 精确剔除正文误命中与 `8-K/A` 重复计数；`cisa_kev` 未完结自然月不污染完结月趋势；`security_product_registry` 缺官方 URL 时拒绝加载；
    2. 真实拉取 2024-01 至今 CISA KEV 月序列与 8-K Item 1.05 季序列，核对样本与实测探针一致。
- [ ] **3.4 非 XBRL 披露指标（`ARR / Billings / NRR`）配置与近 4 季回填**
  - **动作**：为披露非 XBRL 核心指标的安全发行人配置 `company_disclosure_metrics` 清单及财报文件/日历刷新范围（确认**不加入** `pead.yaml` `observe`）；抽取最近 4 个季度候选并导出人工确认表供用户核验发布。
  - **验收标准**：
    1. 架构检查确认 `chain_evidence_daily` 不会扫描这 11 家安全公司；
    2. 自动核验 100% 具备原文片段数字匹配，仅年报披露 `NRR` 的公司在 10-Q 期如实记为“未披露”；用户确认后发布记录落库。

---

## 4. 论点监测引擎推广与 `BUG` 观测体系签字（依赖第 2、3 组）

- [ ] **4.1 输入提供方分派（`ai_lab` / `security_basket`）与 `ANT` 零漂移校验**
  - **动作**：重构 `src/ats/agents/thesis/inputs.py` 与 `schemas/thesis.py`，按 `inputs` 分派封闭序列集，新增 `SecurityBasketInputs`。
  - **验收标准**：
    1. 单测断言：`config/thesis/ANT.yaml` 的规范化哈希与改动前逐字节一致，重跑 `ANT` 监测输出投影无回归；
    2. 单测断言：跨 provider 混用序列名在加载时即报错。
- [ ] **4.2 `issuer_majority`、并购期 `inorganic` 剔除与篮子复核点**
  - **动作**：在 `shapes.py` 与 `engine.py` 实现 `issuer_majority`、`growth_slowing_consecutive`、`basket.inorganic` 4 季隔离（登记 `PANW` 收购 CyberArk 隔离窗口；预留 `CRWD–ZS` 交割触发）以及“平台组过半当季财报入库 / 实验室安全产品 GA 满 8 周”双复核点。
  - **验收标准**：
    1. 单测覆盖：`PANW` 隔离剔除后 2/5 不恶化、3/5 恶化；有效样本 `< min_issuers` 返回“未覆盖”且令 `all_of` 加仓条件不满足；同一财季复核点只触发一次、非复核点结论恒为“观察中”。
- [ ] **4.3 历史数据回放与 `config/thesis/BUG.yaml` 用户签字落盘**
  - **动作**：用第 3 组已入库的真实 7 季 XBRL 营收/RPO 与已确认披露指标，在隔离环境回放 `design.md` D4 的 `BUG` 规则草案，生成一份真实样例报告《持仓论点监测-BUG-<日期>.md》供用户审阅签字后正式写入 `config/thesis/BUG.yaml`。
  - **验收标准**：
    1. 回放报告清晰分开“确定性代码判定（含被隔离的 `PANW` 明细）”与“受限模型附注”；
    2. 用户签字确认三档仓位（`3% / 5% / 10%`）与规则阈值，签字记录写入 `verification.md`。

---

## 5. Chief 决策链闭环与端到端隔离演练（依赖第 1、2、4 组）

- [ ] **5.1 Chief 上下文与表态关口联动验证**
  - **动作**：在 `skills/chief/SKILL.md` 补充一句边界说明（`BUG` 为监测型主题 ETF，无 PEAD 基本面档案，其仓位档位循 `ThesisMonitor` 信号一次最多跨一档，同时受技术面破位保护与网络安全 20% 行业总顶约束）；在隔离环境分别用“常规观察态”“复核点合成 `E1` 退出信号”“`BUG` 监测过期态”跑三次 Chief → 表态关口 → 风控完整 dry-run（运行前先报告预计模型请求数，绝不加 `--yes`，绝不触发真实券商提交）。
  - **验收标准**：
    1. 合成 `E1` 复核点退出信号下：若人为移除 `signal_responses`，表态关口确定性退回修订且不进风控；正常运行时 Chief 给出 `target_weight=0` 清仓提案或 ≥ 15 字拒绝理由；
    2. 监测过期态下：合成加仓提案被风控 `thesis_uncovered_or_stale` 硬拦截；
    3. 全程 0 笔真实券商订单，三次演练审计链完整写入 `verification.md`。
- [ ] **5.2 文档同步更新**
  - **动作**：同步更新 `docs/agents/TECHNICAL_ANALYST.md`（说明 `extra_symbols`）、`docs/agents/RISK_SYSTEM.md`（说明 `sector_caps` 与 `thesis_uncovered_or_stale`）及 `docs/ARCHITECTURE.md` §7.2/§10 对应描述。
  - **验收标准**：文档示例与代码字段名、测试断言 100% 一致。

---

## 6. 全量基线回归门禁与生产上线观察（最终关口）

- [ ] **6.1 全量测试基线对比**
  - **动作**：运行唯一权威测试入口 `./scripts/run_tests.sh`，与 `docs/TEST_BASELINE.md` 逐项比对。
  - **验收标准**：**新增失败数为 0**；架构守卫测试（禁止跨分析师越权读观点、禁止直调 Provider、禁止新增下单入口）全部通过。
- [ ] **6.2 定时调度开启、常驻进程重启与首周核验**
  - **动作**：经用户批准后，在 `config/data/schedules.yaml` 开启新增采集任务，确认 `thesis-monitor` 覆盖 `ANT` 与 `BUG`，在两次调度空窗期重启 `com.ats.data-refresh` 与 `com.ats.dispatcher`。
  - **验收标准**：
    1. 首个工作日 `technical-review` 自动产出 `BUG` 投影，`chief-daily` 快照同时冻结 `BUG` 技术面与论点监测投影；
    2. 首个周六 `thesis-monitor` 自动产出 Obsidian 报告，状态未变时不误推飞书；核验结果归档至 `verification.md`。
