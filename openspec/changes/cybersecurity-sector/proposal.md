# Proposal

## Why

一阶段变更 `cybersecurity-bug`（分支 `feat/cybersecurity-bug`）完成了 `BUG` ETF 持仓的技术面日频盯盘、20% 网络安全行业总顶风控、篮子论点监测以及 11 家安全代表公司与客观威胁数据底座。但 `BUG` ETF 本质上是一个“好坏混装的过渡容器”——它既持有控制面寡头（`NET, PANW, FTNT, ZS, CRWD, OKTA, SAIL`），也混装了约一成最容易被基座模型代码推理直接替代的传统漏洞扫描单点工具（`TENB, QLYS, RPD`）及大量平庸尾部成分。

要回答用户投资叙事中的第二个终极问题——**“网络安全各大控制面中，谁是类似 AI 硬件中 TSMC 那样的长期过路费寡头？何时该从 `BUG` 提纯到 2–3 只控制面龙头个股？”**——必须开启系统的 `Layer Analyst → Sector Analyst` 周度命题印证与截面选股链条。

当前系统的产业链证据抽取、事件成分路由、受治理知识库以及 Chief 决策档案均硬编码绑定单一行业 `ai_hardware`。本变更（二阶段 `cybersecurity-sector`）将研究与决策管线干净地泛化为**多行业架构**，直接复用一阶段已落地的全部安全数据源，上线 `config/sectors/cybersecurity.yaml` 四层控制面体系，并打通“从 `BUG` ETF 向胜出控制面龙头个股提纯”的完整闭环。

## What Changes

- **多行业研究管线解耦（消除单行业 `"ai_hardware"` 硬编码）**：
  - **按行业隔离的链证据抽取与归纳**：改造 `agents/evidence/observer.py`、`proposer.py`、`chain/induction.py`、`chain/articles.py` 及 `chain_evidence_daily`，按标的所属行业（及跨链证人归属）动态解析对应 `config/sectors/<sector>.yaml` 的 `concept_menu`。安全公司财报只按安全命题菜单抽取，AI 硬件公司只按硬件命题菜单抽取；跨链证人（`ANT, OPENAI, MSFT, GOOG`）无需重复采集文档，在两套行业命题中独立归属、零串味。
  - **多行业事件成分与临时复审路由**：`agents/information/event_components.py`、`workflow/material_events.py` 与 `workflow/report_publishers.py` 从写死 `"ai_hardware"` 扩展为遍历 `pead.yaml` `sector_review.sectors: [ai_hardware, cybersecurity]`，使基模发布代码安全产品、全球级零日爆发、安全厂商内核故障或重大并购可自动触发对应安全层的临时 `layer-review → sector-review`。
  - **多行业策展知识库与一线安全非结构化信源（实测 HTTP 200）**：将单一知识库源扩展为多行业知识语料，新增 `config/knowledge/` 四篇安全控制面判据笔记；在 `config/data/unstructured.yaml` 接入 2026-12-16 实测 `HTTP 200` 的五个免鉴权高质量源（*Cloudflare Security RSS*、*Google Project Zero Feed*、*CISA Cybersecurity Advisories XML*、*KrebsOnSecurity RSS*、*OpenAI News RSS*），并按标的增幅同比例上调 `ibkr_news` 单次正文配额；Cloudflare Radar API 作为带 Token 可选源（未配 `CLOUDFLARE_API_TOKEN` 时显式返回 `unauthorized` 缺口而不阻断流程）。
- **网络安全四层控制面与“研究分层 / 风控总顶解耦”模式（`config/sectors/cybersecurity.yaml`）**：
  - 建立四个控制面层：
    - `C1_edge_net`（公网边缘与企业网闸层：`NET, PANW, FTNT, ZS`）；
    - `C2_runtime_kernel`（操作系统内核与云运行时层：`CRWD, S`）；
    - `C3_identity_pam`（身份目录与机器/Agent 特权层：`OKTA, SAIL`，并在证人与叙述层关联 `PANW` 并入的 CyberArk 业务）；
    - `C4_vuln_appsec`（漏洞发现与静态扫描金丝雀层：`TENB, QLYS, RPD`，显式标记 `tradable: false` 只读观察层）。
  - **无子层风控帽的合并行业预算契约（Pooled Sector Cap）**：遵循已对齐的设计共识，`cybersecurity` **不配置 `sector_layer_caps` 子层风控上限**，全行业统一受一阶段 `sector_caps.cybersecurity: 0.20`（20% NAV）总顶约束。`Sector Analyst` 正常产出行业与 C1–C4 各层的定性配置档位（`超配 / 标配 / 低配 / 清仓`）、风险命题下调记录与层内个股截面排序，供 Chief 在 20% 行业总池内向真正胜出的龙头集中配置，无需人为编造 `PANW` 的跨层风控比例。
  - **金丝雀只读层硬保护**：标记为 `tradable: false` 的层（`C4_vuln_appsec`）其成员仅允许留在只读证据名单，配置校验与风险审查硬性拒绝将其加入 `pead.targets` 或提交任何新增敞口买单。
