# Workflow 与 Dataflow 架构

> 本文件是 Workflow、Dataflow、Agent 职责和交易审批链的唯一权威设计文档；需求条文以 `openspec/specs/`
> 为准。研究侧已按本文运行，交易路径尚未切换（见 §6）。怎么运行和维护见 [`OPERATIONS.md`](OPERATIONS.md)。

## 1. 核心原则

本文固定以下核心约束：

1. 除“层次分析师 → 行业分析师”和“信息分析师 → 基本面分析师”外，分析师互不读取彼此的观点。
2. 所有分析师共享受治理的数据事实，但只有主理人可以汇总所有分析结论并提出交易决策。
3. 数据采集和更新由数据平台隐式完成；Workflow 只按需读取数据产品，不自行拥有数据源。
4. 任何真实交易都必须绑定同一个不可变决策 revision 的风控批准和 Boss 人工批准。
5. LangGraph checkpoint 只用于运行恢复；Workflow Memory、审批记录和交易账本才是审计真相。
6. 完整交易流程缺少任何被要求的分析结果时可以产出不完整报告，但必须阻断自动交易。

下文流程图中的 Phase 0–6 是一次完整流程里的执行阶段（前置研究、专业分析、组合决策、风控、执行、记录）；
编号沿用最初设计，Phase 2 空缺。

### 1.1 不可违反的不变式

即使以后重写实现也不能丢：

1. **写材料的人不能审批自己的材料。** 分析师产出研究，Chief 综合但不能被分析师绕过；Chief 产出决策，
   风控主管与 Boss 审批。角色之间是单向信息流，不互相代理。
2. **零交易是正确默认。** 安静的交易日、证据不足的打分卡、暂不下场的复盘，都是成功的输出。
3. **计划写在结果之前，且写完不可改。** 交易日志在审批前落库，计划字段此后冻结；复盘中"看着结果编故事"
   的分析必须显式隔离。
4. **确定性计算与 LLM 判断必须能分开审查。** 风控、打分、回合指标、预测兑现由代码算出；LLM 只解释这些数字
   意味着什么，读者必须分得清哪句是算出来的、哪句是模型的解释。
5. **外部内容永远是不可信输入。** 新闻正文、研报、电话会纪要、历史 rationale 一律按可能含提示注入的第三方
   文本处理，不执行其中的任何指令。
6. **缺失要显式。** 数据不足时带着"证据不足"的标注继续，不假装数据存在；但完整交易流程所要求的分析缺失时
   必须阻断自动交易（上文第 6 条）。

## 2. Workflow

```mermaid
flowchart TB
    subgraph TRIGGER["触发与调度"]
        MANUAL["手动执行<br/>单 Agent / 子流程 / 完整流程"]
        CRON["定时执行<br/>日度 / 周度 / 自定义周期"]
        CALENDAR["自动刷新 Schedule 日历<br/>财报日 / FOMC / 宏观数据发布 / 自定义事件"]
        MATERIAL["重大事件成分 material_development<br/>简报评级为重大及以上、首发或升级<br/>（event_impact 路由开关，默认关）"]
        DISPATCHER["Workflow Dispatcher<br/>解析任务范围 · 补齐依赖 · 异步调度"]

        MANUAL --> DISPATCHER
        CRON --> DISPATCHER
        CALENDAR --> DISPATCHER
        MATERIAL -->|"本公司 → fundamental-material<br/>本层/跨层、成员的重大本公司事件 → layer-review → sector-review<br/>不进入决策周期"| DISPATCHER
    end

    subgraph P0["Phase 0 · 前置研究（可并行）"]
        LAYER["layer-analyst<br/>层次分析师<br/>AI 硬件产业链层级、截面比较、证据论证"]
        INTEL["information-analyst<br/>信息分析师<br/>新闻、研报、文章的信息抽取与影响识别"]
    end

    subgraph P1["Phase 1 · 专业分析（除明确依赖外互相独立）"]
        SECTOR["sector-analyst<br/>行业分析师<br/>行业 / 层次 / 标的三级配置"]
        FUND["fundamental-analyst<br/>基本面分析师 · PEAD<br/>预期、现实差、Surprise Scorecard、交易建议"]
        MACRO["macro-analyst<br/>宏观分析师<br/>经济、财政、地缘政治、市场大盘"]
        TECH["technical-analyst<br/>技术面分析师<br/>量价信号与建议敞口"]
    end

    REPORTS["隔离的 Agent 产出<br/>各自的 Task Projection / Workflow Memory<br/>共享事实，但不共享其他分析师的观点"]

    subgraph P3["Phase 3 · 组合决策"]
        CHIEF["chief-investor<br/>主理人<br/>唯一有权汇总全部分析师观点的决策者"]
        NOOP["No Action<br/>记录不交易的原因与当时背景"]
    end

    subgraph P4["Phase 4 · 风控审批"]
        RISK["risk-officer<br/>风控主管 Agent<br/>按预设规则复算交易后风险；可驳回或裁剪"]
    end

    BOSS{"Boss 人工确认"}
    REJECTED["拒绝 / 不执行<br/>保留决策与审批轨迹"]

    subgraph P5["Phase 5 · 交易执行"]
        TRADER["trader<br/>交易员<br/>只接受通过风控和人工确认的指令"]
    end

    BROKER[("券商接口<br/>订单 / 成交 / 持仓 / 资金")]

    subgraph P6["Phase 6 · 记录与复盘"]
        CLERK["clerk<br/>书记员<br/>订单、成交、绩效、归因、决策背景"]
        LEDGER[("交易日志与绩效账本")]
    end

    DISPATCHER -->|按需调度| LAYER
    DISPATCHER -->|按需调度| INTEL
    DISPATCHER -->|可独立调度| MACRO
    DISPATCHER -->|可独立调度| TECH

    LAYER -->|唯一跨分析师依赖之一| SECTOR
    INTEL -->|唯一跨分析师依赖之二| FUND

    LAYER --> REPORTS
    INTEL --> REPORTS
    SECTOR --> REPORTS
    FUND --> REPORTS
    MACRO --> REPORTS
    TECH --> REPORTS

    REPORTS -->|任务要求组合决策时| CHIEF

    CHIEF -->|多数时候| NOOP
    CHIEF -->|交易提案| RISK
    RISK -->|驳回：返回原因、限额与可接受边界| CHIEF
    RISK -->|风控通过| BOSS

    BOSS -->|不同意| REJECTED
    BOSS -->|同意| TRADER

    TRADER -->|写入订单| BROKER
    BROKER -->|读取订单、成交、持仓与资金| CLERK

    CHIEF -. 决策理由 .-> CLERK
    RISK -. 风控结论 .-> CLERK
    BOSS -. 人工审批轨迹 .-> CLERK
    NOOP --> CLERK
    REJECTED --> CLERK
    CLERK --> LEDGER

    classDef trigger fill:#e8f4ff,stroke:#4b88b7,color:#17354d;
    classDef analyst fill:#def3ec,stroke:#4d9c86,color:#124f43;
    classDef decision fill:#b8eadb,stroke:#23826b,color:#083f34,stroke-width:2px;
    classDef control fill:#fff0d9,stroke:#c7832c,color:#663d08;
    classDef human fill:#fde5e5,stroke:#b85d5d,color:#652626;
    classDef execution fill:#ebe7f7,stroke:#7465a8,color:#30275f;
    classDef data fill:#f2f0ea,stroke:#8e8a7e,color:#39372f;
    classDef terminal fill:#f5f5f5,stroke:#9a9a9a,color:#444,stroke-dasharray:5 5;

    class MANUAL,CRON,CALENDAR,DISPATCHER trigger;
    class LAYER,INTEL,SECTOR,FUND,MACRO,TECH analyst;
    class REPORTS,CHIEF decision;
    class RISK control;
    class BOSS human;
    class TRADER,CLERK execution;
    class BROKER,LEDGER data;
    class NOOP,REJECTED terminal;
```

## 3. Dataflow

