# Design

## 1. 架构演进目标：从“管住 `BUG` Beta”到“选出控制面长期冠军”

在一阶段 `cybersecurity-bug` 已将 11 家安全代表公司的 XBRL（营收、毛利、递延收入、10/11 家 `RPO`）、季报专有指标（`ARR / Billings / NRR`）、客观威胁序列（CISA KEV、SEC 8-K `Item 1.05`）和基模安全产品登记纳入受治理数据层的基础上，二阶段解决三个核心架构问题：

1. **如何在同一套系统里同时运行 `ai_hardware` 与 `cybersecurity` 两条产业链，既共享跨界证人（`ANT, OPENAI, MSFT, GOOG`），又保证证据抽取、事件路由与知识库绝不串味？**
2. **在“网络安全不设 C1–C4 子层风控上限、统一共享 20% 行业总顶”的共识下，层次分析师、行业分析师与风控之间如何定契约？**
3. **如何安全、无阻塞地完成“新行业影子观察 → 正式并入每日 Chief 快照 → 胜出龙头升级为 PEAD 个股替代 `BUG`”的状态跃迁？**

---

## 2. 多行业工作流与跨链证人共享拓扑

```mermaid
flowchart TB
    subgraph SHARED_DOCS["同一份已准入共享事实与文档库 (采一次，多链按各自菜单读)"]
        DOC_HW["AI 硬件公司财报与新闻 (NVDA / TSM / SKHY ...)"]
        DOC_CROSS["跨界巨头事实与文档 (ANT / OPENAI / MSFT / GOOG)"]
        DOC_SEC["安全厂商财报与一线安全信源 (NET / PANW / CRWD / OKTA / TENB ... + CISA / Project Zero / Cloudflare RSS)"]
    end

    subgraph ROUTER["按行业隔离的封闭菜单路由器 (Sector-Scoped Concept Router)"]
        MENU_HW["ai_hardware 命题菜单 (L1-L8 concepts)"]
        MENU_SEC["cybersecurity 命题菜单 (C1-C4 concepts)"]
    end

    DOC_HW --> MENU_HW
    DOC_CROSS -->|"作为 L1/L2 主体"| MENU_HW
    DOC_CROSS -->|"作为跨界侵蚀/捆绑证人 (competitor)"| MENU_SEC
    DOC_SEC --> MENU_SEC

    MENU_HW --> LAYER_HW["Layer Analyst (L1-L8)"] --> SEC_HW["Sector Analyst (ai_hardware · 绑定八层风控预算)"]
    MENU_SEC --> LAYER_SEC["Layer Analyst (C1-C4)"] --> SEC_SEC["Sector Analyst (cybersecurity · 共享 20% 行业总顶，无子层帽)"]

    SEC_HW & SEC_SEC --> CHIEF["Chief 唯一决策者 (合并快照 + 事件簇跨行业对齐)"]
```

### D1 按行业归属隔离的链证据抽取（零串味、零重复采集）

- **现状痛点**：`observer.py::concept_menu(symbol, sector="ai_hardware")` 默认只查 `ai_hardware.yaml`；一阶段若把安全公司放进 `pead.yaml` `observe`，会被拿去硬套 HBM/CoWoS 维度，全部落入未映射池并白花模型请求。
- **解耦设计**：
  1. 新增确定性归属解析函数 `sectors_for_entity(entity)`：遍历 `pead.yaml` `sector_review.sectors` 下所有行业 YAML，凡 `entity` 作为某行业的**层成员（`tickers`）**或**已声明命题证人（`witnesses` / `expect_from`）**出现，即返回该行业。
  2. **纯安全公司**（如 `NET, CRWD, PANW, OKTA, TENB`）只命中 `["cybersecurity"]`，`chain_evidence_daily` 仅用 `cybersecurity.yaml` 的 `concept_menu` 抽取一次；**纯硬件公司**（如 `TSM, NVDA, SKHY`）只命中 `["ai_hardware"]`，行为与既有哈希 100% 不变。
  3. **跨链共享证人**（`ANT, MSFT, GOOG`）：文档只采集和准入一次；证据观察器仅在某篇文档/简报涉及安全关键词（或在其季报抽取安全相关段落）时按 `cybersecurity` 菜单补充抽取安全证据行，`evidence_observations` 主键含 `(doc_id, sector, entity, concept, period)`，从物理上杜绝两条链互相覆盖。

### D2 多行业事件成分与临时复审路由

