# Tasks — 二阶段 `cybersecurity-sector`（分支 `feat/cybersecurity-sector`）

> **强前置条件**：本分支叠加于一阶段分支 `feat/cybersecurity-bug` 之上，**必须在一阶段 `cybersecurity-bug` 全量验收通过并完成 11 家安全证人基础财务/披露回填后**方可进入合入与上线流程。
>
> **生产防停摆纪律**：新行业 `cybersecurity` 上线首两周**必须先放在 `decision_profiles.yaml` 的 `optional_sectors` 影子档运行**，确认周报、HTML 看板与证据抽取稳定无缺口后，再经用户签字切入正式必需行业。任何 `src/ats/` 改动落盘后须在调度空窗期 `kickstart -k` 重启常驻进程。
>
> **统一证据归档**：每组验收记录均写入 `openspec/changes/cybersecurity-sector/verification.md`。

---

## 0. 工作顺序与阶段依赖关系（必须严格按序推进）

```mermaid
flowchart LR
    P1(["前置: 一阶段 feat/cybersecurity-bug 验收完成"]) --> G1 & G2
    G1["第 1 组: 多行业研究管线解耦\n(链证据菜单隔离 · 事件路由 · 多行业知识库)"] --> G3
    G2["第 2 组: 安全知识笔记与一线安全 RSS 信源准入\n(可与第 1 组并行)"] --> G3
    G3["第 3 组: cybersecurity.yaml 四层控制面与命题两步法校准\n(依赖第 1 组路由 + 第 2 组真实语料抽取)"] --> G4
    G4["第 4 组: 无子层帽行业评审、HTML看板与只读层风控锁\n(依赖第 3 组配置与证据)"] --> G5
    G5["第 5 组: 多行业决策快照(影子档)与 ETF→个股换仓演练\n(依赖第 4 组评审投影)"] --> G6
    G6["第 6 组: 全量基线回归、两周影子观察与正式转正"]
```

---

## 1. 多行业研究管线解耦（消除 `"ai_hardware"` 单行业硬编码）

- [ ] **1.1 链证据抽取与归纳按行业隔离封闭 `concept_menu`**
  - **动作**：改造 `src/ats/agents/evidence/observer.py`、`proposer.py`、`chain/induction.py`、`chain/articles.py` 及 `evidence_observations` 存储键（加入 `sector` 维度，默认兼容既有 `"ai_hardware"` 行），实现 `sectors_for_entity(entity)` 按实体所属行业生成专属封闭概念菜单。
  - **验收标准**：
    1. 单测断言：`CRWD` 抽取时的 `concept_menu` 仅含 `cybersecurity` 概念、0 个半导体概念；`TSM` 抽取时的提示词全文与判读缓存键与改造前**逐字节完全一致**（确保既有 `ai_hardware` 判读缓存零失效！）；
    2. 单测断言：跨链证人 `ANT` / `MSFT` 在同一文档上分别按 `ai_hardware` 与 `cybersecurity` 抽取时，两批观测按 `sector` 独立存储、重跑任一侧不覆盖另一侧。
- [ ] **1.2 多行业事件成分校验与 `material_development` 临时复审路由**
  - **动作**：改造 `src/ats/agents/information/event_components.py::chain_scope` 与 `src/ats/workflow/material_events.py`、`report_publishers.py`，动态遍历 `pead.yaml` `sector_review.sectors` 中的全部激活行业，按层键反查所属行业提交 `layer-review → sector-review`。
  - **验收标准**：
    1. 单测覆盖：`C2_runtime_kernel` 重大首发成分只触发 `cybersecurity` 的 `layer-review` 与 `sector-review`，`ai_hardware` 触发次数为 0；
    2. 单测覆盖：`ANT` 发布代码安全工具点名 `C4_vuln_appsec` 的跨层重大成分通过发布契约校验并准确路由至 `C4_vuln_appsec`。
- [ ] **1.3 多行业知识库准入与健康检查解耦**
  - **动作**：将 `ai_hardware_knowledge_corpus` 与 `workflow/consumer_health.py`、`layer_sector_inputs.py` 扩展为按请求行业核验该行业各层 `structure_notes` 的发布状态。
  - **验收标准**：单测覆盖单跑 `cybersecurity` 层评审时只检查安全知识笔记，单跑 `ai_hardware` 时只检查硬件知识笔记，互不误报。

---

## 2. 安全控制面策展知识库与一线安全信源接入