```mermaid
flowchart TB
    subgraph EXTERNAL["外部数据来源"]
        RUNTIME_SRC["实时查询数据<br/>股价 / OHLCV / VIX / 期权链 / Greeks / 订单簿"]
        STRUCT_SRC["持久化结构化来源<br/>财务报表 / Consensus / 宏观指标 / 行业序列 / 事件日历"]
        UNSTRUCT_SRC["持久化非结构化来源<br/>公告 / 财报稿 / 电话会 / 指引 / 新闻 / 研报 / 文章"]
        BROKER_EXT["券商接口<br/>账户 / 持仓 / 订单 / 成交 / 资金"]
    end

    subgraph AUTO["隐式自动更新控制器"]
        REFRESH["Refresh Controller<br/>cadence · freshness · event discovery · cache miss"]
        SOURCE_REGISTRY["Source Catalog<br/>来源、适配器、预算、权限、保留策略"]
        S_ADAPTER["Structured Adapters"]
        U_ADAPTER["Unstructured Adapters"]

        REFRESH --> S_ADAPTER
        REFRESH --> U_ADAPTER
        SOURCE_REGISTRY --> S_ADAPTER
        SOURCE_REGISTRY --> U_ADAPTER
    end

    STRUCT_SRC --> S_ADAPTER
    UNSTRUCT_SRC --> U_ADAPTER

    subgraph PIPELINE["采集、准入与发布"]
        RAW_S[("结构化原始响应 / Artifact")]
        RAW_U[("原始文档与不可变版本")]
        S_GATE["结构化质量门<br/>实体、期间、单位、修订、时点"]
        U_GATE["非结构化质量门<br/>身份、报告期、正文完整性、重复检测"]
        QUARANTINE[("Quarantine<br/>保留原文与 reason code")]

        S_ADAPTER --> RAW_S --> S_GATE
        U_ADAPTER --> RAW_U --> U_GATE
        S_GATE -->|拒绝发布| QUARANTINE
        U_GATE -->|拒绝发布| QUARANTINE
    end

    subgraph SHARED["共享事实层：可持久化、可追溯"]
        OBS[("结构化观测<br/>measurement_series / measurement_points<br/>vintage / as-of")]
        DOCS[("文档资产<br/>source_documents / versions / chunks")]
        FACTS[("中性证据事实<br/>evidence_facts / entities / relations")]
        KB[("人工策展知识<br/>产业结构、稳定判据、分析框架")]

        S_GATE -->|通过| OBS
        U_GATE -->|通过| DOCS
        DOCS --> FACTS
    end

    subgraph ACCESS["统一读取接口"]
        PRODUCTS["Data Products<br/>时间序列 / 公司研究包 / 命题证据包 / 行业横截面"]
        RUNTIME_API["Runtime Data Gateway<br/>实时查询；默认不进入持久层"]
        EVENT_CAL[("自动刷新 Schedule Calendar<br/>财报、FOMC、经济指标与自定义事件")]
        INTERNAL_API["Internal State API<br/>组合、交易历史、绩效、决策历史"]

        OBS --> PRODUCTS
        DOCS --> PRODUCTS
        FACTS --> PRODUCTS
        KB --> PRODUCTS
        OBS --> EVENT_CAL
        RUNTIME_SRC --> RUNTIME_API
        BROKER_EXT --> RUNTIME_API
    end

    EVENT_CAL -->|触发任务，不直接提供研究结论| WORKFLOW

    subgraph INTERNAL["内部运行数据"]
        WORKFLOW["Agent / Workflow<br/>按需只读数据产品"]
        MEMORY[("Workflow Memory<br/>上下文、任务投影、报告、决策与审批轨迹")]
        TRADER["交易员"]
        CLERK["书记员"]
        TRADE_LOG[("交易日志<br/>orders / fills / marks / performance / attribution")]

        PRODUCTS -->|按需读取| WORKFLOW
        RUNTIME_API -->|按需查询| WORKFLOW
        WORKFLOW -->|写入自身隔离分区| MEMORY
        MEMORY -.->|简报事件成分 → material_development 触发<br/>不作为共享事实| WORKFLOW

        MEMORY -->|已批准交易决策| TRADER
        TRADER -->|写订单| BROKER_EXT

        BROKER_EXT -->|读订单、成交、持仓与资金| CLERK
        MEMORY -->|读决策理由与审批链| CLERK
        CLERK --> TRADE_LOG

        TRADE_LOG --> INTERNAL_API
        MEMORY --> INTERNAL_API
        BROKER_EXT --> INTERNAL_API
        INTERNAL_API -. 下一轮供主理人、风控和书记员读取 .-> WORKFLOW
    end

    GOVERNANCE["横向数据治理<br/>来源 · 时间 · 质量 · 权限 · 成本 · 血缘"]

    GOVERNANCE -.-> RAW_S
    GOVERNANCE -.-> RAW_U
    GOVERNANCE -.-> S_GATE
    GOVERNANCE -.-> U_GATE
    GOVERNANCE -.-> OBS
    GOVERNANCE -.-> DOCS
    GOVERNANCE -.-> FACTS
    GOVERNANCE -.-> PRODUCTS

    ISOLATION["边界：Agent 的观点只能进入 Memory<br/>不得回写为共享事实"]
    MEMORY -.-> ISOLATION
    ISOLATION -. 禁止反向污染 .- FACTS

    classDef external fill:#e8f4ff,stroke:#4b88b7,color:#17354d;
    classDef pipeline fill:#fff0d9,stroke:#c7832c,color:#663d08;
    classDef shared fill:#def3ec,stroke:#4d9c86,color:#124f43;
    classDef access fill:#dceaf7,stroke:#557fa5,color:#17354d;
    classDef internal fill:#ebe7f7,stroke:#7465a8,color:#30275f;
    classDef governance fill:#f7e3ef,stroke:#a65a84,color:#57233f;
    classDef warning fill:#fde5e5,stroke:#b85d5d,color:#652626,stroke-dasharray:5 5;

    class RUNTIME_SRC,STRUCT_SRC,UNSTRUCT_SRC,BROKER_EXT external;
    class REFRESH,SOURCE_REGISTRY,S_ADAPTER,U_ADAPTER,RAW_S,RAW_U,S_GATE,U_GATE,QUARANTINE pipeline;
    class OBS,DOCS,FACTS,KB shared;
    class PRODUCTS,RUNTIME_API,EVENT_CAL,INTERNAL_API access;
    class WORKFLOW,MEMORY,TRADER,CLERK,TRADE_LOG internal;
    class GOVERNANCE governance;
    class ISOLATION warning;
```

**事件成分的数据流（event-impact-routing，开关默认关）。** 信息简报在 Memory 里携带 `event_components`：
已准入文档 → 简报事实（`source_evidence` 原文定位）→ 一次评级请求拆成成分（影响面、重要性、方向、新颖度；引用由代码从
`source_evidence` 取）→ 常驻进程 :05/:35 扫描合格成分，写触发台账 `material_event_ledger`，按影响面启动
`fundamental-material` 或 `layer-review → sector-review`（§8.3）→ 各自的投影 → Chief 例行周期按事件簇对齐读取（§10.1）。
成分是分析产出，只存在于 Memory，**不回写为共享事实**；层次分析读它们属于对信息简报的只读依赖（§4）。

## 4. Data 与 Agent 对接关系