- `agents/information/event_components.py::chain_scope()` 改为加载所有启用行业的层键与成员映射（`L1_app..L8_equipment` 与 `C1_edge_net..C4_vuln_appsec` 命名前缀天然正交、全局唯一）。
- `workflow/material_events.py` 移除硬编码 `SECTOR = "ai_hardware"`，当扫描到“重大”及以上、首发或升级的事件成分时，按被点名的层键反查所属行业 `sector_of_layer(layer_key)`，向 Dispatcher 提交带正确 `{"sector": sector}` 输入的 `layer-review`，并在同一节拍紧接该行业的 `sector-review`（临时复审单次最多下调一档配置评级）。

---

## 3. 网络安全四层控制面与命题矩阵设计（`config/sectors/cybersecurity.yaml`）

严格遵循**“只声明经一阶段实测确认可达的数据维度与真会发声的证人，不写无效空维度”**的铁律：

| 层键 | 标签与核心问题 | 层成员（`tickers`） | 选股排名依据（`name_ranking`） | 核心命题设计（`common` / `risk` / `relative`） |
|---|---|---|---|---|
| **`C1_edge_net`** | **C1 公网边缘与企业网闸层**<br/>公网攻击/Bot 流量膨胀与零信任迁移是否在加速头部网关订单？ | `NET, PANW, FTNT, ZS`<br/>*(注：`PANW` 备注含 CyberArk 并表说明；`ZS` 备注含与 `CRWD` 待交割并购)* | SaaS 截面因子（营收/RPO 增速、毛利/FCF 质量、估值、预期修正）+ `relative` 结构因子 | • **`common` (`edge_zero_trust_demand_acceleration`)**：公网自动化攻击激增与企业网络架构向零信任/边缘网关升级，正在驱动本层 RPO/账单增速快于确认收入（维度：XBRL `RPO`/递延收入动量、大客扩张表述、CISA KEV/安全公报客观攻击背景）。<br/>• **`risk` (`hyperscaler_network_security_bundling_risk`)**：L2 云巨头（`MSFT, GOOG`）通过云原生防火墙与 E5 捆绑挤压独立网关定价权。<br/>• **`relative` (`edge_gateway_consolidation_winner`)**：`NET, PANW, FTNT, ZS` 在大客净留存/大单获取、AI 网关/SASE 新模块采用与自由现金流效率上的相对强弱。 |
| **`C2_runtime_kernel`** | **C2 内核探针与云运行时层**<br/>分钟级 AI 攻防是否正迫使安全预算向统一内核遥测平台集中？ | `CRWD, S` | 同上 | • **`common` (`runtime_platform_consolidation`)**：攻击武器化提速迫使企业淘汰碎片化单点工具，向拥有内核级实时遥测与模块化合同（如 Flex）的平台集中（维度：多模块采用率、ARR/RPO 净增趋势、SEC Item 1.05 重大事故响应需求）。<br/>• **`risk` (`kernel_reliability_and_os_access_risk`)**：内核级故障余波或操作系统厂商（`MSFT`）收紧内核权限导致客户强制双供应商分流。<br/>• **`relative` (`endpoint_cloud_runtime_share_shift`)**：`CRWD vs S` 在净新增 ARR、大客留存与云工作负载运行时份额上的直接对比（`MSFT` 作外部竞争证人）。 |
| **`C3_identity_pam`** | **C3 身份目录与特权保险箱层**<br/>AI Agent 与机器非人类身份治理解锁的增量能否压过人类席位放缓？ | `OKTA, SAIL`<br/>*(证人含 `PANW` 旗下 CyberArk 分部与 `MSFT` Entra)* | 同上 | • **`common` (`machine_and_agent_identity_inflection`)**：企业对非人类身份（API 密钥、服务账号、AI Agent 特权访问）的治理采购正在成为身份层新的增长引擎（维度：机器/Agent 身份新产品披露、RPO 与 NRR 企稳回升）。<br/>• **`risk` (`seat_compression_and_entra_bundling_risk`)**：企业白领裁员压制按人头收费席位，叠加 `MSFT` Entra ID 捆绑压制独立身份商。<br/>• **`relative` (`identity_governance_relative_strength`)**：`OKTA vs SAIL`（及 `PANW` 身份业务证言）在特权/Agent 身份渗透与大客留存上的相对位置。 |
| **`C4_vuln_appsec`**<br/>*(`tradable: false`)* | **C4 漏洞发现与扫描金丝雀层**<br/>（只读观察层）基座模型原生代码推理是否已在实质侵蚀传统漏扫预算？ | `TENB, QLYS, RPD`<br/>*(全部只读，严禁入可交易池)* | 仅输出证据强弱诊断，**不分配任何建议持仓权重** | • **`common` (`legacy_vuln_management_budget_resilience`)**：（故意写成多头待证伪命题）传统漏洞扫描与暴露管理厂商仍能维持稳定的续费率与新客增长（证伪条件：营收/RPO 增速连续掉队且 NRR 下滑）。<br/>• **`risk` (`foundation_model_appsec_displacement_risk`)**：基座模型实验室（`ANTHROPIC, OPENAI, GOOGLE`）推出原生代码审计与自动漏洞修复商用产品，直接替代或压缩独立漏扫与 AppSec 席位预算（证人：`ANTHROPIC, OPENAI, TENB, QLYS, RPD` + `security_product_registry`）。 |