- [ ] **2.1 编写四篇年度级不变的安全控制面知识笔记（`config/knowledge/`）**
  - **动作**：编写并准入《安全控制面与定价机制.md》《公网边缘与零信任网关.md》《内核探针与云运行时整合.md》《机器特权身份与AI攻防边界.md》（严格遵守知识库纪律：**只写商业模式、控制面物理位置与护城河判据，不写任何当期数字或主观排名**；文件名 stem 保持独特以通过 `kb_audit` 越层引用检测）。
  - **验收标准**：`ats data document-ingest` 准入 100% 通过，`kb_audit` 零越层误报、零盲区告警。
- [ ] **2.2 接入实测通过的 5 个免鉴权安全/基模信源并调整 `ibkr_news` 配额**
  - **动作**：在 `config/data/unstructured.yaml` 与 `schedules.yaml` 注册并接入 2026-12-16 实测 `HTTP 200` 的 *Cloudflare Security RSS*、*Google Project Zero Feed*、*CISA Advisories XML*、*KrebsOnSecurity RSS*、*OpenAI News RSS*（外加可选带 Token 的 Cloudflare Radar API，缺凭证时返回 `unauthorized`）；将 11 家安全证人正式移入 `config/pead.yaml` `observe:`，并将 `ibkr_news` `max_body_requests` 从 36 上调至 48。
  - **验收标准**：
    1. 隔离目录执行一轮真实 `article-ingest`，5 个免费信源均 `succeeded` 或 `no_change`，`ats data quality` 抽样身份与正文完整率 100%，quarantine 不混入默认查询；
    2. 核验 `ibkr_news` 单轮抓取中原有半导体 `targets` 未因新增安全 `observe` 标的而被挤出配额。

---

## 3. `config/sectors/cybersecurity.yaml` 四层结构与命题两步法校准（依赖第 1、2 组）

- [ ] **3.1 建立四层控制面骨架并跑首轮真实证据扫描（两步法第一步：先看观测再锁证人）**
  - **动作**：创建 `config/sectors/cybersecurity.yaml`（`sector_etf: BUG, benchmark: QQQ`，C1 `NET/PANW/FTNT/ZS`、C2 `CRWD/S`、C3 `OKTA/SAIL`、C4 `TENB/QLYS/RPD` 设 `tradable: false`），先在隔离环境对 11 家最新季报与已准入安全文章跑一轮证据抽取，统计每个候选维度与证人的真实发声覆盖率。
  - **验收标准**：输出 `证人 × 维度` 真实命中矩阵到 `verification.md`；凡全库 0 条发声的“公司不会说的话”一律从 `expect_from` 中剔除或改写为公司真实披露口径（杜绝把覆盖率分母虚做大）。
- [ ] **3.2 锁定 `common / risk / relative` 命题矩阵与客观威胁观察器接入**
  - **动作**：按 3.1 校准结果定稿 C1–C4 的共同命题、风险命题（含 `foundation_model_appsec_displacement_risk` 与 `hyperscaler_network_security_bundling_risk`）和相对命题；将一阶段的 `cisa_kev`、`sec_cyber_incidents` 与 `security_product_registry` 注册为 `regulator / competitor` 链证据源接入判读闭环。
  - **验收标准**：
    1. 配置加载测试通过：`C4` 标为 `tradable: false`，若测试将 `TENB` 塞入 `pead.targets` 则加载立即报错；
    2. 每条 `common` 与 `risk` 命题均具备 ≥ 2 类独立证人立场（`incumbent` + `regulator` 或 `competitor`），不存在只能 `self_reported` 自说自话的孤立命题。

---

## 4. 无子层帽行业评审、HTML 看板与穿透风控（依赖第 3 组）

- [ ] **4.1 无子层 `weight_cap`（合并行业总顶模式）下的 `Layer Analyst` 与 `Sector Analyst` 适配**
  - **动作**：在 `schemas/sector.py`、`agents/sector/cross_section.py` 与 `agents/sector/review.py` 完善 `weight_cap is None` 及 `tradable: false` 层的处理（产出四层配置档位、风险下调记录与 C1–C3 截面复合排名，`LayerAllocation.budget` 为 `None`，`C4` 成员固定标注 `只读观察`）。
  - **验收标准**：
    1. 单测覆盖：`weight_cap=None` 时不报除零或空指针错误，`SectorAllocation` schema 校验通过，且既有 `ai_hardware` 八层预算换算数字 100% 不变；
    2. 隔离环境完整跑通一次 `cybersecurity` 的 `layer-review → sector-review`，成功在临时输出目录生成 4 份层 Markdown 报告、1 份行业总报告与可交互单文件 `层分析-网络安全-<日期>.html` 看板，由用户审阅确认。