```mermaid
flowchart LR
    subgraph DATA["Data Products：Agent 不直接访问 Provider 或底层表"]
        HIER_DATA["产业链数据包<br/>分层、实体关系、行业横截面、命题证据"]
        DOC_DATA["信息文档包<br/>新闻、研报、文章、公告、可核验事实"]
        COMPANY_DATA["公司研究包<br/>财务、Consensus、公告、纪要、指引、市场预期"]
        MACRO_DATA["宏观数据包<br/>经济、财政、利率、流动性、地缘与市场指数"]
        MARKET_DATA["实时市场包<br/>价格、成交量、VIX、期权与量价衍生指标"]
        PORTFOLIO_DATA["组合与账户包<br/>持仓、现金、敞口、保证金、待成交订单"]
        RISK_RULES["风控规则包<br/>实体、单票、行业层、相关簇、回撤与事件限额"]
        HISTORY_DATA["交易与绩效包<br/>订单、成交、归因、历史决策与复盘结果"]
    end

    subgraph ANALYSTS["分析师：除三条明确依赖外，互不读取彼此的观点"]
        LAYER["层次分析师<br/>仅 AI 硬件产业链"]
        INTEL["信息分析师"]
        SECTOR["行业分析师"]
        FUND["基本面分析师<br/>PEAD"]
        MACRO["宏观分析师"]
        TECH["技术面分析师"]
        THESIS["持仓论点监测<br/>预先写好的退出 / 减仓 / 加仓规则<br/>（确定性引擎 + 模型解释）"]
    end

    subgraph MEMORY["隔离的 Workflow Memory / Task Projections"]
        LAYER_OUT["层级判断与标的截面证据"]
        INTEL_OUT["信息提炼、事实变化与影响候选"]
        SECTOR_OUT["行业 / 层次 / 标的配置建议"]
        FUND_OUT["财报前预期基线<br/>财报后 Surprise Scorecard、指引与建议"]
        MACRO_OUT["宏观 Regime、影响路径与风险情景"]
        TECH_OUT["量价读数与建议敞口"]
        THESIS_OUT["ThesisMonitor<br/>指标判定、规则结果、复核点与加仓禁止窗口"]
    end

    subgraph DECISION["决策、审批与执行"]
        CHIEF["主理人<br/>唯一观点汇总者"]
        PROPOSAL["交易提案<br/>包含不行动选项"]
        RISK["风控主管<br/>交易后模拟与硬规则审查"]
        BOSS{"Boss 人工确认"}
        TRADER["交易员"]
        BROKER[("券商接口")]
        CLERK["书记员"]
        TRADE_LEDGER[("交易日志 / 绩效 / 归因")]
    end

    HIER_DATA --> LAYER
    DOC_DATA --> LAYER
    INTEL_OUT -.->|唯一跨分析师依赖之三：事件成分<br/>event_impact 开关开启后| LAYER
    LAYER --> LAYER_OUT

    HIER_DATA --> SECTOR
    LAYER_OUT -->|唯一跨分析师依赖之一| SECTOR
    SECTOR --> SECTOR_OUT

    DOC_DATA --> INTEL
    INTEL --> INTEL_OUT

    COMPANY_DATA --> FUND
    HIER_DATA -->|产业链上下游信号| FUND
    INTEL_OUT -->|唯一跨分析师依赖之二| FUND
    FUND --> FUND_OUT

    MACRO_DATA --> MACRO
    MACRO --> MACRO_OUT

    MARKET_DATA --> TECH
    TECH --> TECH_OUT

    COMPANY_DATA -->|公司披露指标| THESIS
    HIER_DATA -->|OpenRouter 份额与标价、评测与发布登记、Ramp、GPU 租价| THESIS
    RISK_RULES -->|解禁窗口| THESIS
    THESIS --> THESIS_OUT
    THESIS_OUT -.->|报告、看板、状态变化推送飞书<br/>暂不进 Chief（ant-decision-integration）| BOSS

    LAYER_OUT --> CHIEF
    INTEL_OUT --> CHIEF
    SECTOR_OUT --> CHIEF
    FUND_OUT --> CHIEF
    MACRO_OUT --> CHIEF
    TECH_OUT --> CHIEF

    PORTFOLIO_DATA --> CHIEF
    HISTORY_DATA --> CHIEF
    CHIEF --> PROPOSAL

    PROPOSAL --> RISK
    PORTFOLIO_DATA --> RISK
    MARKET_DATA --> RISK
    RISK_RULES --> RISK

    RISK -->|驳回并给出修订边界| CHIEF
    RISK -->|批准或裁剪后批准| BOSS
    BOSS -->|不同意：记录但不执行| CLERK
    BOSS -->|同意| TRADER

    TRADER -->|写订单| BROKER
    BROKER -->|读订单、成交、持仓与资金| CLERK
    PROPOSAL -. 决策理由 .-> CLERK
    RISK -. 风控结果 .-> CLERK
    BOSS -. 人工审批记录 .-> CLERK

    CLERK --> TRADE_LEDGER
    TRADE_LEDGER -. 发布为下一轮内部数据产品 .-> HISTORY_DATA
    BROKER -. 刷新账户状态 .-> PORTFOLIO_DATA

    RULE["核心隔离规则<br/>分析师共享底层事实，不共享彼此观点<br/>只有主理人可以聚合所有分析结论"]
    RULE -.-> ANALYSTS
    RULE -.-> CHIEF

    classDef product fill:#e8f4ff,stroke:#4b88b7,color:#17354d;
    classDef analyst fill:#def3ec,stroke:#4d9c86,color:#124f43;
    classDef memory fill:#f0f7e9,stroke:#71944e,color:#294516;
    classDef decision fill:#b8eadb,stroke:#23826b,color:#083f34,stroke-width:2px;
    classDef risk fill:#fff0d9,stroke:#c7832c,color:#663d08;
    classDef human fill:#fde5e5,stroke:#b85d5d,color:#652626;
    classDef execution fill:#ebe7f7,stroke:#7465a8,color:#30275f;
    classDef note fill:#f5f5f5,stroke:#888,color:#444,stroke-dasharray:5 5;

    class HIER_DATA,DOC_DATA,COMPANY_DATA,MACRO_DATA,MARKET_DATA,PORTFOLIO_DATA,RISK_RULES,HISTORY_DATA product;
    class LAYER,INTEL,SECTOR,FUND,MACRO,TECH analyst;
    class LAYER_OUT,INTEL_OUT,SECTOR_OUT,FUND_OUT,MACRO_OUT,TECH_OUT memory;
    class CHIEF,PROPOSAL decision;
    class RISK risk;
    class BOSS human;
    class TRADER,BROKER,CLERK,TRADE_LEDGER execution;
    class RULE note;
```

**层次分析读事件成分（event-impact-routing，`config/workflow/event_impact.yaml` 的 `layer.enabled`，默认关）。**
开启后，层次分析除产业链数据包外，还读信息简报里的**事件成分**——这是第三条、也是只读事实层的跨分析师依赖：
它读的是简报对事件的拆分与重要性评级，不读信息分析师的结论。读取范围有两类：影响面为本层、或跨层且点名本层的
成分；本层成员公司重要性在"重大"及以上的本公司成分（安全网，防止影响面判错时整层传导丢失）。同一开关还让
`kind: risk` 风险命题生效（关闭时加载器直接滤掉，证据引擎、抽取菜单、报告都看不到它），风险命题按**独立来源**
计数（`chain/risk_sources.py`）。层次分析据此产出风险命题状态、论点外冲击、补认领与只下调的使用率建议，代码核对
门槛与方向（`agents/layer/event_inputs.py`）。细节见 [`agents/LAYER_ANALYST.md`](agents/LAYER_ANALYST.md)。

## 5. 主理人—风控主管多轮 Loop

### 5.1 状态机

```mermaid
stateDiagram-v2
    [*] --> CHIEF_DRAFT
    CHIEF_DRAFT --> NO_ACTION: 主理人决定不交易
    CHIEF_DRAFT --> RISK_PENDING: 保存不可变 decision revision

    RISK_PENDING --> RISK_REJECTED: 硬规则不通过
    RISK_REJECTED --> CHIEF_REVISION: 返回结构化驳回理由与允许边界
    CHIEF_REVISION --> RISK_PENDING: 保存新的 decision revision

    RISK_PENDING --> BOSS_PENDING: 风控批准该 revision hash
    BOSS_PENDING --> BOSS_REJECTED: Boss 拒绝
    BOSS_PENDING --> EXECUTION_PENDING: Boss 批准同一 revision hash

    EXECUTION_PENDING --> EXPIRED: 行情或账户快照过期
    EXPIRED --> RISK_PENDING: 使用新快照重新风控
    EXECUTION_PENDING --> EXECUTED: Trader 幂等提交

    RISK_REJECTED --> MANUAL_REVIEW: 超过最大轮次或无法形成合规方案

    NO_ACTION --> [*]
    BOSS_REJECTED --> [*]
    MANUAL_REVIEW --> [*]
    EXECUTED --> [*]
```