---

## 4. 无子层风控上限（Pooled Sector Cap）下的配置与选股契约

### D3 研究分层与风控预算解耦的精确实现

1. **配置形态**：`config/risk.yaml` 中**只保留 `sector_caps.cybersecurity: {weight_cap: 0.20}`**，不在 `sector_layer_caps` 下设立 `cybersecurity` 子键；`config/sectors/cybersecurity.yaml` 中各层的 `weight_cap` 解析为 `None`，且 `C4_vuln_appsec` 显式声明 `tradable: false`。
2. **`Sector Analyst` 输出语义（保持 `SectorAllocation` schema 向后兼容）**：
   - 行业级给出整体判断与跨层轮动方向（例如：“利润池集中在 C1 边缘与 C2 内核，C4 风险命题承压”）；
   - C1–C4 每层照常输出定性 `allocation`（`超配 / 标配 / 低配 / 清仓`）、`confidence`、风险下调原因 `downgrade_reasons` 以及层内个股截面复合排名（量化因子 60% + 结构因子 40%）；
   - 当某层 `weight_cap is None` 时，`LayerAllocation.budget` 置为 `None`（现有 `agents/sector/review.py` 已原生支持 `None`），标的列表中不再输出机械切割的子层百分比权重，只输出**层内排名、复合得分、相对纯量化排名的分歧与定性 stance**；对 `tradable: false` 的 `C4` 层，所有成员 stance 固定标注为 `只读观察（不可交易）`。
3. **风控与穿透保护**：
   - 风控继续由一阶段的 `sector_total_cap (20%)` 统管 `BUG` 与所有已升级安全个股的合并净经济敞口；
   - 新增硬校验 `non_tradable_layer_blocked`：凡归属于 `tradable: false` 层（`C4_vuln_appsec`）的标的，不仅配置加载器拒绝其进入 `pead.yaml` `targets`，`risk/checks.py` 亦对任何买入/增敞口指令直接判硬违规驳回；
   - 风险日报（`ats risk report`）与 Clerk 日报新增**“网络安全底层穿透视图”**：读取 `etf_constituent_holdings` 最新 `BUG` 权重，将 `直持个股权重 + BUG 持仓权重 × 该成分在 BUG 中占比` 并列展示（如 `NET: 直持 6.0% + BUG 穿透 0.35% = 6.35%`），辅助你与 Chief 在换仓过渡期掌握真实单一公司集中度。

---

## 5. 新行业平滑上线与“从 `BUG` 提纯到个股”的三步切换机制

### D4 影子观察期（`optional_sectors`）→ 正式并入快照 → 个股提纯

1. **防停摆保护（`optional_sectors`）**：`account-allocation-layer` 生产统计曾揭示，上游任一必需分析失败会阻断当天 `chief-daily`。因此 `config/workflow/decision_profiles.yaml` 新增 `optional_sectors: [cybersecurity]` 作为上线前两周的影子档：
   - 影子期内，周六定时跑 `cybersecurity` 的 `layer-review → sector-review`，Chief 快照若读到有效投影则拼入上下文供参考，若某层首次运行缺口只记入 `optional_excluded` 告警、**绝不阻断现有 `ai_hardware` 交易周期**；
   - 连续两周周报、HTML 看板与证据覆盖验收无误后，经用户确认再迁入正式 `sectors`。
2. **个股升级与换仓 SOP（不自动扩交易池，由用户握紧名单开关）**：
   - 系统每周在报告与看板中呈现 C1–C3 谁在领跑、C4 是否恶化；
   - 当你根据连续两季证据认可某 1–3 只控制面冠军（如 `NET`、`CRWD` 或 `PANW`）值得替代 `BUG` 时，只需在 `config/pead.yaml` 将其从 `observe` 移入 `targets` 并提交 `config/pead/<SYM>.yaml`（重点考核新增 ARR / RPO、NRR、大客模块渗透与 FCF 利润率）；
   - 此后 `Chief` 在同一 `20%` 行业总顶内即可合法拟出“卖出部分 `BUG` + 买入胜出龙头”的组合换仓修订，经六层风控（含个股财报前 `Expected Move ≤ 3% NAV` 事件保护）和你的命令行审批后执行。