- [ ] **4.2 风控 `non_tradable_layer_blocked` 硬规则与 ETF 底层穿透日报**
  - **动作**：在 `src/ats/risk/checks.py` 增加 `non_tradable_layer_blocked` 硬规则（拦截任何对 `tradable: false` 层成员的增敞口订单）；在 `risk/assess.py` 与日报渲染器中读取 `etf_constituent_holdings` 增加“直持 + `BUG` 穿透合并底层权重”展示。
  - **验收标准**：
    1. 单测断言：对 `TENB / QLYS / RPD` 的买单或卖 Put 100% 被 `non_tradable_layer_blocked` 驳回；
    2. 单测断言：持 5% `BUG` + 6% `NET`（`BUG` 内 `NET` 占 6.9%）时，日报准确输出 `NET` 穿透合计 `6.35%` 及快照日期；快照缺失时显式显示“穿透快照未覆盖”。

---

## 5. 多行业决策快照与“从 `BUG` 提纯到龙头个股”演练（依赖第 4 组）

- [ ] **5.1 `decision_profiles.yaml` 多行业与 `optional_sectors` 影子档支持**
  - **动作**：扩展 `src/ats/workflow/planning.py`、`decision_requirements.py` 与 `agents/chief/assemble.py`，支持 `optional_sectors: [cybersecurity]`（影子期缺口入 `optional_excluded` 不阻断）与正式多行业 `sectors: [ai_hardware, cybersecurity]`（正式期缺口判 `incomplete` 阻断），并在 `event_alignment_block` 支持跨行业同一事件簇（如 `ANT` 发布安全产品同时牵动 L1 与 C4）归并展示防重复计价。
  - **验收标准**：
    1. 单测覆盖影子期 `cybersecurity` 缺口不阻断 `chief-daily`、正式期缺口严格阻断、已冻结旧周期恢复零漂移；
    2. 单测覆盖同一 `ANT` 安全事件簇在 Chief 上下文中归并到同一标题下。
- [ ] **5.2 “减持 `BUG` → 换入胜出控制面龙头”端到端隔离演练**
  - **动作**：在隔离环境中模拟某控制面龙头（以 `NET` 为例）连续胜出、升级入临时 `pead.targets` 并配好 `NET.yaml` 打分卡的场景，跑一次 Chief → 表态关口 → 风控完整换仓 dry-run（运行前报告请求数，绝不碰真实券商）。
  - **验收标准**：
    1. Chief 同时读到 `BUG` 论点监测、`cybersecurity` 四层评审与 `NET` 基本面/技术面，拟出卖部分 `BUG`、买 `NET` 的组合提案；
    2. 风控正确将交易后剩余 `BUG` + 新增 `NET` 合并计入 `sector_caps.cybersecurity ≤ 20%` 并输出穿透占比；记录写入 `verification.md`。

---

## 6. 全量基线回归、两周影子运行与正式转正（最终关口）

- [ ] **6.1 全量测试基线门禁**
  - **动作**：执行 `./scripts/run_tests.sh` 并对照 `docs/TEST_BASELINE.md`。
  - **验收标准**：**新增失败数为 0**；`ai_hardware` 全部既有测试与架构守卫 100% 绿灯。
- [ ] **6.2 开启周六 `cybersecurity` 定时评审并影子运行两周**
  - **动作**：在 `config/workflow/research_schedules.yaml` 登记周六 10:15（台北时间，排在 `ai_hardware` 09:30 与 `thesis-monitor` 11:00 之间）运行 `sector-review (cybersecurity)`，`decision_profiles.yaml` 置 `optional_sectors: [cybersecurity]`，空窗期重启 `com.ats.dispatcher`。连续观察两个周六周期。
  - **验收标准**：连续两周 4 层投影、行业配置、Obsidian 报告与 HTML 看板全部自动生成无缺口，且未对 `chief-daily` 造成任何误阻断；观察表写入 `verification.md`。
- [ ] **6.3 用户签字转正与文档收口**
  - **动作**：经用户审阅两周影子产出并签字后，将 `cybersecurity` 从 `optional_sectors` 移入正式 `sectors`，更新 `README.md`、`docs/ARCHITECTURE.md`、`docs/agents/LAYER_ANALYST.md` 与 `docs/agents/SECTOR_ANALYST.md` 中“目前仅覆盖 AI 硬件”的表述。
  - **验收标准**：主文档与生产配置 100% 同步，签字归档。