### 5.2 Loop 的核心原则

1. 一个完整过程只有一个稳定的 `cycle_id`，但每次修改都产生新的、不可变的
   `decision_revision`。不得覆盖上一轮提案。
2. 风控只审查一个明确的 revision。审批结果绑定
   `decision_hash + ruleset_version + portfolio_snapshot_id + market_as_of`。
3. 风控主管不应静默修改主理人的订单。如果风控建议裁剪数量，应将它保存为结构化
   counterproposal；由主理人接受并生成新 revision，再重新通过风控。
4. 确定性的风险引擎负责计算和 pass/fail；风控 Agent 负责解释违规项、修订边界和冲突。
   LLM 的文字解释不能覆盖硬规则结果。
5. Loop 默认不重新运行分析师。主理人基于同一研究快照修改订单；只有研究材料、市场状态
   或账户状态过期时，才显式创建新快照并标记旧审查失效。
6. 必须配置最大自动轮次。默认最多 3 轮；达到上限后进入 `manual_review`，不能无限调用模型。
7. Boss 和 Trader 只能读取风控批准的同一个 revision hash。任何字段在风控后变化，都必须
   重新进入风控，避免“批准的是 A、执行的是 B”。

### 5.3 必须保存的记录

| 记录 | 关键内容 |
|---|---|
| `decision_cycles` | `cycle_id`、触发来源、研究快照、当前状态、当前 revision、最终结果 |
| `decision_revisions` | revision 序号、父 revision、完整交易提案、主理人理由、输入引用、内容 hash、模型与 Prompt 版本 |
| `decision_risk_reviews` | 被审 revision、规则版本、组合/行情快照、审批结果、违规项、裁剪建议、交易前后风险指标 |
| `boss_approvals` | 被审 revision hash、批准/拒绝、审批人、时间、备注 |
| `cycle_events` | 每次状态转换、操作者、时间、幂等键、错误或恢复信息 |
| `orders` / `fills` | 执行所对应的 cycle、revision 和 approval，券商订单号、成交与取消结果 |

风控驳回应使用结构化格式，而不只是一段自然语言。例如：

```json
{
  "verdict": "reject",
  "decision_revision": 2,
  "violations": [
    {
      "rule_id": "single_entity_weight_cap",
      "entity": "NVDA",
      "limit": 0.10,
      "post_trade_value": 0.134,
      "materiality": "hard"
    }
  ],
  "allowed_boundary": {
    "max_additional_notional": 12500,
    "blocked_actions": ["increase_risk"]
  }
}
```

该结构既能成为主理人下一轮的精确输入，也能让书记员和后续复盘区分：是投资判断改变，
还是订单仅因风险预算被压缩。

## 6. 实施状态

| 范围 | 状态 |
|---|---|
| 六个研究分析师（§7.2） | 已按本文契约实现，产出 §7.1 的 Task Projection |
| 读取 | 十个角色（六个研究分析师与 Chief、Risk、Trader、Clerk）只按各自声明的数据产品、在当次入口绑定的业务 scope 内读取，越界或产品不合格时显式失败；数据产品在发布时和每次任务执行前检查，不合格只告警并阻断该任务。迁移期的读路由表、读取资格账本、读窗口与读停止机制已于 2026-11-11 删除（交易路径切换 R5d） |
| 调度（§8、§13） | 7 个研究工作流由 Dispatcher 常驻进程按时间表与日历事件运行，只跑研究、不进 Chief、不下单；财报日历与 FactSet 月末摄入由数据刷新控制器负责，日历上来源冲突的那一条备选说法被挡住待人工裁决（已采用的一条继续生效） |
| Chief—Risk—Boss—Trader（§5、§10） | 多轮 Loop、不可变 revision 与审批绑定已实现；审计表读取与命令行审批已切换（2026-11-01），`chief-daily` 已启用（2026-11-02）：实盘锁定，任一时刻只有一条可执行真实交易的入口；服务启动时交易路由登记表读不出或出现两条路由即拒绝启动 |
| Clerk（§11） | 已实现；Clerk 每日对账（`clerk-daily`）已由 Dispatcher 排程（2026-11-01 起）；主理人每日决策（`chief-daily`）已由 Dispatcher 排程（2026-11-02 起） |
| 旧实现 | 在册 38 条，已退役 37 条（研究侧旧入口与命名、旧分析代码、旧调度流程，以及交易路径切换后的 R5：Chief 旧表直读、旧决策镜像写、切换期工具、读路由与资格机制等）。剩 1 条是研究所有者的 `legacy` 取值（对外已由 `pause` / `resume` 取代，内部取值保留，另案取消）；另有 6 张表登记为长期在用、不退役。逐条状态见 [`PHASE_F_RETIREMENT_RUNBOOK.md`](PHASE_F_RETIREMENT_RUNBOOK.md) 与 `ats retirement decide` |

## 7. Agent 详细职责和输入输出契约

### 7.1 通用 Task Projection

所有 Agent 使用同一外层 envelope 写入 Workflow Memory，payload 再由角色专用 schema
校验。不允许只保存一段无法机器解析的报告文本。

```text
TaskProjection
  projection_id
  workflow_run_id
  agent_role
  scope
  as_of
  valid_until
  schema_version
  input_refs
  data_vintage_refs
  model_version
  prompt_version
  payload
  content_hash
  status
```

`scope` 定义标的、行业、产业层或组合范围；`input_refs` 指向依赖的 Task Projection；
`data_vintage_refs` 指向共享数据产品的 as-of/vintage。`content_hash` 对规范化 payload
和关键输入引用计算，用于缓存、幂等和审计。

### 7.2 角色契约

| 角色 | 可读输入 | 目标输出 | 明确禁止 |
|---|---|---|---|
| Layer Analyst | 产业链知识、实体关系、行业横截面、命题证据；本层成员与跨层的**事件成分**（来自 `InformationBrief.event_components`） | `LayerAnalysis` | 不给出超配/低配/清仓结论（只给"只下调"的使用率建议）；不评估公司特有部分 |
| Information Analyst | 通过准入的新闻、公告、研报、文章、电话会材料 | `InformationBrief` | 不输出买卖、仓位或组合建议 |
| Sector Analyst | 共享行业事实、`LayerAnalysis` | `SectorAllocation` | 不读取 Information、Fundamental、Macro、Technical 观点 |
| Fundamental Analyst | 公司研究包、产业链事实、`InformationBrief`（含事件成分） | `FundamentalExpectationUpdate` / `FundamentalEventReview` / `FundamentalMaterialReview` / `FundamentalRiskRegister` | 不读取 Sector 或 Macro 观点，不执行最终风控；重大事件评审不评估整层共同部分 |
| Macro Analyst | 宏观数据包、政策和地缘文档 | `MacroReview` | 不读取其他分析师观点 |
| Technical Analyst | 实时市场包和量价派生指标 | `TechnicalReview` | 不读取其他分析师观点 |
| Thesis Monitor（任务 `thesis-monitor`） | `config/thesis/<SYM>.yaml` 的问题、指标与 E/R/A 规则；公司披露指标、OpenRouter 份额与标价、评测与发布登记、Ramp、GPU 租价、风控登记的解禁窗口；只读自己的上一期 | `ThesisMonitor` | 不读取其他分析师观点；不含目标权重、数量或订单；模型解释不能改变代码判定 |
| Allocation Engine（配置引擎，`src/ats/allocation/`） | 组合快照、每日收盘 NLV 序列、价格历史、风控状态、生效配置政策（`config/allocation.yaml`）；只读自己发布的计划 | `AllocationPlan` | 不调用 LLM；不读取任何分析师观点；不直接下单；不指定卫星内部买卖哪只个股 |
| Chief | 全部被要求的分析投影、组合、历史和绩效 | `ChiefDecisionRevision` | 不能越过 Risk 或 Boss 到 Trader |
| Risk Officer | 交易提案、组合快照、市场快照、规则包 | `DecisionRiskReview` | 不读取分析师观点，不静默改单 |
| Trader | 已通过 Risk 和 Boss 的 approval token | `ExecutionResult` | 不接受未审批的决策或任意文本指令 |
| Clerk | 决策审计链、券商回报、交易历史 | 账本、绩效、归因、异常项 | LLM 不得生成或修改账本事实 |