- **多行业决策档案与“从 `BUG` 提纯至龙头个股”演进闭环**：
  - `config/workflow/research_schedules.yaml` 新增周六 `sector-review`（`scope: {kind: sector, id: cybersecurity}`，自动先跑 C1–C4 `layer-review`，产出 Obsidian 层报告与交互式 `层分析-网络安全-<日期>.html` 看板）。
  - `config/workflow/decision_profiles.yaml` 支持多行业聚合与**新行业影子观察期**（初期 `cybersecurity` 置于 `optional_sectors` 观察两周，不因新行业调优阻断 `ai_hardware` 日常决策；验收签字后迁入正式 `sectors`）。
  - **ETF + 直持个股并存穿透可视性**：在换仓过渡期，风控日报与 Clerk 日报利用一阶段 `etf_constituent_holdings` 快照，自动披露单一安全实体在“直接持仓 + `BUG` ETF 穿透”下的合并底层权重。

## Capabilities

### New Capabilities
- *(无全新顶层域；全部能力按仓库既有双层规范挂入对应领域)*

### Modified Capabilities
- `sector/chain-layers`：允许卫星行业采用“层仅承担传导位置与截面 cohort、风险预算上收至行业总顶”的解耦模式；定义 `cybersecurity` 四层控制面结构与 `tradable: false` 金丝雀只读层契约。
- `agent/sector-allocation`：定义无子层 `weight_cap`（合并行业总顶模式）下三级配置结论、风险下调档位与截面排名的输出自洽契约。
- `scheduling/material-event-routing`：事件成分校验与 `material_development` 临时复审路由从单行业扩展为多激活行业动态匹配。
- `data/unstructured-ingestion`：多行业人工策展知识库准入、一线安全/基模 RSS 信源接入与按行业归属隔离的链证据抽取。
- `decision/research-snapshot`：决策档案支持多行业投影冻结及 `optional_sectors` 影子观察期平滑切换。
- `risk/deterministic-review`：新增 `tradable: false` 只读观察层标的禁买硬校验，以及风险日报中的 ETF 底层穿透敞口披露。

## Impact

- **前置依赖**：必须在一阶段 `cybersecurity-bug`（分支 `feat/cybersecurity-bug`）完成数据回填与风控总顶验收后合入。
- **配置**：新增 `config/sectors/cybersecurity.yaml`、`config/knowledge/` 四篇安全判据笔记；更新 `config/pead.yaml`（`sector_review.sectors` 及只读 `observe` 纳入安全证人）、`config/data/unstructured.yaml`、`config/data/schedules.yaml`、`config/workflow/research_schedules.yaml`、`config/workflow/decision_profiles.yaml`。
- **代码**：`src/ats/config.py`、`src/ats/schemas/sector.py`、`src/ats/agents/evidence/`、`src/ats/agents/information/event_components.py`、`src/ats/agents/layer/`、`src/ats/agents/sector/`、`src/ats/agents/chief/assemble.py`、`src/ats/workflow/planning.py`、`src/ats/workflow/material_events.py`、`src/ats/workflow/consumer_health.py`、`src/ats/risk/assess.py`、`src/ats/risk/checks.py`。
- **模型成本**：周六新增 4 层结构 + 4 层层级 + 1 次跨层轮动 = 每周 9 次中档/高档结构化调用（上下文紧凑，单层 5k–15k 字符）；财报季 11 家安全证人每家每季抽取 1 次财报链证据；日常新增 RSS 文章经关键词与封闭 `concept_menu` 预筛并受 `max_per_run` 硬封顶。