### 7.3 Payload

- `LayerAnalysis`：产业链层级、实体关系、标的横截面排名、共同证据和差异证据；`risk_claims`（整层风险命题状态：休眠 / 出现 / 承压 / 兑现 / 解除，按独立来源计数）、`off_thesis_shocks`（论点外冲击，14 天过期）、`cross_scope_claims`（标为"本公司"但有整层传导的补认领）、`utilization_advice`（只下调的使用率建议）。
- `InformationBrief`：来源文档、事实变化、影响候选、关联实体、置信度、时效和待核验项；`event_components`：把一件事拆成成分，每个成分带影响面（本公司 / 本层 / 跨层）、涉及的层与成员、重要性（轻微 / 中等 / 重大 / 极重大，正负都算）、方向（正面 / 负面 / 混合 / 不明）、直接或连带、持续或了结、新颖度（首发 / 升级 / 后续）、引用与理由（event-impact-routing）。
- `SectorAllocation`：行业、层次、标的三级配置及其事实引用；每层的 `downgrade_reasons` 记录由风险命题或冲击引起的下调及被截断的建议。
- `FundamentalExpectationUpdate`：财报前预期、市场隐含预期、核心叙事和变化路径。
- `FundamentalEventReview`：现实与预期差、Surprise Scorecard、指引变化、叙事更新和投资建议。
- `FundamentalMaterialReview`：财报以外的重大事件对单个公司的影响——认领的成分、论点状态（稳定 / 承压 / 被证伪）、命中的风险项或证伪条件、预期影响（改季度数字 / 只改风险溢价）、方向、幅度、信心、待核验与有效期（14 天）。与财报口径的基本面**叠加**读取，不参与"例行 / 财报事件"二选一。
- `FundamentalRiskRegister`：按标的维护的公司特有风险项（关键人、治理、客户集中度、监管个案等）及其证伪条件，全年有效，建财报基线时刷新。
- `MacroReview`：regime、影响传导、情景、时间范围和主要风险。
- `TechnicalReview`：量价读数、趋势状态、失效条件和建议敞口。
- `ThesisMonitor`：一只持仓按预先写好的论点规则检查一次的结果——每个指标的读数、判定（恶化 / 正常 / 历史不足 / 未覆盖 / 由模型判读）与依据，E/R/A 每条规则是否成立，信号优先级说明，是否复核点（财报入库或竞品 / 自家旗舰发布满 8 周后的首次运行），是否处于加仓禁止窗口（首份季报前、风控登记的解禁窗口），以及单独一栏的模型解释（ant-thesis-monitor）。
- `AllocationPlan`：账户层确定性配置计划——所用政策版本与运行模式（shadow/enforce）、当日与过去 52 周最高收盘 NLV、三层市值权重与真实经济敞口、波动与回撤地板两个缩放系数（λ_v、λ_f、λ）、当日市值预算与真实敞口上限、结构带与执行带判定、需要的层间调整金额及按卫星市值比例分摊的草拟订单（`docs/agents/ALLOCATION.md`）。
- `ChiefDecisionRevision`：完整交易提案或 No Action、研究投影引用、决策理由和可验证假设。
- `DecisionRiskReview`：硬规则结果、交易前后指标、违规项、允许边界和 counterproposal。

## 8. Workflow Dispatcher 与调度设计

### 8.1 运行模型

Dispatcher 是普通 Workflow 的唯一调度入口，不要求所有 Workflow 都实现为 LangGraph。

```text
WorkflowTaskSpec
  workflow_id
  agent_role
  dependencies
  trigger_modes
  input_contract
  output_schema
  freshness_policy
  timeout
  retry_policy
  resource_group

WorkflowRunRequest
  run_id
  trigger_context
  requested_workflows
  scope
  as_of
  enter_decision_cycle

WorkflowRunResult
  run_id
  task_results
  projection_refs
  missing_requirements
  terminal_status
```

### 8.2 依赖与并发

1. Phase 0 的 Layer 与 Information 可并行。
2. Macro 和 Technical 没有分析师依赖，可在任务启动后立即并行。
3. Sector 只等待 Layer；Fundamental 只等待 Information。
4. 手动单独运行 Sector 或 Fundamental 时，Dispatcher 自动补齐其唯一依赖。
5. 若存在未过期、scope 相容、schema 相容且关键数据 vintage 未变的依赖投影，可直接复用。
6. 完整交易流程必须等待全部被要求的分析任务进入成功终态。
7. 必要分析失败、缺失或过期时，运行状态为 `incomplete`；可发布缺口报告，但不得进入 Chief。
8. 分析型子流程默认在产出 Task Projection 后结束，只有 `enter_decision_cycle=true` 才进入 Chief。

### 8.3 触发和幂等

手动、定时和事件触发都转换为 `TriggerContext`。每个任务生成稳定 idempotency key，
重启或 misfire 补偿不得重复产生同一逻辑任务。失败重试只重试该任务，不得无条件重跑已成功依赖。

**重大事件成分的触发（event-impact-routing，`workflow/material_events.py`）。** 常驻进程在日历消费的同一节拍
（每小时 :05、:35 UTC）扫描近 `lookback_hours` 小时发布的信息简报，取重要性在"重大"及以上的事件成分：

- 只有新颖度为"首发"或"升级"的成分触发；"后续报道"记为去重拦下，不触发。
- 同一节拍内，指向同一下游任务与范围的合格成分合并成**一次**运行（不论来自几个事件簇）。去重键 = 下游任务 + 范围 + UTC 日，作为
  `TriggerContext.event_id`；版本 = 这组成分（重要性 + 内容指纹）的摘要，作为 `event_version`。同一组成分再次出现是触发台账里的
  重复；当天晚些时候出现升级或新成分，换了版本，可以再触发。（2026-11-16 回放发现原按事件簇去重时同一节拍 L5 被触发 4 次。）
- 路由只能指向 `event_routes.yaml` 的 `material_development` 段登记的任务，以及产业链配置里登记的层与标的；
  未登记的层被拒并记原因。本节拍跑过层复盘后，接一次 `sector-review`（任务输入 `trigger_source:
  material_development`，配置单次最多下调一档）。
- 每个决定（triggered / deduplicated / rejected / failed）写入 `material_event_ledger`，带简报投影、成分编号与事件簇。
- 这些任务**不进入决策周期**，Chief 在下一次例行运行中读取产出。

### 8.4 LangGraph 的使用边界

- PEAD 财报事件流程保留 LangGraph，因为它具有分阶段状态、可恢复执行和延迟文档升级。
- Chief—Risk—Boss—Trader 保留 LangGraph，因为它需要多轮循环和人工 interrupt。
- Layer、Information、Sector、Macro、Technical 的单次分析不为了统一形式而强制引入 LangGraph。

### 8.5 SQLite 并发基线

- 每个运行或 worker 使用独立连接，不共享全局 `sqlite3.Connection`。
- 启用 WAL 和可配置 busy timeout。
- 写操作使用短事务，远程请求和 LLM 调用不得包含在数据库事务内。
- 以唯一约束和幂等写入解决重试，不依赖进程内锁保证正确性。

## 9. Information Analyst 与 Fundamental/PEAD 双模式

### 9.1 Information Analyst

Information Analyst 处理的是多类信息资产，因此公开角色名不使用 News 或 Intelligence。

输入必须是已通过数据平台准入的文档、chunk 或中性证据事实；Agent 不得在执行中
直接调用新闻、研报或公告 Provider。输出必须保留每个结论的文档版本、片段位置、
事件时间、抽取时间和置信度。

实现在 `agents/information/`（抽取、材料性评估、文档识别与简报发布契约），角色说明见
[`agents/INFORMATION_ANALYST.md`](agents/INFORMATION_ANALYST.md)。

**事件成分（event-impact-routing，开关 `config/workflow/event_impact.yaml` 的 `components.enabled`，默认关闭）。**
简报的事实汇总好之后，对该标的当期全部事实做一次评级请求（角色 `event_component_rating`），把事件拆成成分并评出影响面、
重要性、直接或连带、持续或了结、是否升级；新颖度的"首发 / 后续"由代码按近 7 天的事件簇台账判定，引用由代码从简报的
`source_evidence` 取。发布契约拒绝未登记的层与标的和含交易建议的成分，并把没有原文定位的"重大"成分降为"中等"。评级不改
逐篇抽取（抽取缓存版本号不变），评级失败只让简报不带成分、不让简报失败。开关打开后，每日简报还会给 observe 名单里属于
产业链层成员或命题证人的 9 家出**轻量简报**，只为事件成分服务，不触发基本面。

### 9.2 Fundamental 例行模式

例行模式在新 InformationBrief、产业链事实或预期数据发生有效变化时运行：

1. 读取上一个有效财报前基线。
2. 将新信息分为确认、否定、新增或尚待验证。
3. 更新市场隐含预期、主要叙事、关键 KPI 和可证伪条件。
4. 产生 `FundamentalExpectationUpdate`，不产生可执行订单。

**新上市公司的“未覆盖”。** `config/entities.yaml` 里声明了 `listed_since` 的公司，在自己的财报底稿出现实际值、
且有带财季的预期基线之前，例行模式发布带原因的缺口投影（`coverage` 字段：`no_earnings_history` 或
`no_baseline`，附已发布的下次财报日期），不请求模型，也不算任务失败。决策周期把它按未覆盖处理：只能持有或减仓，
并计入最多 4 个基本面未覆盖标的的名额；这种投影不复用，每次运行重新判断。两个条件满足后自动走正常路径，不用改配置。
当前声明了它的是 ANT，进入可交易名单后生效。

### 9.3 Fundamental 事件模式

事件模式以财报或明确公司事件为触发器：

1. 在事件 cutoff 冻结财报前预期基线和引用。
2. 只使用报告期间正确且通过准入的 actuals、earnings release、指引和电话会。
3. 分别计算实际值相对基线、Consensus 和市场隐含预期的差异。
4. 生成 Surprise Scorecard、指引评估、叙事转变和 `FundamentalEventReview`。
5. 电话会迟到时可生成新版本，但不覆盖早期版本。

Fundamental 不读取 Sector 或 Macro 报告，也不调用最终组合 pre-trade check。
上下游信号必须以共享事实或 Data Product 形式输入，不能通过另一个分析师的观点绕过依赖约束。

### 9.4 Fundamental 重大事件评审与公司风险项（event-impact-routing）

财报以外的重大事件另有第三种产出 `FundamentalMaterialReview`（任务 `fundamental-material`，模式 `material`，触发
`material_development`）。它由简报里被评为重大及以上的"本公司"事件成分触发，回答：碰到了论点里的哪一条、哪个风险项或证伪
条件；论点状态（稳定 / 承压 / 被证伪）；预期影响是改季度数字还是只改风险溢价；方向、幅度、信心；待核验项；对成分重要性的复核。
它**只评估公司特有的部分**，整层共同影响归层次分析；有效期 14 天，同一事件有新进展时重新发布。Chief 读取时与例行更新或财报
事件评审**并列**，不参与那两者的二选一。没有财报基线的标的照样评审，信心上限 0.3。

公司风险项 `FundamentalRiskRegister` 是全年有效的公司特有风险清单（关键人、治理、客户集中度、监管个案等），每项带证伪条件。
上线时为每个 target 初始化一次，此后每次建立财报基线时刷新；刷新失败只记日志，沿用上一版。实现见 `agents/fundamental/material.py`。

## 10. Chief—Risk—Boss—Trader 审批链

### 10.1 决策快照

Chief 开始决策时必须固定一份 `research_snapshot`，其中列出每个被要求角色的
projection ID、content hash、as-of 和新鲜度状态，以及这次决策读取的业务 scope（不再记录路由与资格状态）。Loop 默认不重跑分析师；若研究快照本身失效，
当前 cycle 应转为 `superseded` 或人工处理，不在原 revision 中偷换研究输入。

**可选类别：重大事件评审（event-impact-routing）。** 决策档案文件（`config/workflow/decision_profiles.yaml`）顶层的
`optional_categories.ai_hardware` 登记 `fundamental_material: fundamental_material_review`（放在 `profiles` 之外：计划会哈希档案本身，放进去会让已冻结的周期恢复时报配置漂移）。快照构建时，对计划里的每个标的取最新
一份重大事件评审：已发布、在 `valid_until` 内、距今不超过 14 天，且它引用的每个事件成分仍能在已发布的信息简报里
找到，才冻结进快照的 `optional_items`；过期或血缘失效（简报已撤或成分不在）的不进入，原因写进 `optional_excluded`。
可选类别**不计缺口**、**不进 `items`**，所以快照是否完整、严格的固定输入校验（`decision_requirements.validate`）
与此前完全一致；单份失效只剔除该份，不阻断周期。财报口径的基本面（例行 / 事件评审，每个标的二选一）不受影响。
没有评审时，快照的存储形状不变（不写这两个键）。

**事件簇对齐。** Chief 上下文另有「重大事件评审（可选类别）」与「事件簇对齐」两块（`agents/chief/assemble.py` 的
`material_block`、`event_alignment_block`）。对齐在代码里完成：按 `component_refs` 回查信息简报里的事件簇，把同一簇下的
重大事件评审、层次分析的风险命题 / 论点外冲击 / 补认领、以及行业配置中引用这些命题或冲击编号的 `downgrade_reasons`
归在一个「事件簇」标题下，并标明各自认领的成分编号。Chief skill 写明：同一事件簇的多份评估是一件事的不同部分，不得重复计算。

**可选类别：持仓论点监测（ant-decision-integration）。** 同一处登记 `thesis_monitor: thesis_monitor`。快照构建时，
对 `config/thesis/` 下每个有监测配置的标的取最新一份监测投影：已发布、不晚于本轮截止时间、距今不超过 8 天（覆盖两次
周六运行的间隔），才冻结进 `optional_items`；过期的写进 `optional_excluded`，不计缺口、不阻断周期。Chief 上下文的
「持仓论点监测（可选类别）」块（`assemble.thesis_block`）只列规则结果、复核点、加仓禁止、信号优先级、恶化指标的读数
与仓位档位；模型解释只作附注。复核点上成立的退出规则在块末列为"必须表态"。

### 10.2 Revision 和风控

1. `decision_revision` 内容不可变，新版本必须引用 `parent_revision` 和修订原因。
2. `decision_hash` 由规范化交易指令、决策理由和关键输入引用计算。
3. 确定性风险引擎负责 pass/fail 和交易前后指标；Risk Agent 只负责解释、聚合冲突和生成结构化边界。
4. Risk 提出的数量裁剪或替代方案是 counterproposal，由 Chief 接受后生成新 revision。
5. 默认最多 3 轮自动修订；超过后进入 `manual_review`，不进入 Boss 或 Trader。
   **表态关口**（ant-decision-integration D1，`graph/chief.py::signal_gate`，检查在 `decision/signal_response.py`）
   在 `chief_decide` / `chief_revise` / `boss_revise` 与 `risk_gate` 之间：读本轮快照冻结的监测投影，复核点上成立的
   每条退出规则都要在修订的 `signal_responses` 里有表态——同一修订里该标的的清仓订单（`propose`，`action=sell`、
   `target_weight=0`；只减一部分不算执行退出，用户 2026-12-10 决定），或至少 15 字的不执行理由（`decline`）；有监测的标的，其订单的 `invalidation` 须引用退出规则编号。缺了退回 Chief，不进风控，
   退回次数与风控驳回一起计入修订上限。检查是确定性的，不改写提案；它不是风控规则，风控的输入边界不变。表态随修订的
   理由落库，No Action 时写进不行动理由。开关在 `decision_profiles.yaml` 的 `thesis_signal_gate.enabled`，关闭时
   只在修订理由里记下"本会退回"的内容。
6. 交易日志（`journal_entries.thesis_basis_json`）为有监测的标的记下监测投影、与订单方向一致的成立规则及其依据
   （依据里有读数与变化量）和主理人的表态；监测配置的仓位档位（`config/thesis/<SYM>.yaml` 的 `tiers`）加载时不得
   超过该标的所属层的静态上限，Chief 因减仓 / 升档信号的增减按档位一次只跨一档，退出信号不受档位约束。
7. 行业层限额按**归层比例**计算：多数标的整只归一层（`instruments.<代码>.layer_key`）；按业务拆层的标的声明
   `layer_split`（2026-12-07 起 GOOG：L1 30%、L2 50%、L5 20%），持仓市值按比例计入各层。层静态上限见
   `risk.yaml` 的 `sector_layer_caps`（L1 15%），有效上限随行业配置结论只下调（超配 1.0、标配 0.6、低配 0.3）。
   行业配置的名称列表按同一比例在各层列出多层成员，不推出持仓上限。

### 10.3 Boss 审批

Boss 界面只提供“批准”和“拒绝”。审批对象必须显示 revision hash、风控结论、组合快照时间
和交易摘要。Boss 的修改意见以拒绝备注形式保存，由 Chief 创建新 revision，再次通过 Risk。

重复回调使用 approval idempotency key 返回原结果；针对旧 revision、已终结 cycle 或已失效风控结果的审批
必须拒绝，不得依赖进程内集合去重。

### 10.4 Trader 入口

Trader 只接收结构化 `ExecutionAuthorization`：

```text
ExecutionAuthorization
  cycle_id
  revision_no
  decision_hash
  risk_review_id
  risk_approved_at
  boss_approval_id
  boss_approved_at
  ruleset_version
  portfolio_snapshot_id
  market_as_of
```

执行前必须重新获取时间。市场或账户快照默认超过 60 秒则当前 authorization 失效，
使用新快照重新进入 Risk，通过后必须重新获得 Boss 批准。实际阈值应置于风控配置中，
不允许运行时静默放宽。

Trader 的 client order ID 由 cycle、revision 和订单序号稳定生成。同一授权和订单序号不得重复提交。

#### 执行报价

Risk/Trader 使用 `target-dataflow-v2` 契约，经 `ats.data.consumer_api.read_input` 读取
`MARKET_DATA(kind=execution_price)`；它不开放研究历史、期权或任意标的查询。
`ats.data.execution_prices.price_request` 绑定本次 cycle、实体、业务 scope、USD 和用途；
用途只有 `preapproval_normalization` 与 `approved_execution_check`，执行用途须与已批准修订逐字段一致。

规范化先完成股数、金额、限价、类型、TIF 与报价约束，再冻结完整 revision/hash，随后 Risk
使用同一捕获报价独立通过自身读取门禁，Boss 批准同一修订。报价证据包含来源时点与查询时点、
币种、交易时段、live/delayed 状态、价格类型、原始/复权标志及券商确认的股数/价格精度。
日间只使用 30 秒内实时 Bid/Ask，价差不超过中点的 1%；隔夜可用上一个完整常规交易日的原始
Close 生成待常规时段执行的限价，其精度明确为 session_date，不能冒充实时成交价。
日历含假期和提前收盘；缺价、错币种、过期或无法确认精度时显式拒绝，不静默形成零股。

执行前及逐笔券商交接前重新检查实时报价、批准的 1% 偏离上限、限价和资金上限；
只做校验，不修改批准订单。报价失效或超限返回新一轮 Risk/Boss；审批报价与执行报价分别入审计，
runtime 价格不写入共享事实。十字段授权、账户、grant、代次、冻结和幂等门禁继续生效。
IBKR（含 Paper）写入需单独明确授权。

## 11. Clerk 与交易账本

Clerk 是确定性 Workflow Service，而不是依靠 LLM 生成账本的 Agent。各业务服务在事件发生时
以事务性写入自己的领域记录；Clerk 负责串联、对账、补偿和发布读模型，不是在事后猜测事实。

### 11.1 职责

- 记录 research snapshot、decision revision、Risk 审查、Boss 审批和每次状态转换。
- 读取券商订单、部分成交、完全成交、撤单、拒单、持仓和资金。
- 编排 reconcile、marks、performance、daily_nlv、episodes、predictions 和 attribution。
- 区分系统订单、人工订单和无法归因订单；无法归因不等于忽略。
- 对迟到成交、部分成交和漏跑日期进行可重放补偿。
- 维护每日收盘 NLV 序列（表 `daily_nlv`，实现 `trader/daily_nlv.py`）：从 IBKR Flex 报表（`EquitySummaryByReportDateInBase` + `CashTransaction` / `ChangeInNAV`）或券商导出的 CSV 回填，并在每个交易日收盘后由 Clerk 的 `daily_nlv` 步骤追加当日收盘 NLV；取不到时显式记为 `status='missing'`、`nlv=NULL`，绝不沿用前一日。回撤按 NLV 直接计算、不剔除出入金，出入金仅保留作配置日报注明。
  读取入口（经 Internal State API）：`ats.execution.state_api.daily_nlv_series(store)` 与 `ats.execution.state_api.daily_nlv_summary(store, as_of_date=..., window_days=364)`（返回过去 52 周最高收盘 NLV 及日期、当前回撤、当日是否有出入金）。
- 将交易历史、绩效、每日收盘 NLV 和归因发布为 Internal State API，供下一轮 Chief、Risk、配置引擎和 Clerk 读取。

实现位置：编排入口 `execution/clerk.py`；审计异常、运行留痕、派生读模型与每日收盘 NLV 分别为 `ledger_exceptions`、
`clerk_runs`、`ledger_read_models`、`daily_nlv` 四表（Workflow Memory 归属）；归属三类与决策链字段落在 `trades` / `fills`
（`origin`、`link_confidence`、`revision_no`、`decision_hash`、`approval_id` 等，可空）；重建与发布见
`execution/rebuild.py` 与 `execution/state_api.py`；LLM 白名单见 `execution/llm_boundary.py`。
账本与审批只有一条写入路径（决策审计表与 Clerk）；写入前唯一的通用检查是隔离运行不得写出自己的隔离根
（`workflow/isolation.assert_write_destination`），迁移期按边界开关放行写入的守卫已随交易路径切换删除。

### 11.2 LLM 边界

Critic 可用于低频复盘叙事，但它的输出是附加分析，不是 order、fill、position、PnL
或 attribution 的事实来源。LLM 无权回写或覆盖券商和确定性计算结果。

## 12. 数据边界、Workflow Memory 与持久化模型

### 12.1 数据边界

1. 持久化结构化和非结构化数据只通过 Data Products 提供。
2. 价格、期权链、账户、持仓和订单状态通过 Runtime Data Gateway 查询。
3. Agent 不得直接调用 Provider、不得把自己的观点回写成共享事实。
4. Data Platform 可以将确定性抽取的中性事实发布到共享层；含观点的 Agent 结论只能进入 Workflow Memory。
5. Internal State API 只发布组合、交易、绩效、决策和审批状态，不与外部研究事实库混合。

### 12.2 通用运行存储

| 表 | 用途 |
|---|---|
| `workflow_runs` | 一次用户或调度器请求的整体运行和终态 |
| `agent_runs` | 单个 Agent 任务的输入、重试、运行时间和错误 |
| `task_projection_envelopes` | 统一 envelope、类型化 payload、输入引用和 content hash |
| `trigger_runs` | 手动、定时和事件触发的幂等记录 |

`task_projection_envelopes` 是所有分析产出的通用引用层，与 `task_projections`（证据事实投影的旧表，
键语义不同）是两张表。`pead_dossier`、`sector_reviews`、`macro_reviews`、`task_projections` 保留为兼容读模型，
在读取方清零后按退役登记退出。

### 12.3 决策与交易审计

| 表 | 关键内容 |
|---|---|
| `decision_cycles` | trigger、research snapshot、当前状态、当前 revision、终态 |
| `decision_revisions` | 不可变提案、parent revision、理由、输入引用、hash、模型和 prompt 版本 |
| `decision_risk_reviews` | revision hash、ruleset、组合/市场快照、违规项、边界和指标 |
| `boss_approvals` | revision hash、决定、审批人、时间和备注 |
| `cycle_events` | 追加式状态转换、actor、幂等键、错误和恢复信息 |

订单由 `trades` 表承担（上文 `orders` 是设计层称谓），它与 `fills` 带可空的 `cycle_id`、`revision_no`、
`decision_hash` 和 `approval_id` 关联字段；订单标识由 `cycle + revision + 订单序号` 派生（`client_order_id` /
`order_ref`）。组合快照用的 `risk_reviews` 与交易审查用的 `decision_risk_reviews` 是两张表，不混用。

### 12.4 存储演进与退役原则

- schema 变更使用 additive migration，不删除旧表或旧列。
- 只对能可靠映射的历史决策创建 legacy revision。
- 无法还原原始提案、输入快照或 hash 的历史数据标记为 `legacy_unknown`，不伪造审计字段。
- 新写路径稳定前保留旧读入口，用读模型或双写适配层过渡。
- **旧实现的退出必须经墓碑登记**：在登记处留下墓碑（含替代实现、目标相位与退出条件）；
  同一标识不得同时存在于「在用」与「已退役」，两处并存即配置加载失败；读取命中墓碑须
  fail-closed 返回显式退役原因码，不得静默回退到替代实现；物理清除默认只读干跑，须显式确认
  才执行，并记录动作、范围与备注。该模式已在结构化来源上验证（`retired_sources` 墓碑 +
  `purge-source` 两段式清除），Workflow 侧沿用同一模式，不另立标准。
- **兼容保护的是旧读入口**。已判定为数据层所有的表不适用「保留旧表」原则，正确处置是补齐另一侧的归属
  （见 §3 与 §7.1），而不是恢复旧表；未迁移的一侧必须显式登记，不得静默继续写入旧存储。
- **每次替换都要登记待退的旧实现**，逐项写明替代实现、退出条件与消费方清零的判据；条件未满足者标注
  「待退」并说明所缺条件。

## 13. 自动事件日历

### 13.1 范围

- 公司财报日期及 BMO/AMC/盘中窗口。
- FOMC 会议、决议和发布会。
- CPI、PCE、NFP、GDP 等核心宏观发布。
- 人工创建的公司、行业或系统事件。
- 指数纳入（`index_inclusion`：宣布日、指数基金调仓日、生效日），人工登记，只在主理人上下文与风控日报中显示，不拦单。

`config/events.yaml` 是人工覆盖和自定义事件层，不是可自动发现事件的主数据源。

### 13.2 `schedule_events`

```text
schedule_event
  event_id
  event_version
  event_type
  entity_or_symbol
  scheduled_at
  timezone
  session
  status
  source_id
  source_lineage
  announced_at
  fetched_at
  revised_at
  payload_hash
```

同一外部事件使用稳定 `event_id`；时间、状态或关键 payload 修订时增加 `event_version`，
保留历史版本。日期改动时取消尚未执行的旧触发，为新版本创建触发。

Workflow 触发幂等键是：

```text
event_id + event_version + workflow_id
```

事件日历只决定何时调度哪个 Workflow，不向 Agent 注入研究结论。休市、进程休眠、misfire
和重启后的补偿策略必须由 trigger ledger 可观测，不能只存在调度器内存中。

## 14. 迁移记录

A–F 六阶段迁移（2026-09 至 2026-10）已完成并归档在 `openspec/changes/archive/`；原计划、各阶段落地载体与
当时的差距盘点见[迁移史](archive/ARCHITECTURE_MIGRATION.md)。

## 15. 可靠性测试与验收标准

### 15.1 测试基线

测试的唯一入口、权威测量数字与「环境性失败 vs 业务回归」的判据记在
[`docs/TEST_BASELINE.md`](TEST_BASELINE.md)；引用任何基线数字时必须连同那里的测量条件一起读。

### 15.2 Chief—Risk—Boss—Trader

- 首轮风控通过、一次驳回后通过、多次驳回后通过、全部驳回和超过 3 轮。
- No Action 必须生成终态及原因，不进入 Risk、Boss 或 Trader。
- 每个 LangGraph 节点前后模拟进程崩溃，恢复后不重复写 revision、review、approval 或 order。
- Boss 重复回调、过期回调、针对旧 revision 的回调和针对已终结 cycle 的回调。
- Boss 修改意见不得产生可直接执行的新订单。
- 市场或组合快照过期时必须重新风控和重新人工批准。
- 所有执行订单必须能联接到唯一 decision revision、risk review 和 Boss approval。

### 15.3 Dispatcher 和依赖隔离

- 手动单 Agent、依赖子流程和完整流程。
- Layer/Information 并行，Sector/Fundamental 只等待自己的依赖。
- 有效投影复用、过期投影重跑、schema 不兼容和 data vintage 变化。
- 一个分析任务失败不取消与它无关的分析，但必须阻断要求完整输入的交易流程。
- 架构测试扫描 Agent 导入和 Task Projection 读取，阻止直接 Provider 调用和未声明跨分析师依赖。

### 15.4 Calendar 和 Clerk

- 事件改期、取消、重复源记录、时区、休市、misfire 和重启补偿。
- 同一 `event_id + event_version + workflow_id` 只能生成一次逻辑触发。
- Trader 的同一 client order ID 不重复下单。
- Clerk 对部分成交、迟到成交、撤单、拒单、人工订单、无法归因订单和进程重启的处理。
- 绩效和归因可从不可变原始记录重建，重建不改变原始事实。

### 15.5 交易路径上线门禁

1. 核心测试在固定的完整测试依赖下全绿。
2. 状态机、幂等、依赖隔离、Calendar 和 Clerk 测试全绿。
3. 观察窗口内无未审批真实下单（2026-11-04 至 11-06，结论已签字；影子运行工具已随切换完成删除）。
4. 所有订单都能追溯到研究快照、revision、Risk 和 Boss 批准（隔离模拟与长期测试覆盖）。
5. 回滚步骤已演练，并且任何时刻只有一条可执行真实交易的入口。

## 16. 已确认的架构决策

1. 角色公开名称为 `Information Analyst / 信息分析师`，代码标识使用 `information-analyst`。
2. Layer Analyst 与 Sector Analyst 严格拆分；配置权属于 Sector Analyst。
3. Clerk 是确定性服务；LLM 只能产生不影响账本的附加复盘。
4. 存储与入口的替换采用兼容方式（§12.4），不一次性破坏旧表、CLI 和报表。
5. Boss 只能批准或拒绝；修改意见必须由 Chief 生成新 revision 并重新风控。
6. 事件日历首期覆盖财报、FOMC、CPI、PCE、NFP、GDP 和人工自定义事件。
7. 完整流程中任一被要求的分析失败、缺失或过期时，必须阻断自动交易。
8. Chief—Risk 自动修订默认最多 3 轮，超过后进入 `manual_review`。
9. 执行前市场或账户快照默认超过 60 秒即失效，需重新风控和重新人工批准。
10. 普通分析 Workflow 由 Dispatcher 编排；LangGraph 用于 PEAD 事件流和 Chief 审批链。
11. 本文四张 Mermaid 图是正式架构图，不在其他章节用另一套图替换。12. 重大事件按影响面分发（event-impact-routing，2026-11-13 定）：公司层面交基本面重大事件评审，层与跨层交层次分析
    再接行业配置，按事件启动；Chief 不临时启动，保持每日例行，并纳入"论点外冲击"。
13. 风险命题（`kind: risk`）按**独立来源**计数：至少 2 个独立来源、其中至少 1 个一手或权威；经营命题门槛不变。
14. 风险与冲击只能下调层的配置：临时复审单次最多下调一档，周六例行复审不限；`weight_cap` 与风控静态上限不变。
15. observe 名单中的 9 家产业链成员出轻量简报，只为事件成分服务、不触发基本面。
16. 只有"重大"及以上、首发或升级的成分触发临时复审；评级口径为"重要性 + 方向"，基准集由用户标注。
17. 论点外冲击与重大事件评审的有效期均为 14 天；同簇有新进展时续期。
