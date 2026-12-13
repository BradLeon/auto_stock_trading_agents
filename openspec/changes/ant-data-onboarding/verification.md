# 验收记录

> 每项由用户抽查后签字。未签字的标"待确认"。

## 1. 身份统一

### 1.4 登记 ANT 前后的 L1 对比（2026-11-26，按分离方案重做）

**签字：用户 2026-11-26 确认**（1.1–1.4）。

方法：同一份生产数据副本，旧代码旧配置（HEAD）对新代码新配置各跑一次，比较观察器读数与命题证据簇（确定性部分，不调模型）。证据文件：`var/audits/ant-data-onboarding/1.4/cl_old.json`、`cl_new.json`、`clusters.py`。

**差异清单：无。** 两份输出逐字节相同：

| 项 | 结果 |
|---|---|
| 观察器读数（生产化 3、商业化 3、原始能力 2） | 相同 |
| ai_core_production_workflow_penetration：读入 6 行、3 个证据簇 | 相同 |
| ai_frontier_labs_commercialization：证人 ANTHROPIC / OPENAI / OPENROUTER，读入 182 行、4 个簇（含 SACRA→ANTHROPIC 收入簇） | 相同 |
| ai_frontier_raw_capability：读入 4 行、2 个簇 | 相同 |

证据簇相同则命题判读的输入相同。

生产账本清理（用户批准）：撤回方案前定时任务写入的两行——`revenue_ant` 读数标记失效（原 `revenue_anthropic` 行仍有效）；一条新闻观测实体改回 `ANTHROPIC`（观测表与事实表各一行）。清理后账本里没有有效的 ANT 行。清理前备份：`var/backups/data-before-ant-ledger-cleanup-20261126.sqlite`。

模型调用：2026-11-25 首次比对未限定 L1，发出 39 次 `evidence_adjudicator` 请求；2026-11-26 针对已撤回方案的重跑发出 5 次；本次对比 0 次。

附带改动的测试：`tests/test_chain_kb_review.py` 原用 ANTHROPIC 作"未登记的合作方"示例，ANTHROPIC 现在是 ANT 的名称别名，示例改为仍私有的 OPENAI。回归时另有两条原有失败（不带本次改动同样失败）：`test_anthropic_consumer_boundaries::test_anthropic_job_adoption_has_no_default_trading_weight_or_route`、`test_collection_boundary::test_technical_review_publishes_per_entity_projections`。

### 1.x 身份分工（2026-11-25 至 11-26，用户确认）

ANT 只是证券标识，适合交易直接相关的请求；证据、命题、新闻、评测用 Anthropic / Claude。ANT 同时是普通英文词、也与蚂蚁集团同形。落法见 design.md D1：
- `config/entities.yaml` 的 ANT 加 `code_ambiguous: true`。
- 文章里单独的 "ANT" 须带 `$ANT`、`NYSE/NASDAQ: ANT` 或邻近 shares/stock 等语境才算提及；`Ant Group`、大写 `ANT GROUP`、无语境的 `ANT` 都不关联。
- `canonical_entity` 不把 "Ant" 折叠成 ANT；Anthropic、Claude 等名字在证券侧照常折叠到 ANT。
- `config/entities.yaml` 的 ANT 加 `evidence_entity: ANTHROPIC`，证据账本入口换名。
- 测试：`tests/test_config.py` 与 `tests/test_chain_evidence.py` 新增用例。

## 2. 注册类文件入库

**签字：用户 2026-11-26 确认**（2.1–2.4 的代码、测试与隔离库试跑结果）。生产写入见下面的“生产写入”一节。

### 2.1 本地入库命令

`ats data registration-ingest --entity ANT --form S-1 --file <路径>`（封面没有申报日期时加 `--filing-date`，已知时可加 `--accession`）。查询版本链：`ats data registration-filings --entity ANT [--as-of 日期]`。

夹具测试（`tests/test_registration_filings.py`）覆盖：封面注册人不是 Anthropic, PBC 时隔离并记 `identity_mismatch`（正文提到 Anthropic 不算数）；同一文件重复提交返回已有文档、不产生新版本；同一申报的另一份副本不重复入库；表单不符、文件截断、正文过短、申报日期缺失或矛盾时隔离；未在 `registration_issuers` 声明的发行人拒绝；写生产库须持有托管队列租约。

### 2.3 补采表单与一次性命令

`ats data registration-backfill --entity ANT`。S-1、S-1/A、424B4 只出现在这条命令里；每日发现的 `FORMS` 未变，测试确认它对 GOOG 与 ANT 都只返回常规表单。补采命令不进入任何定时任务。

### 2.2 首版 S-1 试跑（2026-11-26，工作树隔离库，经托管队列）

| 项 | 结果 |
|---|---|
| 状态 | succeeded |
| 实体 / 表单 / 类型 | ANT / S-1 / `registration_statement` |
| 封面注册人 | Anthropic, PBC |
| 申报日期 | 2026-10-26 |
| 来源 | `local_registration_file`（本地提供） |
| 原始字节 | 14,169,626；sha256 `16b927eda717e80d3a805622ebd154bdf4dcead16634138cf060e1fde81a4b2e` |
| 正文 | 1,571,455 字符，状态 full |
| 按 ANT 检索 | 命中 1 份；按 ANTHROPIC 不命中（申报文件属证券侧） |
| 重复提交 | no_change，`same_file_already_held` |
| 截至日查询 | 2026-11-26 返回该份；2026-10-25 返回空 |
| 财报事件材料 | 0 份 |
| 证据账本 | 观测 0、事实 0（入库不触发抽取） |
| 模型调用 / 网络请求 | 0 / 0 |

抽取质量：去掉空白与不可见字符、解码 HTML 实体后，新抽取器与原有财报抽取器的正文逐字符相同（各 1,331,082 个非空白字符），即只改变了分词与实体解码。原抽取结果里的 `SE CURITIES` 一类断词已消除。RPO 段落可直接读到：2026-06-30 剩余履约义务 108 亿美元，约 75% 在 12 个月内确认。

### 2.4 SEC 补采试跑（2026-11-26，工作树隔离库，用户批准使用已配置的 SEC User-Agent）

夹具测试另覆盖：本地已有的首版不重复下载、只附展品的 S-1/A 记为不适用、下载失败下次只重试该份、封面或 CIK 名称不符时停止。

CIK 2130357。结果 succeeded：入库 4 份，首版 S-1 因本地已有而跳过（SEC accession 0001628280-26-067168）。

| 表单 | 申报日期 | accession | 原始字节 | 正文字符 | 来源 |
|---|---|---|---|---|---|
| S-1 | 2026-10-26 | （本地文件无） | 14,169,626 | 1,571,455 | 本地提供 |
| S-1/A（1 号） | 2026-11-02 | 0001628280-26-068676 | 14,311,206 | 1,590,155 | SEC EDGAR |
| S-1/A（2 号） | 2026-11-10 | 0001628280-26-072484 | 14,798,491 | 1,643,369 | SEC EDGAR |
| S-1/A（3 号） | 2026-11-17 | 0001628280-26-074338 | 14,896,162 | 1,649,486 | SEC EDGAR |
| 424B4 | 2026-11-19 | 0001628280-26-074944 | 14,400,541 | 1,608,853 | SEC EDGAR |

| 验证项 | 结果 |
|---|---|
| 截至 2026-11-26 最新 | 424B4（11-19） |
| 截至日查询 | 10-25 空；10-26 为 S-1；11-09 为 1 号修订；11-18 为 3 号修订 |
| 首版仍可读取 | 是，五版正文都可读 |
| 财报事件材料 / 财报事件 | 0 / 未写日历 |
| 证据账本 | 观测 0、事实 0 |
| 重跑 | no_change，5 份全部 `same_filing_already_held`，零下载 |
| 请求数 | 首跑 6 次（代码表、申报清单、4 份正文），重跑 1 次（申报清单） |
| 模型调用 | 0 |

四份下载文件都超过原 12 MB 固定上限，`max_body_bytes` 的改动是必需的。

首版留空、后版给值（抽查用，本组只保存各版原文，不抽取指标）：

| 项 | S-1（10-26） | 首次给值 | 424B4 |
|---|---|---|---|
| 合同义务表（截至 2026-09-30，百万美元） | 表头在，数值空白 | 1 号修订（11-02）：总额 319,993，其中采购承诺 313,819 | 同值 |
| 每股发行价 | 空白 | 2 号修订（11-10）：区间 70–78 美元 | 83.00 美元 |
| 剩余履约义务 | 108 亿美元（截至 06-30） | 1 号修订起：138 亿美元（截至 09-30），约 75% 在 12 个月内确认 | 同 1 号修订 |

### 生产写入（2026-11-26，用户批准“提交、合并并写入生产库”）

代码提交 `3d00b88`，快进合并到 `feat/provenance-observability`。写入前备份：`var/backups/data-before-ant-registration-20261126.sqlite`（quick_check ok）。均经托管队列。

1. `registration-ingest` 首版 S-1，带 `--accession 0001628280-26-067168`：succeeded。
2. `registration-backfill --entity ANT` 跑了三次：第一次入库 2 份，1 号和 2 号修订连接/读取超时（partial）；第二次补到 2 号修订（partial）；第三次补到 1 号修订（succeeded）。每次只下载缺的部分。超时不是 SEC 限流。

| 核对项（生产库只读） | 结果 |
|---|---|
| 版本链 | S-1 → 1 号 → 2 号 → 3 号修订 → 424B4，取代关系正确；五份都有 accession |
| 与签字的试跑比对 | 五份正文哈希与原始字节哈希全部相同 |
| 截至日查询 | 10-25 空；10-26 S-1；11-09 1 号；11-18 3 号；11-26 424B4 |
| 按 ANT 检索 / 财报事件材料 | 5 份 / 0 份 |
| 变化量 | 文档 +5（1719→1724），版本 +5 |
| 证据观测、事实、日历事件 | 无变化（13630、13818、228）；引用这些文档的事实 0 |
| 模型调用 | 写入前后 `llm_calls` 都是 858 条 |
| 隔离记录 | 0 |

常驻进程（dispatcher、serve）未重启：改动只增加新模块和新登记项，它们不使用。

### 留给第 4 组

信息简报读取目标实体的全部文档类型。ANT 进入 targets 后，回看窗口内的注册类文件会成为简报候选并产生模型调用，是否排除在第 4 组决定。

## 3. SEC 例行通路与日历（A3）

状态：3.2 代码与测试完成；3.3 完成（暂无可登记的日期）；3.1 只完成离线部分，不勾选。改动已于 2026-11-26 合并到主工作树（见第 4 组末尾“合并”）。

### 3.2 缺财季标签的财报日（2026-11-26）

- 来源只给日期时发布占位事件 `earnings:{代码}:unlabeled:release`（标签含“缺财季标签”）：不能确认发布，不匹配事件路由，仍驱动按日历到期的 SEC 申报发现。
- 补标签：`ats events label --event-id earnings:ANT:unlabeled:release --fiscal-label FY2026Q4 --actor … --reason … --evidence-json '{…}'`
- 来源完全没有时登记：`ats events register --entity ANT --date YYYY-MM-DD --fiscal-label FY2026Q4 --actor … --reason … --evidence-json '{…}'`
- 撤回：`ats events withdraw`。规格增量增加了“标注后改期”“来源随后给出财季”“零散日期不建事件”“没有来源时登记”四类场景。

| 验证 | 结果 |
|---|---|
| `tests/test_calendar_unlabeled_earnings.py`（新增 19 项） | 通过 |
| 原有日历、财报事件测试（39 项） | 通过 |
| 路由、触发、调度、归属等相关测试（102 项） | 通过 |
| 生产日历副本干跑：现有 18 个目标加 ANT，两个财报来源各刷新一次 | 新事件版本 0，占位事件 0 |

### 3.3 ANT 首份财报日期（2026-11-26 查询，窗口 10-27 至 2027-06-14）

| 来源 | ANT | 对照 NVDA |
|---|---|---|
| Finnhub 财报日历 | 0 行 | 3 行 |
| Yahoo 财报日期 | 无数据（ValueError） | 2 行 |

两边都没有日期和财季标签。没有可依据的日期，未做人工登记；公司公告后用 `register`，来源先给出无标签日期时用 `label`。用户 2026-11-26 确认“ANT 还没有财报是符合预期的”，3.3 勾选。

给第 4 组：ANT 进入 targets 后，在 Yahoo 有数据前，该来源每次刷新都会记为 partial，日历产品质量显示 degraded。

### 3.1 回放：离线部分（2026-11-26）

在生产库的隔离副本（工作树 `var/sec_replay/data.sqlite`）上读取，禁止网络连接，没有模型调用。

| 事件 | 发现 | 正文 | XBRL（本季） | 财报事件材料包 |
|---|---|---|---|---|
| NVDA Q2 FY2027（08-26） | 8-K、10-Q | 两份入库，哈希一致 | companyfacts 13 个指标，季度收入 962.21 亿美元 | 财报稿、10-Q、纪要，可打分 |
| NVDA Q3 FY2027（11-17） | 8-K | 入库，哈希一致 | 只有 defeatbeta 的 1 个指标；companyfacts 尚无本季 | 财报稿、纪要，可打分 |
| SPCX Q2 FY2026（08-04） | 8-K、10-Q | 8-K 入库；**10-Q 未入库** | 无 | 财报稿、纪要，可打分 |
| SPCX Q3 FY2026（10-20） | 8-K、10-Q（10-22） | 8-K 入库；**10-Q 未入库** | 无 | 财报稿、纪要，可打分 |

- SPCX 两份 10-Q 的隔离原因都是 `sec_missing:filing_index`，最后一次尝试 11-03，早于 11-19 的 iXBRL 主文档修复（`6aea8d5`）；任务在 3 个不同日期“缺失”后放弃，修复后没有重试。当前代码能否取到还要实际请求 SEC 才能确认。
- SPCX 没有财务数据，是因为它在 `observe` 名单而财务任务只覆盖 targets。ANT 进入 targets 后会被覆盖。
- 同一原因的存量不止 SPCX：副本里共 19 份定期报告已放弃且任何来源都没有正文（含 AMZN、TSLA 10-Q，MSFT、GOOG、MU 10-K 等）。不在本 change 范围，另行处理。
- NVDA 11-17 事件窗口内的发现记录没有 10-Q，是否已申报未核实。

用户决定（2026-11-26）：其他标的不补采。因此没有重新抓取 SPCX 的 10-Q 与财务数据，上述 19 份存量也不处理；实际值抽取的模型调用未执行。

未验证、留到 ANT 首份 10-Q 发布后的真实验收：当前代码对一家新上市发行人的 10-Q 正文与财务数据采集，以及实际值抽取。已有的旁证只有生产历史记录：NVDA Q3 FY2027 在 11-19 抽取出收入 1,158.44 亿美元、EPS 2.68 和 6 个打分维度。

## 4. 接入研究任务流（2026-11-26）

**签字：用户 2026-11-26 确认**（4.1–4.6 的代码、配置、文档与测试结果，含 4.1 的关联范围取舍）。

状态：4.1–4.6 完成；启用配置之外的改动已合并。

### 合并（2026-11-26，用户指示）

`feat/ant-sec-routine`（第 3、4 组）快进合并到主工作树分支 `feat/provenance-observability`，定时任务开始使用；启用分支 `feat/ant-activation` 未合并。改动不含数据库结构变化。合并前在不含启用配置的版本上跑 47 个相关测试文件：706 项通过，25 项失败，全部在上述改动前即失败的清单里。随后追加的日历、文章与调度器测试按用户指示中止，未取得结果。

### 4.1 关联范围

- ANT 声明 `association_scope: headline`。新增测试：正文提到 Anthropic / Claude 的 NVDA 文章只关联 NVDA；标题、副标题、导语提到时关联 ANT；只在正文提到 Anthropic 的 IBKR 新闻照常准入、不关联 ANT；元数据重算与简报选材同样只看标题、副标题、导语。
- 相关测试通过。顺带修正第 2 组遗留的一条失败测试（`test_managed_cache_miss_local` 的来源清单缺两个注册类来源）。
- 解释上的取舍，供确认：正文里的 `$ANT` 之类股票代码也不建立关联。
- 注册类文件在 ANT 进入 targets 后可能成为简报候选；424B4 日期为 11-19，合并时已超出 7 天回看，今后的注册类文件属于正常信息，未改代码。

### 4.2 基本面未覆盖数量

生产账本副本（只读复制，用后删除），2026-11-26 05:11 UTC，按生产配置用决策周期的同一函数计算：18 个 targets 未覆盖 **0** 个，最近 8 个决策周期冻结的 `fundamental_uncovered` 均为空。加入 ANT 后为 1 个，不超过上限 4。

### 4.3 首份财报前的未覆盖状态

改动前的行为：ANT 进入 targets 后，只要当天有信息简报，基本面例行任务就以“缺少上一版预期基线”失败。

新增测试 10 条：首份财报前发布缺口（有无简报都发布）；带人工登记的下次财报日期；财报前建出基线仍为未覆盖；财报已入库无基线时说明原因而不失败；财报与基线齐备后自动转正常；财务数据读不到只对新股记缺口；其他公司行为不变；缺口投影不被复用；决策覆盖计算把 ANT 列为未覆盖。`test_phase_f_snapshot_dependencies` 的 22 个 error 与 `test_collection_boundary::test_technical_review_publishes_per_entity_projections` 在改动前的提交上同样存在。

待定（首份财报发布前需要决定）：财报前若因数据不足没有建出基线，首份财报后 ANT 只在事件评审有效期内算覆盖，之后要等下一次财报前窗口或人工执行基线刷新。

### 4.4 打分维度（用户 2026-11-26“按建议写入”）

`config/pead/ANT.yaml`：新增年化收入 0.25、推理毛利 0.20、算力费用率 0.15、未来承诺付款 0.15、非 coding 产品收入 0.10、NRR 0.10、年付 10 万美元以上客户数 0.05，合计 1.00。没有“下季指引”一项，首份财报后再定。不手填财季标签；产业链同侪由层配置派生为 GOOG。加载与权重测试通过。

### 4.5 可交易名单、L1 层、风控

- `config/pead.yaml` targets 加 ANT（19 个，未超过日历单次 20 个）；`ai_hardware.yaml` 的 L1_app 加 ANT 及定价机制备注，`private` 只留 OpenAI；`risk.yaml` 登记 `instruments.ANT` 并改写 L1 上限注释（上限 10% 不变）。
- 新增 `tests/test_ant_target_config.py`（5 项），`test_pead_roster` 名单加 ANT。
- 依赖这些配置的测试 34 个文件：419 项通过，25 项失败。同样的 25 项在改动前的提交（`8d1e194`）上也失败；逐条比对失败信息，仅两处文字差异（`ai_hardware.yaml` 的内容哈希随文件变化，该项改动前已与记录值不符；另一处是集合打印顺序）。失败分布：研究关口 14、研究 4、层级复核 3，配置哈希、事件开关、层风险命题、L1 观察器声明各 1。其中层级复核与 L1 观察器声明的用例改动前即红，对本次改动没有检验力。
- 第 3、4 组其余相关测试 11 个文件：210 项通过。

用户 2026-11-26 决定代码先合并、启用留到最后：以上三处配置、`docs/agents/SECTOR_ANALYST.md` 的 L1 描述、`tests/test_ant_target_config.py` 与 `tests/test_pead_roster.py` 的改动单独在分支 `feat/ant-activation`，试运行（16.1）通过后合并（16.2）。

启用后跟随 targets / 层名单自动生效的变化：

| 项 | 变化 |
|---|---|
| `consensus_daily`、`company_financials_weekly`、`company_financials_sec_daily` | 自动纳入 ANT。首份 10-Q 前的结果（失败、隔离或无变化）未验证，启用后在 14.4 核对 |
| `chain_evidence_daily` | 自动纳入 ANT。只处理近 7 天内已确认发布的财报，首份财报前为 `no_print_in_window`，不请求模型；注册类文件不触发它 |
| 风控 | L1 上限开始约束 ANT 实际持仓 |
| 层级与行业 | 层成员出现 ANT，命题证人仍为 ANTHROPIC；ANT 有规范财务数据前不进 L1 截面 |

### 4.6 文档

- `docs/ARCHITECTURE.md` 原本没有 L1 层的描述，只在 §9.2 补了新上市公司“未覆盖”；L1 的层描述在 `docs/agents/SECTOR_ANALYST.md`，已更新成员、读法与 L1 上限行（合计随之为 123%）。该表 L7 行仍是 11-06 规则取消前的 8%，不属本 change，未改。
- `docs/OPERATIONS.md` 新增 §5.1 注册类文件命令，§6 补财季标签命令。
- 命令按写法在工作树运行，数据库、队列、产物目录指向临时位置，用后删除：

| 命令 | 结果 |
|---|---|
| `registration-ingest`（用户提供的首版 S-1） | succeeded，申报日期 10-26 |
| `registration-filings`（含 `--as-of 2026-10-25`） | 返回 1 份；截至 10-25 为空 |
| `registration-backfill` | 工作树没有 `.env`，以 `sec_user_agent_missing` 停止，没有请求 SEC；真实补采见第 2 组“生产写入” |
| `events register` | 建出 `earnings:ANT:FY2026Q4:release` |
| `events label` | 参数通过，临时库没有占位事件故报 `unknown calendar event`；成功路径由 `tests/test_calendar_unlabeled_earnings.py` 覆盖 |

核对中发现文档初稿漏了财季标签命令必填的 `--evidence-json`，已改。经托管队列执行时工作进程自动读取仓库 `.env`；只有绕过队列的隔离运行需要手工导出 `SEC_EDGAR_USER_AGENT`。

## 第 7 组：公司披露指标通路（2026-11-26，7.1–7.4；7.5 未执行）

分支 `feat/ant-sec-routine`，尚未提交与合并；没有发出模型请求，没有写生产库。

### 实现

- 清单 `config/data/disclosure_metrics.yaml`：ANT 23 项，每项带单位、期间类型、定义与定位词。
- 定位、抽取、核验、候选：`pipelines/structured/disclosure_metrics.py`、`agents/disclosure/`、`skills/disclosure-extract/`。
- 确认、驳回、更正、序列：`stores/structured/disclosure_review.py`、`products/company_disclosure_metrics.py`。
- 命令 `ats data disclosure-{extract,candidates,confirm,reject,correct,series}`，说明见 `docs/OPERATIONS.md` §5.2。
- 模型路由新增角色 `disclosure_extract`（`config/settings.yaml`）；`agents/base.py` 未改。

### 测试

- `tests/test_disclosure_metrics.py` 19 项通过：清单加载，片段不含数值记为证据不完整，未披露不生成零值，单位、期间、表格列核验，缓存，确认人留痕，更正保留历史，多版文件取较新值并标记冲突。
- 运维文档一致性两项起初失败（新来源与数据集未登记），补登记后与登记文件、队列失败输出、官方披露、数据层文档测试一起 61 项通过。
- 新增文件的 ruff `F`、`B` 类检查通过。

### 命令行核对

| 命令 | 结果 |
|---|---|
| `disclosure-extract --form S-1 --dry-run`（生产库只读） | succeeded，需 18 次模型请求 |
| `disclosure-extract --form 424B4 --dry-run`（生产库只读） | succeeded，需 19 次模型请求 |
| `disclosure-candidates`、`disclosure-series`（生产库只读） | 空候选、空序列，各指标 `not_extracted` |
| `disclosure-confirm` 不存在的候选（临时库、临时队列） | 经队列执行并返回 `disclosure_candidate_not_found` |

预演后生产库中没有新表。队列核对发现失败命令默认进入 `retry_wait`、最多尝试 3 次，人工确认可能在日后被自动重放，抽取失败也会再次请求模型；已改为 `disclosure-*` 只尝试一次，临时队列复核为 `failed`、1/1 次。

### 离线预演（定位结果，不调模型）

| 文件 | 请求数 | 送入字符 | 全文未定位 |
|---|---|---|---|
| S-1（10-26） | 18 | 119,430 | 推理毛利、未来 12 个月到期承诺、GRR、产品收入、前十大客户占比 |
| 424B4（11-19） | 19 | 132,526 | 推理毛利、GRR、产品收入、前十大客户占比 |

合计 37 次请求；模型返回空内容时底层会重试，单项最多 4 次。

人工查读定位段落得到的待核对事实（以回放后的候选与原文比对为准）：424B4 写明算力是单一共享资源、按总量评估，不按推理与训练拆分，只有按性质列示的算力与基础设施费用，以及按职能列示的营业成本与研发费用。能否用营业成本代理“推理算力”（文稿指标 1a.a）需要用户决定，抽取不做替代。

### 7.5 首轮回放（2026-11-26，用户批准“合并并回放”）

- 提交 `2144a7e` 快进合并到 `feat/provenance-observability`（未推送），重启 dispatcher、serve；`/health` 与 `/dashboard/sources` 返回 200。新来源不在定时任务里。
- 回放前备份生产库：`var/backups/data-before-disclosure-replay-20261126.sqlite`，`quick_check` 通过。
- 先单跑 S-1 的 RPO 一项（1 次请求）核对结果，再跑 S-1 其余（17 次）与 424B4（19 次）。共 37 次抽取请求，与预估一致；无失败指标，日志中未见重试记录。
- 写入：抽取记录 46 条（有读数 29、未披露 8、未定位 9），候选 118 条（S-1 54、424B4 64），审阅记录 0，链接表无变化，没有发布观测。

比对（脚本与清单在主目录 `var/review/ant-disclosure-20261126/`）：

- 118 条候选的数值、期间、期间类型、维度与另行从全文扫描读出的表格行和句子逐项一致，无多无少。
- 收入与算力费用的单季之和等于全年、前九个月、上半年累计；到期分布之和等于合计 319,993 百万美元；两份文件无取值冲突。
- 108 条通过自动核验；10 条证据不完整（数值正确）：到期分布 6 条缺日期依据（`period_unverified`），算力费用累计 4 条取自带增减列的表（`table_column_unverified`）。拟定的更正经同一核验函数试算全部通过，尚未写入。
- 漏抽：10 万美元客户数 2025-03-31 约 400 家，两份文件的该句都不在送给模型的段落里。
- 清单未声明：424B4 写明全口径 900.9 十亿美元承诺中约 451.6 十亿美元在 2030-12-31 前发生。
- 口径：到期表（319,993 百万美元）的采购承诺只含剩余期限超过一年的不可撤销部分；“未来 12 个月 70.7 十亿美元”属于全口径 900.9 十亿美元，不能与到期表混算，第 8 组派生比率须按此取数。

#### 确认与发布（2026-11-26）

- 用户查看按指标与期间整理的清单（`ANT_候选确认.xlsx`，80 行、17 个指标）后在对话中确认全部指标；文件未由用户编辑。确认人记为 `lutong`。
- 发布前备份生产库：`var/backups/data-before-disclosure-publish-20261126.sqlite`，`quick_check` 通过。同一脚本先在该备份的副本上预演并核对通过，生产库未受预演影响。
- 经托管队列执行：更正 10 条（原候选记为驳回并指向新候选，数值与期间不变），确认 118 条；清单中的口径提示作为 `basis_note` 随观测写入。
- 发布后只读核对无问题：观测 118 条、质量状态均为 `accepted`、证据链接由 1,846 增至 1,964；默认序列 80 行，两份文件都有的取 424B4，无冲突；数值与回放时的候选快照逐项一致。
- 覆盖状态：17 个指标已发布，6 个未披露或未定位（推理与训练算力费用、推理毛利率、GRR、产品收入、前十大客户占比）。上述漏抽时点与未声明指标仍未补。
- 脚本与输出在主目录 `var/review/ant-disclosure-20261126/`（`publish.py`、`publish.out`、`verify.py`、`verify.out`）。

## 第 8 组：派生指标与收入序列（2026-11-26）

只读生产库运行，不调模型、不写库（观察器的快照写入在核对脚本里屏蔽）。输出在主目录 `var/review/ant-derived-20261126/`。

### 8.1 派生指标

- 代码 `data/products/company_disclosure_ratios.py`，命令 `ats data disclosure-derived --entity ANT`；口径见设计 D13。
- 测试 `tests/test_disclosure_ratios.py` 11 项：三项比率的正常计算与缺输入、缺项一次列全、不借相邻时点与到期表合计、收入增量非正、第四财季推算、撤回输入后不可计算、命令只读。
- 生产数据读数：只有 1b.b 在 2026-09-30 可计算，0.1464（13.8 × 75% ÷ 70.7），与静态基线一致。
- 其余不可计算：
  - 1a.c：全部承诺合计只有 2026-09-30 一期，缺 2026-06-30。
  - 3a 差距：运行率只发布了 2026-10-31 的 81 十亿美元。原文同句写“较 9 月 30 日增加 10 十亿美元”，9 月 30 日的 71 是两数相减，没有作为观测发布，没有借用。
  - 1b.b 2026-06-30：首版 S-1 的未来 12 个月承诺留空。

### 8.2 前沿实验室收入按来源分开

- 趋势单元加入来源；公司招股书与定期报告的收入与运行率成为独立序列（设计 D14）。
- 回归：6 月 TickerTrends 69.6、7 月 Sacra 65.0 不再连成下降（`tests/test_frontier_labs_revenue_series_split.py`）。
- 修复前后对比（同一生产数据，截止 2026-11-26 12:00 UTC）：

| 项目 | 修复前 | 修复后 |
| --- | --- | --- |
| 收入部分与总判断 | 扩大 | 扩大（未变） |
| OpenAI 最新值 / 来源 | 2026-09 50.0 / TickerTrends | 未变 |
| Anthropic 最新值 / 来源 | 2026-10 80.0 / Sacra | 未变 |
| OpenAI 趋势序列 | 5 点，两个来源混用 | 3 点，Sacra；净变化 +150% 未变 |
| Anthropic 趋势序列 | 7 点，两个来源混用，含 69.6 → 65.0 | 4 点，Sacra；净变化 +789% 未变 |
| 历史观察表 | 12 行 | 7 行；其余在“并列序列”表 |
| 月份缺口提示 | 4–5 个月 | 更多（单一来源披露月份少） |
| 观察器写入证据账本的两条收入读数 | “5 / 7 个披露点” | “3 / 4 个披露点”，数值与方向未变 |

- 冻结测试数据上总状态由“扩大”变为“部分”：OpenAI 两个来源各只有 2 点，按单一来源不能判方向。相应测试断言已改。
- 发现但未处理（改动前就存在）：Sacra 的“2026 年度”收入 16.30 与招股书 2026 年上半年收入 16.286 吻合，疑似把半年数记成全年。
- 相关测试 176 项：175 通过；`test_ai_hardware_l1_declares_data_observer_outside_chain_claims` 失败，它只检查本次未改的层配置。
- 2026-11-26 用户确认上述差异，勾选 8.2。
- 合并进运行分支后，定时运行的观察器会改写两条收入读数的说明文字。2026-11-26 只读核对：合并不增加模型请求。
  - 读取收入数据产品的只有商业化观察器，观察器与报告渲染不调模型。
  - 读数进入证据账本后，由 L1 收入命题的判读引用（取每行前 220 字，缓存键含全文）。这两行约 130 字，末尾带快照编号；11-18 至 11-26 每次采集编号都不同，缓存本来就失效。点数文字随同一次改写生效。
- 另见（改动前就存在，本组未改）：上述快照编号使读数未变时也生成新的事实版本，并让该命题重新判读，与 `config/data/schedules.yaml` 里“读数未变不重复入库”的说明不符。


## 第 9 组：OpenRouter 价格与估算花费份额（2026-11-27，工作树 `feat/ant-sec-routine`）

### 9.1 价格采集

- 隔离库跑了一次真实采集（公开接口 `openrouter.ai/api/v1/models`，不带凭据；未写生产）：列表 477 个条目，记价 450 个（900 条观测，全部 accepted），跳过 19 个别名、8 个价格为 -1 的路由类。
- 与用量的对应：生产库只读核对，2026-11-19 起 7 天用量按"带日期标识 + 路由变体"匹配到价格的 token 占 92.7%，`Other` 桶 5.0%，列表里查不到 2.2%；没有一对多。
- 存储：原件每天约 140 KB（原始响应约 930 KB）；库每天约增 1.0 MB（一年约 0.4 GB）。
- 网页抽查（2026-11-27 约 09:40 北京时间）：

| 模型 | 接口价（输入/输出，USD 每百万 token） | 网页 | 结论 |
| --- | --- | --- | --- |
| Claude Opus 5.5 | 4 / 20 | 首屏与各标准服务商 4 / 20 | 一致 |
| GPT-6.2 Astra | 8 / 40 | 8 / 40 | 一致 |
| Gemini 4 Carbon | 2 / 10 | 2 / 10（标注五折） | 一致 |
| DeepSeek V4.1 Flash 1017 | 高峰 0.30 / 1.20，折周均 0.181 / 0.725 | 原厂行 0.30 / 1.20（抽查时在高峰时段）；首屏 0.036 / 0.50 是最低价服务商 | 与原厂行一致，与首屏不一致 |

- 定向测试 `tests/test_openrouter_pricing.py`；`ats.data.refresh validate` 通过，隔离试跑显示新任务到期可执行。

### 9.2 估算花费份额

- 当前生产用量周在价格采集开始之前，产品按规格返回"无价格数据"；首个可估算周取决于合并时间：11-30 15:45（北京时间）前开始采集，则 11-30 至 12-06 周可估算，预计 12-10 排行入库后出数；晚于此顺延一周。
- 输入占比依据（模型网页 Activity 图上读到的 prompt 与 completion、reasoning token）：Claude Opus 5.5 约 99.2%，GPT-6.2 Astra 约 99.3%，DeepSeek V4.1 Flash 约 98.7%，Gemini 4 Carbon 约 97.4%。暂定 0.99。
- 一次性试算（今天的标价套在 11-16 至 11-22 的用量上，只用于选假设，不入库、不进任何报告）：

| 假设 | Anthropic | OpenAI | Google | DeepSeek |
| --- | --- | --- | --- | --- |
| token 份额（对照） | 4.2% | 4.7% | 2.3% | 27.4% |
| 标价，输入 0.50 | 42.5% | 10.2% | 10.6% | 13.5% |
| 标价，输入 0.95 | 42.9% | 10.3% | 10.6% | 15.7% |
| 标价，输入 0.99 | 42.9% | 10.3% | 10.6% | 16.2% |
| 缓存命中 75%，输入 0.99 | 40.7% | 10.1% | 10.6% | 14.9% |
| 缓存命中 90%，输入 0.99 | 38.6% | 9.8% | 10.5% | 13.6% |

- 输入占比对结果影响很小（Anthropic 变动不到 0.5 个百分点）；是否计缓存影响约 4 个百分点。实现未计缓存。
- 2026-11-27 用户确认：输入占 0.99，不计缓存。勾选 9.2。

### 局限

- 标价不是实付价（缓存、批量、长提示、自带密钥、企业折扣未计）；开源权重模型取原厂端点价，实际路由常走更便宜的服务商。
- 同一天价格改动后又改回原值，库里保留中间值（存储层对相同内容不新增版本）。

### 9.3 文档

`docs/data/L1_OBSERVER_DATA_SOURCES.md` 3.6.1 写明采集口径、估算算法和不能当收入的原因；`STRUCTURED_DATA_OPERATIONS.md` 两张目录表与预算表补行。顺带改正同文件里第 8 组之后已过时的"收入跨来源并成一条序列"三处。

### 测试

相关 11 个测试文件 143 项通过。更早一轮扩大到读取这些配置的 20 个文件时只有两项文档目录一致性失败，补行后通过。

## 第 10 组：前沿评测（2026-11-27，工作树 `feat/ant-sec-routine`，含提前做的 11.1）

### 先看这一条：Artificial Analysis 的网站条款

- 2026-11-27 读到 `artificialanalysis.ai/terms-of-use`（页面标注最后修订 2026-09-15）：网站只许可个人、非商业使用；禁止用软件、自动化代理或脚本向网站发起查询或抓取数据（只对公开搜索引擎有条件例外）。
- 现状：生产采集的 AutomationBench-AA、SciCode、CritPt、MMMU-Pro、Humanity's Last Exam 五项来自该站公开页面（门禁 `ATS_FRONTIER_AI_PUBLIC_TERMS_APPROVED=1`），占来源 `frontier_ai_capability` 4254 条成绩观测中的 2264 条。首版规格要求自动访问碰到已知站点条款限制时关闭。
- 本组检查时，我在读到条款之前用脚本下载过该站若干页面；读到条款后没有再请求它的数据页面。
- 本组未改动现有采集和门禁，去留由用户决定。官方免费接口是否覆盖这些评测与成本未核实（检索到的公开文档摘要只列综合指数、性能与价格；需要用户自行注册密钥后实测；免费档另受数据平台条款约束，有效条文未读到）。

### 10.1 发布日期与旗舰（11.1 提前完成）

- 新增 `config/data/model_releases.yaml`（11-27 当天登记现任旗舰 9 条，见下文“现任旗舰登记”）与 `src/ats/data/model_releases.py`：只有带实验室官方域名 https 公告链接的记录能确认；按 `as_of` 回放，之后登记的不可见、之后的更正回退。
- 采集端不再写发布日期，删掉写死的旗舰模型 ID、名称、别名表与 `ATS_FRONTIER_AI_FLAGSHIP_OVERRIDES`。读取端的发布日期和旗舰只取自登记；未登记的标"发布日期未登记"，旗舰列显示"旗舰未登记"，名单在矩阵的 `unregistered_release_models`、`unregistered_flagship_labs`。
- 库里旧版本不改写（4254 条中 4008 条存着"发布日期 = 成绩日期"），读取端忽略该字段。
- L1 观察器两条能力读数的周期原来取发布日期，改取成绩日期。
- 生产库只读对比（运行中代码 对 工作树代码，同一批数据）：

| 口径 | 当前旗舰矩阵覆盖 | A | B | L1 读数（2026-11） |
| --- | --- | --- | --- | --- |
| 运行中代码 | 80 / 99 | 扩大 | 已跨越 | 外扩 2、跨越 6 |
| 新代码 + 空登记 | 20 / 99 | 同上 | 同上 | 同上 |
| 新代码 + 测试用九条旧旗舰 | 80 / 99 | 同上 | 同上 | 同上 |

- **合并前提**：先登记现任旗舰（11.3 的一部分，需官方链接并经用户确认）。否则当前旗舰矩阵有数的格子从 80 降到 20；空登记下 753 个模型标"未登记"。11-27 已登记现任旗舰，合并后的覆盖见下文（合并线上分支后为 49 / 99）。
- 合并前发现并修复的读取问题（取代原“一次性影响”说明）：线上分支同日合入了版本去重（`RevisionRule`），未变化的成绩记 `unchanged`；序列维度去掉发布日期后，只有成绩变化或补上成本时才写新版本，且落在新序列，旧序列的值仍会出现在最新值读取里（成绩下调时旧高分可能继续参与 A/B）。现在最新值读取会丢弃已有更晚读数的旧序列行，带历史版本的查询不变。用保存的两份真实文件先后跑线上代码与合并后代码（临时库）：线上代码写 27 条；合并后代码 18 条补成本写新版本、9 条 `unchanged`；修复前读出 45 行（18 个评测重复），修复后 27 行、0 重复，覆盖 11、A 扩张、B 跨越不变。

### 10.2 成本字段（未完成，不勾选）

- **AA 页面做不到**：评测页的服务端数据里只有 token 数和单价，"每任务成本"数据集是空的，页面上的成本在浏览器端另行生成（页面还加载一份混淆过的数据文件，未解码）。用 token 数乘单价补算违反规格。模型页公布的只有"智能指数"整套成本（约 28 个模型），不是单项评测成本。按上一节条款，也不建议再扩大该站抓取。
- 已实现：非 AA 来源公开的成本随同一条成绩保存（数值、USD、`per_task` / `full_evaluation`、来源链接），读取端给 `cost_value` 等字段。

| 来源 | 核对对象（2026-11-27 匿名下载的公开文件） | 结果 |
| --- | --- | --- |
| Terminal-Bench-Science | 17 行 `total_cost_usd` | 17 行解析并保留，数值与文件一致 |
| OSWorld 2.0 | 56 行中 1 行有 `costPerTaskUsd` | 该行解析并保留，数值一致 |
| Terminal-Bench 4（Harbor） | 未做 | 只有固定样本测试。带公开 apikey 请求榜单接口的命令被会话权限分类器拒绝，没有换办法绕过 |

- OSWorld 另有 27 行 `estimatedCostUsd`（估算值），按"不用估算填充"未采用；这是我的判断，可改。
- 以上是与来源数据文件核对，没有逐项做网页目视抽查。成本只随新采集写入，现有库内记录没有成本。

### 10.3 新评测可得性检查（2026-11-27，用户当天决定）

| 评测 | 免费公开出口 | 覆盖与历史 | 版本、单位 | 使用条款 | 建议 |
| --- | --- | --- | --- | --- | --- |
| Epoch 能力指数 | `epoch.ai/data/eci_scores.csv` | 258 行，含置信区间；2023-02-24 至 2026-11-17；Anthropic 27 条（Fable 5.2 173.4） | 指数分；据二手来源称 11-04 改为贝叶斯方法（未核实） | CC BY 4.0（下载包内说明） | **接入** |
| AA 智能指数 v5.0.2 | AA 页面 | 默认只给 156 个中的 28 个，当前快照；Anthropic 4 个 | 指数分，九个子项 | 网站条款禁止脚本抓取 | 页面不接；**经官方免费接口接入**（见 10.4 续） |
| GDPval-AA v2.1 | AA 页面 | 320 个中的 27 个，快照；Anthropic 6 个 | Elo；页面标 Legacy | 同上 | 未覆盖（接口仅付费档含单项分数） |
| Harvey LAB-AA v1.1 | AA 页面（题库私有） | 48 个中的 27 个；Anthropic 5 个 | 0–1 比例 | 同上 | 未覆盖（接口仅付费档含单项分数） |
| APEX-Agents-AA | AA 页面 | 34 个中的 27 个，20 个已弃用；Anthropic 只到 4.6 | 无版本号 | 同上 | 未覆盖（接口仅付费档含单项分数；页面数据过期） |
| SWE-bench Pro | Scale Labs 页面内嵌数据 | 公开集 25、私有集 14 条；最新 2026-07-09；Anthropic 最新 Opus 4.6（04-08） | 百分比；公开、私有两组 | 未查到 | 未覆盖（停更，无 Claude 5.x） |
| SemiAnalysis GDPx v1.0 | 只有网页榜单，未见数据出口 | 默认 11 / 26 个模型，带每任务成本 | 百分比 | 条款（2026-11-11 生效）把交易或投资活动列为须书面授权的商业用途 | **未覆盖（待书面授权）** |

- 非百分比单位的评测接入时要放开现有 `[0, 100]` / `percent` 的取值约束。
- 现有已采集的 SciCode（页面另标 Under review）、CritPt、Humanity's Last Exam 在 AA 页面上也标为 Legacy。

用户决定（2026-11-27）："Epoch 和 SemiAnalysis GDPx 只要技术上可行，就都接入。"其余评测按上表不接。

- GDPx 没有接入，也没有写适配器。网页榜单技术上读得到，但 [条款](https://gdpx.semianalysis.com/terms) 第 3 节规定：未经 SemiAnalysis 另签书面许可，不得用于任何商业用途，交易或投资活动在列举之内；咨询地址 sales@semianalysis.com。规格要求未通过检查的评测登记"未覆盖"并写明原因，此条即登记。取得书面许可后再做适配器。

### 10.4 Epoch 能力指数（用户 2026-11-27 验收通过）

- 新来源 `epoch_capabilities_index` / 数据集 `epoch_capabilities_index_models` / 指标 `ai.epoch.capabilities_index`，周任务 `epoch_capabilities_index_p7d_ingest`（07:40 UTC）；读取入口 `epoch_capability_index`。口径见 `docs/data/L1_OBSERVER_DATA_SOURCES.md` 3.7.1。
- 许可：ECI 页面写明 CC BY 4.0，须署名。
- 真实文件采进隔离库（未写生产）：258 个模型全部接受、0 隔离；同日再采为 `no_change`。180 个模型归到九家中的八家（文件里没有腾讯）。发布登记为空，所以发布日期全部显示未登记。
- 网页抽查（2026-11-27，`epoch.ai/eci` 排行榜）：前 12 名的顺序、取整后的指数与可信区间全部一致。
- 读数时要注意：第一名 Claude Fable 5.2 为 173.40 [170.04, 177.22]，第二名 GPT-6.2 Astra 为 172.82 [169.37, 176.94]，区间大幅重叠，不能据此断言领先。
- 开发中发现并修掉一处读取错误：可信区间取错存储字段名而显示为空，隔离库实采时发现，已补断言。
- 历史：快照从首次采集开始；文件里带日期的旧模型一并在每个快照里。

### 10.4 续：Artificial Analysis 免费接口与 GDPx 复核（2026-11-27）

用户要求："1.AA 智能指数、GDPval-AA、Harvey LAB-AA、APEX-Agents-AA， 接入。 2. SemiAnalysis GDPx， 既然能读网页，能否采集时调起浏览器（playwright）的方式， 采集数据。 我们只做科研，不用于商业同途。"

**接口分档**（接口文档与定价页）：免费档含模型身份、综合指数、能力指数、输入输出单价、中位性能、智能指数成本，每天 100 次；单项评测分数只在付费的 Pro 档（500 次/天），价格需登录查看。

**数据条款 v1.1（2026-08-19，覆盖免费档）**：§1.7 内部使用包含本人研究与决策；§2.3 免费档可内部使用、分享图表、简短引用并署名；§2.6(d) 未经书面同意不得用数据开发、训练或改进任何 AI 系统；§11.7 终止后 30 天内删除原始数据。§2.6(d) 措辞很宽，是否限制把数值放进模型提示词没有写明，因此本来源不接任何模型任务。以上是我对条款文字的理解。

**已接入**：来源 `artificial_analysis_indices` / 数据集 `artificial_analysis_model_indices` / 指标 `ai.aa.*` 九个，周任务 `artificial_analysis_indices_p7d_ingest`（07:50 UTC），读取入口 `artificial_analysis_model_indices`。使用项目 `.env` 里已有的密钥。

- 隔离库实采（未写生产）：列表 767 个模型，其中 173 个有至少一项数值、157 个有智能指数、141 个有每任务成本；1395 条全部接受、0 隔离；同日再采 `no_change`；九家实验室都有记录；落盘文件中不含密钥。
- 核对：接口值与官网数据接口介绍页上展示的三个值一致（Claude Opus 5.5 59.1、GPT-6 Astra 56.9、Gemini 3.8 Flash high 30.7）。**没有做榜单逐项网页抽查**：网站条款禁止自动化读取，需用户人工抽查。
- 与 10.2 的关系：智能指数的每任务成本现在有合规来源；单项评测成本仍没有，10.2 不勾选。
- 密钥读取改为 `Secrets.artificial_analysis_api_key`（环境变量或 `.env`），定时任务不需要改 plist。

**未接入 GDPval-AA、Harvey LAB-AA、APEX-Agents-AA**：免费档不含，付费订阅须用户决定。接口示例里 `apex_agents_aa` 为空，订阅后覆盖多少没有核实。

用户决定（2026-11-27）："先只用免费部分"。不订阅 Pro，这三项登记为"未覆盖（付费档未订阅）"。现有靠页面采集的五项 AA 评测因此没有免费的合规替代，去留另行决定。

接入后复跑：读取相关配置与文档的 50 个测试文件 771 项通过、3 项跳过、5 项失败（与上文改动前就失败的是同一批）。

**GDPx 不做浏览器采集**：[条款](https://gdpx.semianalysis.com/terms)（2026-11-11 生效）§1 把抓取取得的数据同样算作 GDPx Results；§2 只许可个人、学术等非商业目的的访问查看与引用；§3 要求任何商业目的另签书面许可，交易或投资活动列在其中，商业目的的定义包含为自己取得直接或间接利益。条款没有单独禁止自动访问，限制在用途上，换成浏览器采集不改变用途；本系统的数据服务于交易决策。维持"未覆盖（待书面授权）"。

### 10.4 抽查（2026-11-27）

用户要求："抽查验收 AA 和 Epoch，登记现任旗舰模型。"两个来源都用隔离库（未写生产）。

| 核对项 | Epoch | Artificial Analysis |
| --- | --- | --- |
| 读取结果对采集时保存的来源响应，独立重读逐项比对 | 当天重新实采 258 条；258 个模型、1290 个字段，0 处不符 | 767 个来源模型、173 个结果行、1557 个字段（1395 个有值），0 处不符 |
| 对公开网页 | `epoch.ai/eci` 展开后的完整排行榜：258 行名称与取整指数全部一致，256 个可信区间全部一致 | 没有读榜单页面（网站条款禁止自动化读取） |
| 对公开引用 | — | 官网数据接口介绍页的三个值一致；Google 11-18 公告写 Gemini 4 Neon（xhigh）61 分、总排名第 3，我方 61.5、第 3。分值差 0.5，是取整方式还是数值后续更新无法确认 |

- 网页榜单表格中间多出一行重复的表头；起初按行号比对时因此差一位，数据行本身一一对应。
- Artificial Analysis 的榜单逐项目视核对只能由人做。可抽看三个值：Claude Fable 5.2 (Max) 64.8、GPT-6.2 Astra (Max) 62.2、Gemini 4 Neon (Xhigh) 61.5。
- 结论：两个适配器读出的值与来源一致。
- 验收：用户 2026-11-27 看过上述结果（含 Artificial Analysis 榜单页未逐项网页核对）后回复"通过，勾选"，10.4 据此勾选。范围是 Epoch 与 AA 免费接口两个适配器；GDPx（待书面授权）和 GDPval-AA、Harvey LAB-AA、APEX-Agents-AA（付费档未订阅）仍是"未覆盖"。

### 现任旗舰登记（11.3 的一部分，2026-11-27）

登记 9 条已确认记录（`config/data/model_releases.yaml`，登记时间 2026-11-27T07:31:33Z）。公告日期在各自官方域名页面核对（OpenAI 取官网新闻订阅源时间，Moonshot 取其官方论坛公告帖时间）。用户在对话中逐项选定。

| 实验室 | 旗舰 | 发布日期 | 备注 |
| --- | --- | --- | --- |
| OpenAI | GPT-6.2 Astra | 11-17 | |
| Anthropic | Claude Fable 5.2 | 11-09 | |
| Google | Gemini 4 Carbon | 11-10 | 取全面开放日（10-28 限量开放）；11-18 的 Neon 定位低于 Carbon |
| xAI | Grok 4.7 | 09-21 | |
| DeepSeek | V4.1 Flash 1017 | 10-17 | 与 09-10 初版分开；V4.1-Pro 未发布 |
| Moonshot | Kimi K3.1 Pro | 10-23 | UTC；北京时间 10-24 |
| 腾讯 | Hy4 | 11-04 | |
| 智谱 | GLM-5.4 | 11-23 | 只向编程套餐开放，API 待安全评估 |
| 阿里 | Qwen4-Max | 11-16 | |

- 按 11-26 时点回放，九家都显示"未登记"（登记时间生效规则）。
- 隔离库读取：AA 匹配到八家旗舰（缺 GLM-5.4），Epoch 匹配到六家（缺腾讯、智谱、阿里）。
- 生产库只读试算，同一批数据：

| 口径 | 矩阵覆盖 | OpenAI | Anthropic | Google | xAI | DeepSeek | Moonshot | 腾讯 | 智谱 | 阿里 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 运行中代码 | 79 / 99 | 11 | 10 | 10 | 7 | 9 | 11 | 2 | 9 | 10 |
| 新代码 + 现任九家 | 50 / 99 | 5 | 7 | 4 | 8 | 8 | 9 | 3 | 2 | 4 |

- A、B 各评测状态与 L1 两条读数（2026-11：外扩 2、跨越 6）两种口径完全相同。覆盖下降是因为多数评测还没测到新模型。
- 合并线上分支后复算（同一批生产数据，只读）：49 / 99，xAI 由 8 降到 7，其余八家与上表相同。原因是线上分支的 Toolathlon 序列起点过滤排除了一条 Verified 发布前的 xAI 存档成绩，原先被“最近评测版本”回退填进了矩阵；关掉该过滤即回到 50。运行中代码仍为 79 / 99，A、B 与 L1 读数相同。
- 合并后复跑：读取相关配置与文档的 50 个测试文件加线上分支带来的 3 个测试文件，819 项通过、3 项跳过、5 项失败（同下文改动前就失败的一批）。
- 向用户提问时第一问写的"约 57/99"有误：那是智谱仍用 GLM-5.3 时的数；按选定组合是 50/99（第三问写明选 5.4 再少 7 格）。
- 登记后复跑读取发布登记的 9 个测试文件：137 项通过。
- 11.3 要求的近 12 个月历史发布尚未登记，不勾选。

### 另见（改动前就存在，本组未改）

- 前沿评测任务报"成功"，但 `route_errors` 里一直有 LiveBench 404 和 Toolathlon 解析漂移；两项最后一条数据停在 2026-10-16。
- Terminal-Bench-Science 解析把模型发布日期当作成绩日期。
- OSWorld 同一模型同一日期的多种配置只保留第一条（保存的文件 50 行成绩落成 10 条记录）。

### 测试

`tests/test_model_releases.py` 覆盖"发布日期不等于成绩日期"、"候选不能用于计时"、"更正后按旧时点回放"。相关 17 个测试文件（含文档一致性）238 项通过；新文件 ruff 无报错。

接入 Epoch 后复跑：与两部分改动直接相关的 20 个测试文件 292 项通过。其余读取这些配置的 29 个文件 465 项通过、3 项跳过、5 项失败（`test_factset_earnings_insight.py` 4 项、`test_anthropic_consumer_boundaries.py` 1 项）；导出改动前的提交单独运行，这 5 项同样失败。

## 第 11 组：模型发布登记（11.2、11.3，2026-11-27 调研，未改代码、未写登记、未勾选）

### 11.2 只靠信息简报能否发现模型发布（生产库只读）

- 事件成分从 11-24 起才有，11-24 至 11-26 共 398 条，其中 24 条点名某家实验室，没有一条是模型发布。
- 11-07 以来的简报没有提到任何一家的现任旗舰。11-01 以来入库文档（761 份）和候选标题（4417 条）里也没有出现这些型号名。
- 同时含实验室名和发布类词的 21 条标题里，只有 1 条是模型发布（11-09，Anthropic 升级 Fable、Mythos，来源 `ibkr_news`）。
- 推测原因：简报按持仓标的生成，实验室发布只有影响到某只股票才进简报；成分技能要求例行产品消息不出成分。
- 结论：按现规格只从简报提候选，几乎不会产生候选。

另一个现成来源：每天已采集的 OpenRouter 模型清单（带上架时间）。读 11-27 保存的清单，近 60 天九家实验室新上架 41 条，合并批量与 pro 变体后约 20 个型号。登记的现任旗舰里有 8 个发布日落在该窗口，其中 7 个已上架且上架日期与登记日期一致，缺 GLM-5.4（只向编程套餐开放）。xAI 现任旗舰发布早于窗口，本次没有核对。

| 方案 | 做法 | 模型费用与提示词 | 漏报 | 规格 |
| --- | --- | --- | --- | --- |
| 甲（建议） | 用 OpenRouter 新上架型号生成候选，你确认时补官方链接与日期 | 无费用，不动提示词 | 不上 OpenRouter 或晚上架的（本次 GLM-5.4） | 需改"简报提出候选"一条 |
| 乙 | 甲 + 简报评级请求里加"是否模型发布"字段 | 不增加请求数，改动已验收的提示词 | 同甲，简报补充很少 | 保留原条并加来源 |
| 丙 | 只按原规格从简报提候选 | 同乙 | 按实测几乎全部漏掉 | 不改 |

三种方案都要建候选队列和确认命令。OpenRouter 上架日只作线索，发布日期仍以官方公告为准。

### 11.3 近 12 个月通用旗舰发布（待你确认）

拟用的登记规则：

1. 日期取任何人都能用的第一天：公开预览算，受邀或限量预览不算（沿用 Gemini 4 Carbon 记 11-10 的做法）。
2. 通用旗舰指当天该实验室公开可用的最高档通用模型；低于仍在售更高档位的新版本不登记。
3. 同一型号从公开预览转正式版，只登记第一次。

下表为拟登记项（不含已登记的九个现任旗舰）。xAI 官网拒绝自动读取，相关日期来自搜索结果。

| 实验室 | 型号 | 发布日期 | 官方链接 | 需要你看的点 |
| --- | --- | --- | --- | --- |
| OpenAI | GPT-5.2 | 2025-12-11 | https://openai.com/index/introducing-gpt-5-2/ | |
| OpenAI | GPT-5.4 | 03-05 | https://openai.com/index/introducing-gpt-5-4/ | |
| OpenAI | GPT-5.5 | 04-23 | https://openai.com/index/introducing-gpt-5-5/ | API 04-24 |
| OpenAI | GPT-5.6 Sol | 07-09 | https://openai.com/index/gpt-5-6/ | 06-26 限量预览不算 |
| OpenAI | GPT-6 Astra | 09-03 | https://openai.com/index/gpt-6-astra/ | 页面不印日期（取 RSS）；当天只向限量组织开放，随后几天放开，确切放开日未从官方页确认 |
| Anthropic | Claude Opus 4.6 | 02-05 | https://www.anthropic.com/news/claude-opus-4-6 | |
| Anthropic | Claude Opus 4.7 | 04-16 | https://www.anthropic.com/news/claude-opus-4-7 | 公告称低于限量开放的 Mythos Preview |
| Anthropic | Claude Opus 4.8 | 05-28 | https://www.anthropic.com/news/claude-opus-4-8 | |
| Anthropic | Claude Fable 5 | 06-09 | https://www.anthropic.com/news/claude-fable-5-mythos-5 | 06-12 暂停访问，07-01 恢复 |
| Anthropic | Claude Fable 5.1 | 09-01 | https://www.anthropic.com/claude-fable-and-mythos-5-1 | 公告页只写 9 月，日期取 https://support.claude.com/en/articles/12138966-release-notes |
| Google | Gemini 3.1 Pro | 02-19 | https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-1-pro/ | 公开预览 |
| Google | Gemini 4 Argon | 10-13 | https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-4-argon/ | |
| DeepSeek | V3.2 | 2025-12-01 | https://api-docs.deepseek.com/news/news251201/ | |
| DeepSeek | V4 Pro（预览） | 04-24 | https://api-docs.deepseek.com/news/news260424/ | 08-13 正式版按规则 3 不另登 |
| DeepSeek | V4.1 Flash | 09-10 | https://api-docs.deepseek.com/news/news260910/ | Flash 线；与现任 1017 版按旗舰登记的做法一致 |
| Moonshot | Kimi K2.5 | 01-27 | https://www.kimi.com/en/blog/kimi-k2-5 | |
| Moonshot | Kimi K2.6 | 04-20 | https://www.kimi.com/en/blog/kimi-k2-6 | |
| Moonshot | Kimi K3 | 07-16 | https://www.kimi.com/en/blog/kimi-k3 | |
| 腾讯 | Hy3（预览） | 04-24 | https://www.tencent.com/tencent-unveils-hy3-preview-model-enhances-agent-capabilities-and-real-world-usability/ | 07-06 正式版按规则 3 不另登 |
| 智谱 | GLM-4.7 | 2025-12-22 | https://docs.z.ai/guides/llm/glm-4.7 | |
| 智谱 | GLM-5 | 02-12 | https://docs.z.ai/guides/llm/glm-5 | |
| 智谱 | GLM-5.1 | 04-07 | https://docs.z.ai/guides/llm/glm-5.1 | |
| 智谱 | GLM-5.2 | 06-16 | https://docs.z.ai/guides/llm/glm-5.2.md | |
| 智谱 | GLM-5.3 | 08-18 | https://docs.z.ai/guides/llm/glm-5.3.md | Epoch 记 08-14 |
| 阿里 | Qwen3.5 | 02-16 | https://qwen.ai/blog?id=qwen3.5 | |
| 阿里 | Qwen3.6-Plus | 04-02 | https://qwen.ai/blog?id=qwen3.6 | |
| 阿里 | Qwen3.7-Max | 05-20 | https://qwen.ai/blog?id=qwen3.7 | |
| 阿里 | Qwen3.8-Max | 08-03 | https://qwen.ai/blog?id=qwen3.8 | 百炼清单记 08-02 |

另需你决定的项：

| 型号 | 问题 | 建议 |
| --- | --- | --- |
| Claude Opus 5（07-24，https://www.anthropic.com/news/claude-opus-5） | 低于在售的 Fable 5 | 不登记 |
| Claude Opus 5.5（09-22，https://www.anthropic.com/claude-opus-5-5） | 水平接近 Fable 5.1，档位名低于 Fable | 不登记 |
| Gemini 3.5 Flash（05-19，https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-5/） | 公告称其代理与编码能力最强，但属 Flash 线；未查到 3.5 Pro 发布 | 按规则 2 不登记 |
| Qwen3.6-Max-Preview（约 04-18，https://qwen.ai/blog?id=qwen3.6-max-preview） | 日期未在浏览器核实；百炼清单记 04-14 | 核实日期后再登记 |
| Grok 4.5（https://x.ai/news/grok-4-5） | 日期冲突：07-08、07-14、07-16 | 你打开页面确认 |
| Grok 4.6（08-12，https://x.ai/news/grok-4-6） | 我读不到页面 | 你打开页面确认 |
| Grok 4.20（约 02 至 03 月）、Grok 4.3 Beta（04-17） | 没找到官方公告页 | 保持候选，不用于计时 |
| Claude Opus 4.5（2025-11-24）、Gemini 3 Pro（2025-11-18） | 早于 12 个月窗口几天，是窗口起点时的现任旗舰 | 建议一起登记，回放更完整 |

### 11.2 补充调研：OpenRouter 与第三方跟踪站（2026-11-27，只读，0 次模型请求）

用户要求优先用 OpenRouter 新上架模型，或跟踪大模型进展的第三方资讯站。

三个已接入来源读 11-27 保存的生产原文件，与现任 9 个和上表 28 个型号比对（OpenRouter 取上架时间的 UTC 日期，同型号取最早）：

| 来源 | 现任 9 个：找到 / 日期一致 | 待登记 28 个：找到 / 一致 / 相差不超过 1 天 |
| --- | --- | --- |
| OpenRouter 模型清单（每日） | 8 / 8 | 28 / 19 / 26 |
| AA 模型接口（每周） | 8 / 6 | 26 / 22 / 25 |
| Epoch 能力指数（每周） | 6 / 6 | 26 / 20 / 24 |

- 三者都没有 GLM-5.4。OpenRouter 超过 1 天的两项（Hy3、Qwen3.8-Max）是预览版或早期版本已下架，清单只剩后续版本；每日保存快照后，向前发现不受影响。
- 机械去重（跳过别名与 `-latest`，合并 `:batch`、`:free`）按这份清单回放：09-28 起九家 24 个候选，11-01 起 14 个，其中 5 个是已登记的现任旗舰。

第三方跟踪站（用网页读取工具读页面，所得是页面摘述；未下载数据文件，条款页未读）：

| 站点 | 读到的情况 |
| --- | --- |
| [models.dev](https://github.com/anomalyco/models.dev) | 社区提交维护；有 JSON 接口和 `release_date` 字段，无公告链接字段；仓库 MIT 许可，数据许可未见单独说明；覆盖与新鲜度未测 |
| [llm-stats](https://llm-stats.com/llm-updates) | 自称每小时更新并人工核对；页面无导出（另有接口页未读）；读到的最新条目 11-20 |
| [DemandSphere](https://www.demandsphere.com/research/ai-frontier-model-tracker/changelog) | 公司手工维护的变更日志；称有 JSON 与 RSS，地址和许可未核实；读到的最新条目 11-22 |
| [LLM Gateway](https://llmgateway.io/timeline) | 页面标注 11-24 更新；无导出；没有 GLM-5.4 |
| [LLM Reference](https://www.llmreference.com/changelog) | 只有月度计数 |
| aireleasetracker.com | 连接两次中断，未读到 |

对 11.3 清单有影响的发现（均待用户判定，上表未改）：

- GLM-5：三个来源都记 02-11（OpenRouter 02-11 16:59 UTC），上表官方页日期 02-12。
- Qwen3.7-Max：Epoch、AA 记 05-19，OpenRouter 05-21，官方页 05-20。
- GPT-6 Astra：OpenRouter 上架 09-04，Epoch、AA 记 09-03。
- Grok 4.5、4.6：三个来源一致，为 07-08、08-12。Grok 4.20（Epoch 02-17、OpenRouter 03-31）、Grok 4.3（OpenRouter、AA 04-30）仍无官方公告页。
- Qwen3.6-Max-Preview：AA 记 04-20，与百炼清单 04-14、此前的约 04-18 都不同。
- DeepSeek V4.1 Flash（09-10）：当时 V4 Pro 仍在售，按规则 2 字面不应登记，与已确认的现任 1017 版处理冲突。

### 11.2 实现与演练（2026-11-27，工作树，未合并；未写生产库，0 次模型请求）

用户决定："按此实现"（OpenRouter 出候选、用户确认）。

实现：
- `ats.data.model_release_discovery` 从每天保存的清单读时计算候选；基线 2026-11-27 与九家实验室前缀写在 `model_releases.yaml` 的 `discovery`。
- 命令 `ats data model-release-candidates | -confirm | -dismiss | -add`。确认与手工添加在 `model_releases.yaml` 末尾追加并先过登记表校验；忽略写 `model_release_dismissed.yaml`。
- 每日数据采集日报在有待确认候选时列出（最多 10 个型号名）；读取失败或没有基线清单时写明原因。

演练（真实清单，隔离库与配置副本）：11-27 保存的清单中，上架早于 11-01 的 435 条作为基线日快照，全部 477 条作为次日快照，经定价采集管道入库。
- 查看：9 个候选，即 11-01 起的 14 个减去 5 个已登记旗舰。
- 确认 `openai/gpt-6.2-sol` 并以 `-pro` 作别名、忽略两个：剩 5 个；日报段落列出这 5 个。
- 手工添加非官方链接被拒，文件未变。
- 确认时用的公告链接是演练占位值，只写进配置副本。

生产库只读（本工作树的配置）：清单快照只有 11-27，待确认 0 个，日报不加段落。合并后首个出现新型号的日子需只读核对日报内容。

测试：`tests/test_model_release_discovery.py` 20 项、`tests/test_collection_alerts.py` 新增 1 项。读到本次改动的 23 个测试文件 327 通过、1 失败（`test_anthropic_consumer_boundaries`，改动前就失败）。新文件 ruff 无报告。

已知局限：清单不收录的发布（如 GLM-5.4）要手工添加；基线日以后实验室补挂的旧型号也会出现一次，忽略即可。

### 11.3 历史发布登记（2026-11-27，用户确认："11.3 按建议"）

登记 35 条：已确认 32 条（上表 28 条、Grok 4.5 与 4.6、Claude Opus 4.5、Gemini 3 Pro），待定 3 条（Grok 4.20、Grok 4.3、Qwen3.6-Max-Preview，不计时）。与上表不同的两处按用户判定：GPT-6 Astra 记 09-04，GLM-5 记 02-11。不登记：Claude Opus 5、Opus 5.5、Gemini 3.5 Flash。连同现任 9 条，登记表共 44 条；九家现任旗舰与登记前相同。登记口径四条写在 `model_releases.yaml` 文件头。

公告链接核对：
- 32 条已确认记录的链接都在各实验室自己的域名上（登记表校验通过）。
- Grok 4.5、4.6：x.ai 拒绝自动读取，页面没有打开过；日期取 OpenRouter、Epoch、AA 一致值。
- Claude Opus 4.5（页面印 Nov 24, 2025）、Gemini 3 Pro（页面印 Nov 18, 2025，公开预览）本次读页面补核。
- DeepSeek V3.2（12-01）、智谱 GLM-4.7、5.1、5.2、5.3（发布说明页日期一致）、腾讯 Hy3 预览（内置浏览器读到 April 24, 2026）本次复读一致。
- Kimi K2.5、K2.6：页面可打开，正文没有印日期；01-27、04-20 与 OpenRouter、Epoch、AA 一致。
- 其余链接沿用本日调研记录。

生产库只读核对（成绩型号名匹配到登记记录）：32 条新增已确认记录各匹配到至少一个来源叫法；逐条看过匹配结果，除下面两项外没有指向别的型号或版本：
- DeepSeek V4 Pro：来源把 0813 版成绩列在 `deepseek-v4-pro` 名下，会按预览日 04-24 标注。
- Qwen3.8-Max：来源把 0902 版成绩列在 `qwen3.8-max` 名下，会按 08-03 标注。

这两项会让对应版本的发布日期偏早，影响领先窗口计算；本次未改匹配逻辑，留到 `ant-thesis-monitor` 定领先窗口口径时处理。

相关测试 14 个文件 237 通过、1 失败（`test_anthropic_consumer_boundaries`，改动前就失败）。

## 第 12 组：GPU 租赁价格来源调研（12.1，2026-11-27，待你决定；未实现 12.2）

### 免费来源

| 来源 | 型号与价格形态 | 免费历史 | 取数与条款 | 可追溯性 | 结论 |
| --- | --- | --- | --- | --- | --- |
| [GetDeploying 周度数据集](https://getdeploying.com/dataset/gpu-prices) | H100、H200、B200、GB200、A100 等 115 型号；各供应商挂牌价的中位数，带租赁形态列（文件内是否含现货与预订行未核实） | 近 53 周；首周未标；07-30 前每周只采一次，趋势页称早期手工维护、为近似值 | CSV、JSON，无需密钥；文件按 CC BY 4.0 发布，数据页带脚本读取示例，robots 未禁该目录。[站点条款](https://getdeploying.com/terms)禁止未经同意抓取站内内容，且称许可不扩大自动访问权限，每周自动取文件是否允许条款未说清 | 只有汇总值与供应商数；逐供应商明细要付费接口 | 建议主用 |
| [Computable GPU Index](https://github.com/getcomputable/gpu-index) | H100、H200、B200、B300；29 家供应商面板的按需挂牌价 | 实时接口 90 天；更早数据称在归档文件，未核实 | 无密钥接口，15 分钟一次；数据 [CC BY-NC 4.0](https://github.com/getcomputable/gpu-index/blob/main/LICENSE-DATA.md)（限非商业），用于金融产品或商业定价风控系统另需书面许可 | 最好：代码公开、逐供应商回执、可复算、已发布值不改。但方法版本 3 个月内多次变更（09-03 v8 到 v10，09-15 与 10-15 之间到 v16），接口把各版本拼在一条序列；项目新，运营方同时做算力撮合 | 备选 |
| [Ornn](https://data.ornn.com/markets) | H100、H200、B200、B300、A100 等；成交价日结 | 3 个月日频（H100 自 08-28 起 91 点） | 无密钥 JSON，说明页公开邀请取数、robots 放行；[条款](https://data.ornn.com/terms)限内部使用，禁止未经书面授权的抓取和缓存 | 方法公开；供应商与成交明细不公开；运营方关联公司出售算力 | 拿到书面确认前不接 |
| [Vast.ai](https://vast.ai/pricing.md) | 市场挂牌价 | 90 天日中位数 | [条款](https://vast.ai/terms)禁止自动采集、存储和用于指数 | 单一市场 | 不接 |
| [SemiAnalysis 免费页](https://semianalysis.com/gpu-pricing-index/) | H100、A100、B200 综合指数 | 页面历史表自 2023 年 | [指数专门条款](https://semianalysis.com/gpu-pricing-index-terms/)（11-27 读取）：自动或重复采集、存入数据库或数据管道、纳入定期出版物，均需书面许可；一次性研究笔记可截图或引用个别数值并署名 | 方法为综合指数 | 不接 |
| [Silicon Data 免费档](https://www.silicondata.com/pricing) | H100 等指数 | 30 天，只能网页看 | 接口属付费档；[条款](https://www.silicondata.com/terms-of-use)禁止未经同意存库 | 指数 | 不接 |
| [Azure Retail Prices](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices) | 单一云厂商的挂牌价与现货价 | 无历史查询，需从现在积累 | 无需认证；使用条款未读 | 官方价目 | 不接：只代表一家超大云挂牌价 |
| [AWS 价目与现货历史](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/using-the-aws-price-list-bulk-api.md) | 单一云厂商 | 现货 90 天 | 文档要求账户授权 | 官方价目 | 不接：需要账号 |
| [Lambda](https://lambda.com/pricing)、[SF Compute](https://sfcompute.com/legal/terms-of-service) | 单家挂牌价或撮合市场 | 无 | 无公开接口；SF Compute 条款禁止复制市场数据 | 单家 | 不接 |
| AI Compute Tracker、fabryka | — | — | 前者两次连接中断，后者返回 402 | — | 未能核查 |
| data.getcomputable.com 根地址 | Computable 归档 | — | 根地址返回 404 | — | 归档文件未核实 |

同期 H100 读数相差很大，说明不同来源不能拼接：GetDeploying 周中位挂牌价 4.03（11-23 当周）、Computable 按需面板 3.80（11-27）、Ornn 成交价 3.19（11-26）、Silicon Data 指数 3.07（11-26，同页另一处写 2.53），单位均为美元每 GPU 小时。

### 付费选项

| 来源 | 价格 | 覆盖 |
| --- | --- | --- |
| Ornn Premium | 500 美元/月 | 成交价日频全历史；小时数据在更高档，价格未读 |
| Silicon Data Pro | 998 美元/月 | 指数全历史与接口；对外再分发另授权 |
| SemiAnalysis GPU Pricing API | 未公布 | 164 个以上型号、9 年以上、每小时 |
| GetDeploying API | 499 美元/月或 4990 美元/年 | 逐供应商明细、日频 |
| Computable、Vast.ai 数据许可 | 未公布，邮件洽询 | 商业使用授权 |

### 建议

主用 GetDeploying 周度数据集，只取按需价：许可对用途限制最少，接入当天就有约 12 个月历史可算趋势。代价是它是挂牌价中位数，供应商进出会改变读数，运营者是个人。Computable 的可追溯性更好，但许可限非商业（本系统读数最终影响真实交易决策，是否算非商业条款没有说清），且方法版本变更频繁，按同一版本算趋势目前凑不满 3 个月。接入时先取一次周度文件，核对列、租赁形态和首周日期，再请你抽查验收。

**决定**：2026-11-27 用户选定"用 GetDeploying"。

## 第 12 组：GPU 租赁价格接入（12.2，2026-11-27，工作树，未合并、未写生产库）

### 数据文件实测

- 11-27 08:50 UTC 取一次 `weekly.csv`：1,139,934 字节，SHA-256 以 `60ee2815a0ba3264` 开头，17,390 行、115 个型号。
- 列为 `gpu_slug, date, billing_type, reservation_months, min_price, max_price, median_price, provider_median_price, provider_count, offering_count`。
- 租赁形态含 `ON_DEMAND`（4,723 行）、`SPOT`、`RESERVATION`（按期限分行）等；只取按需。
- 日期都是周一。六个 NVIDIA 型号各有连续 53 周按需数据（2025-11-24 至 2026-11-23），无缺周。已下架型号保留更早日期。

### 隔离库演练（同一份文件，0 次模型请求）

- 首次入库 318 条，隔离 0；原样重读 `no_change`（318 条 `unchanged`）。
- 读出的 318 个（型号、周）价格与供应商数，与文件按需行完全一致。
- 与来源网站趋势页 11-23 当周公布值核对（当天早些时候读取）：H100 4.03（45 家）、H200 4.86（39 家）、B200 8.50（24 家）、B300 9.50（18 家）、GB200 10.50（5 家）、A100 2.00（43 家），六项一致。

| 型号 | 05 月值 | 08 月值 | 09 月值 | 10 月值 | 最新周 11-23 | 8 至 10 月方向 | 样本偏少 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| H100 | 2.990 | 3.370 | 3.359 | 3.607 | 4.034 | 有涨有跌（-0.3%、+7.4%） | 否 |
| H200 | 3.645 | 4.400 | 4.443 | 4.875 | 4.858 | 上涨 | 否 |
| B200 | 5.500 | 6.370 | 6.505 | 7.990 | 8.500 | 上涨 | 否 |
| B300 | 7.500 | 7.890 | 7.890 | 8.990 | 9.500 | 有涨有跌（0.0%、+13.9%） | 是 |
| GB200 | 16.000 | 18.770 | 16.000 | 16.000 | 10.500 | 有涨有跌（-14.8%、0.0%） | 是 |
| A100 | 1.788 | 1.760 | 1.754 | 1.830 | 1.995 | 有涨有跌（-0.3%、+4.3%） | 否 |

单位美元每 GPU 小时。11 月要到 12-08 的采集后才算整月。

### 实现

- 来源 `getdeploying_gpu_prices`、数据集 `gpu_rental_price_weekly`、指标 `ai.gpu.rental.listed_price`，每周二 08:10 UTC 任务 `getdeploying_gpu_prices_weekly_ingest`。
- 读取入口 `DataProducts.gpu_rental_price(gpu_model, as_of)`：返回周值、月值、趋势和状态（`covered`、`uncovered`、`stale`、`methodology_drift`；趋势另有 `insufficient_history`）。
- 每次取回整份文件存档（约 1.1 MB，一年约 60 MB）。

### 给后续判读的提醒

- `连续下跌月数` 把任何幅度的下降都算作下跌（如 H100 9 月 -0.3%）。ANT 论点监测的"连续 3 个月下跌"要不要设最小跌幅，留到 `ant-thesis-monitor` 定。
- GB200、B300 供应商少，供应商进出就能造成大幅跳变（GB200 由 16.0 到 10.5 时供应商由 3 增到 5）。判读建议以 H100 为主。
- 11-27 与 SemiAnalysis 公开图做过一次人工对照（同坐标叠图，不提取、不存其数值，图未入库）：本来源不能完全替代。2025-11-24 之前无历史；没有成交合约价；H100 按需价方向大体一致，但上涨起步偏晚、10 月下旬起涨幅明显更大；B200 漏掉 2025-12 至 2026-02 的回落，10 月下旬之后方向相反；A100 方向对不上。H200、B300、GB200 无对照。
- 用户决定（2026-11-27）："我没有钱买数据， 也没法在 workflow中加入人工复核。 差异不大的话，可以使用GetDeploying。" 因此不买数据，流程里不设人工对照 SemiAnalysis 的步骤。按上一条对照，只有 H100 方向大体一致。
- 来源对价格的说明（[数据页](https://getdeploying.com/dataset/gpu-prices) 11-27 读取）：计入所有未标售罄的挂牌价，包括可用性未知或排队的（占多数），未核实能否租到；供应商进出也会让中位数变动。三种租赁形态各自取中位数，供应商组成不同，形态之间的价差不是同一批供应商的比价（A100 的 12 个月预订价在 53 周里有 41 周高于按需价）。

### 12.2 抽查验收（2026-11-27）

用户对 11-23 当周六个型号三种价的抽查答复："通过，勾选"。12.2 勾选。验收时代码在工作树，未合并、未写生产库；合并后首个周二的生产采集需只读核对（按需与旁证各型号有数、隔离 0）。

### 加采现货价与 12 个月预订价（2026-11-27，用户决定："加上，只作旁证"）

- 入库按需（判读）、`spot`、`reserved_12m`（旁证）三种序列；读取结果的旁证在 `series[].corroboration`。覆盖状态只看按需价。
- 旁证行数值异常只隔离该行（运行记 `partial`）；文件结构异常和按需行异常仍整次拒收。
- 同一份已下载文件、空的隔离库演练（未重新下载、未写生产库、0 次模型请求）：首次入库 873 条、隔离 0；原样重读 `no_change`（873 条 `unchanged`）。读出的 873 个（型号、形态、周）价格与供应商数与文件一致；按需 318 条与此前相同。
- 覆盖：除 GB200 的 12 个月预订价只有 13 周（趋势"历史不足"）外，各型号三种形态都有至少 32 周。旁证多数标样本偏少；GB200 现货和预订价最新周只有 1 家供应商。
- `tests/test_gpu_rental_price.py` 29 项通过，三个相关文件 ruff 无报告；读取所改配置与文档的 23 个测试文件 400 通过、1 跳过、5 失败（`test_factset_earnings_insight` 4 项、`test_anthropic_consumer_boundaries` 1 项，改动前就失败）。

### 测试

以下是只采按需价时的结果。

- 新增 `tests/test_gpu_rental_price.py` 23 项通过；三个新文件 ruff 无报告。`base.py`、`registry.py` 的 5 条 ruff 报告都在本次没改的行上。
- 相关测试 66 个文件：935 通过、3 跳过、19 失败。失败所在的 3 个文件在未改动的 HEAD（`35616fd` 导出副本）上同样是 19 失败、55 通过。
- 19 项中 5 项是此前已知的（`test_factset_earnings_insight` 4 项、`test_anthropic_consumer_boundaries` 1 项）。
- 另 14 项在 `test_phase_f_research_gate`，基线文档只登记了 2 项。ANT 改动之前的 `6d8f24c`（11-25）上同样是 14 失败、13 通过。原因：层复核改用 `LayerVerdictEventView`（11-16 随事件影响路由引入），测试里的假模型只认 `LayerVerdictView`，报 `unexpected model schema`。本组不修，基线文档未更新。

## 第 13 组：文稿观测项逐项核对（2026-11-29 起，工作树，未提交）

### 13.1 核对脚本

```bash
python scripts/ant_indicator_check.py --data-db var/data.sqlite --artifacts var/data_artifacts --question 1a
```

- 只读：结构化库以只读方式打开，读取时不记消费快照；0 次模型请求，0 次写库。可用 `--question`、`--as-of`、`--format json`、`--output`。
- 判定四类：正常、恶化、历史不足、未覆盖；3b、3c、4c 只列证据。
- 通用口径（随各题签字一起确认）：连续几期必须是相邻期，缺一期就断开、不跨接；"甲或乙"只有两部分都确知正常才记正常；"甲且乙"有一部分确知正常即记正常，两部分都确知恶化才记恶化。
- `tests/test_ant_indicator_check.py` 47 项合成数据测试通过，覆盖每种趋势口径和缺数情形；两个文件 ruff 无报告。
- 全部 6 题、28 行的首次生产只读输出（2026-11-29，均未签字）：主目录 `var/review/ant-indicator-check-20261129/check_all.md`。各题表格在呈交签字时写入本节。

### 13.2 问题 1a（2026-11-29 呈交；2026-12-02 按用户三项决定修订，同日用户签字：三行判定均为历史不足）

| 指标 | 期间 | 读数 | 判定 | 依据 | 签字 |
| --- | --- | --- | --- | --- | --- |
| 1a.a 推理/训练算力费用 ÷ 收入（推理占比连续两季上升；或训练占比上升而收入增速没有同步加快） | 2026-09-30 | 【代理】推理代理 Q3'26 14.3%；训练代理 43.8%；全部算力 ÷ 收入 Q1'26 71.6%，Q2 48.1%，Q3 58.2% | 历史不足（代理） | 推理代理只有 Q3'25、Q4'25、Q3'26 三个单季，不连续；训练代理需相邻两季；收入增速已放缓（+144.2% → +46.7%）但另一半未可判 | |
| 1a.b 未来 4 季承诺付款 ÷（当季收入 × 4）（连续两季上升） | 2026-09-30 | 1.042（70.7 ÷ 67.8，十亿美元）；用户跟踪表估算 69.6，差 −1.6%，仅作对照 | 历史不足 | 需要连续 3 期，现有 1 期 | |
| 1a.c 边际承诺强度（持续高于历史水平） | 2026-09-30 | 无可算值 | 历史不足 | 全部承诺合计只有 9-30 一个时点，首个边际强度值要等 Q4'26 | |

原文对照（点值逐版核对生产库存档文件）：

| 项目 | 首版 S-1（10-26） | S-1/A（11-02） | S-1/A（11-10、11-17）与 424B4（11-19） |
| --- | --- | --- | --- |
| 收入（百万美元） | 上半年 2025 为 1,163、2026 为 16,286，等于 424B4 单季之和（376+787；4,731+11,555） | 前九个月 2026 为 33,242 | 同左；单季 Q3'26 为 16,956 |
| 算力与基础设施费用 | 上半年 2,334、8,945，等于单季之和（944+1,390；3,387+5,558） | 前九个月 18,808 | 同左；单季 Q3'26 为 9,863 |
| 营业成本 | 上半年 1,019、2,380 | 未单独核对 | 424B4 前九个月 1,796、4,812 |
| 全部承诺合计（十亿美元） | 空白 | 895.4 | 900.9 |
| 未来 12 个月到期（9-30 起） | 空白 | 69.8（对应比值 1.029） | 70.7（对应比值 1.042，采用） |

1a.a 的代理读数（招股书：营业成本"几乎全部"是服务客户工作负载的算力与基础设施费用；研发费用另含人员等，不能直接当训练算力）：

| 单季 | 推理代理 = 营业成本 ÷ 收入 | 训练代理 =（算力费用 − 营业成本）÷ 收入 |
| --- | --- | --- |
| Q3'25 | 56.2% | 91.9% |
| Q4'25 | 47.9% | 96.5% |
| Q3'26 | 14.3% | 43.8% |

Q1'26、Q2'26 只有上半年合计（营业成本 14.6%，其余 40.3%），无法拆成单季。训练代理是余项，含免费用户和内部使用的算力。

用户决定（2026-12-02）：

1. 1a.a 可以用代理。两项代理都采用并标"代理"；披露出推理/训练拆分后改用披露值，代理只作对照。
2. 1a.b 的分子是"未来 4 季预计付款"，即全口径 12 个月到期额（9-30 披露 70.7，不用到期表合计）。可参考用户跟踪表（算力承诺 vs 收入现金流 季度跟踪.xlsx）里的估算：未来 4 季预计付款 2026Q3 69.6、Q4 72、2027Q1 83、Q2 94（十亿美元）。估算不是公司披露，脚本只作对照线，不参与判定，披露值出来后以披露为准。
3. 1a.c "历史水平"取此前各期中位数；只有一期时该期即基线；数据不足则空缺。脚本 `above_history` 已按此修改（此前至少一期），判定要最近连续两期都高于该中位数。

按现有披露节奏的最早可判时间：1a.a 训练一半在 Q4'26 年报后（约 2027-02/03，Q4 = 全年 − 前九个月）；推理一半和 1a.b 在 Q1'27 一季报后（约 2027-05）；1a.c 首个边际强度值在 Q4'26，作基线，Q1'27、Q2'27 两期都高于才算，约 2027-08 可判。在可判之前 A3 不满足，也就没有加仓条件成立的可能；E2 同样无法成立。

### 13.3 问题 1b（2026-12-02 呈交，同日用户按建议签字：1b.a 正常，1b.b 历史不足）

用户决定：1b.a 只用 H100 判定，月值较上月降 ≥1% 才计一次下跌，其余型号作旁证；脚本已按此实现（`GPU_JUDGED_MODEL`、`GPU_MINIMUM_MONTHLY_DROP`），重跑结果不变。R2 在 1b.b 历史不足时不得当作"正常"。

| 指标 | 期间 | 读数 | 判定 | 依据 | 签字 |
| --- | --- | --- | --- | --- | --- |
| 1b.a GPU 租赁挂牌价（按需）（连续 3 个月下跌） | 2026-11-30 周 | H100 月值：2026-07 3.26、08 3.37、09 3.36、10 3.61；最新周 3.97（美元/GPU·小时） | 正常 | 以 H100 判定，没有连续下跌；H200、B200、B300、GB200、A100 同样没有 | |
| 1b.b RPO 覆盖率（连续两季下降） | 2026-09-30 | 0.1464（10.35 ÷ 70.7，十亿美元） | 历史不足 | 需要连续 3 期，现有 1 期：6-30 缺未来 12 个月到期额 | |

抽查（均由本次独立重算，未重新联网）：

- 1b.a：从生产库存档的 GetDeploying 周度 CSV（2026-12-01 采集，17,559 行）取 H100 按需价，用各周"供应商中位数"重算月中位数：2026-07 3.256、08 3.370、09 3.359、10 3.607，与数据产品的 3.26、3.37、3.36、3.61 一致；最新周（11-30）3.97、46 家供应商、132 个挂牌，与产品一致。2026-11 月值重算为 3.950（5 周），产品暂不算入，因为 11 月要等下一周数据出现才算"整月已结束"。H100 自 2026-04 的 2.97 起基本逐月上行，没有出现下跌趋势。
- 1b.b：424B4 原文"remaining performance obligations amounted to $13.8 billion"（9-30）、"approximately 75% … over the next 12 months"，13.8 × 75% = 10.35；分母为 1a.b 同一个 70.7；10.35 ÷ 70.7 = 0.1464。S-1 的 6-30 RPO 108 亿可查到原文，但该日未来 12 个月到期额没有已发布值，所以没有第二个点。
- 本次核对发现并修正了脚本里的型号键（产品里是 `nvidia-h100`，脚本误写成 `h100`，导致 1b.a 在首次输出里误报"历史不足"）。

待定事项（签字时一并答复）：

1. 判定用哪些型号。建议只用 H100（挂牌最多、历史最长）；其余型号作旁证行显示。
2. 要不要设最小月跌幅。现在按"任何下降"算连续下跌，会把 9 月 H100 的 −0.3% 这种噪声计成下跌。建议月值较上月下降 ≥1% 才计一次下跌。
3. R2 是"RPO 覆盖率连续两季下降，或 GPU 指数连续 3 个月下跌"。1b.b 历史不足时，R2 即使 1b.a 为正常也只能是历史不足，不能当作"正常"，这一点在 13.8 沿用。

1b.b 的最早可判时间：Q1'27 一季报后（约 2027-05），与 1a.b 同步。

### 13.4 问题 2a（2026-12-02 呈交，待签字；点值网页抽查发现两处采集缺陷）

脚本对生产库的输出（`--question 2a`，未签字）与网页抽查后的建议判定：

| 指标 | 期间 | 生产库读数与脚本判定 | 网页抽查后的建议判定 | 签字 |
| --- | --- | --- | --- | --- |
| 2a.a toB 智能体评测第一名（多数失去第一） | 2026-11-20 | 未覆盖：OSWorld 2.0 显示 Opus 5 59.09 < GPT-5.6 Sol 62.72（失去第一） | **读数有误**。同口径下 Anthropic 保持第一：OSWorld v2026.08.08/full，Opus 5(max) 68.31 > GPT-5.6 Sol(max) 62.72；Terminal-Bench 4.0，Opus 5.5 64.8 > Kimi K3.1 Pro 60.9。两项保持第一、两项无读数（SWE-bench Pro、GDPval-AA）→ 正常；但 Terminal-Bench 已升到 4.1（见缺陷二），4.1 的结果待你定 | |
| 2a.b 第三方综合评测排名（跌出第一） | 2026-11-27 | 正常：AA 64.8 > 62.2；Epoch 173.4 > 172.82（区间重叠）；GDPx 未接入 | 正常 | |
| 2a.c 领先窗口（比上一代缩短） | 2026-11-09 | 未覆盖：最新一代 Fable 5.2 没有成绩 | 未覆盖（Fable 5.2 的成绩只在 Terminal-Bench 4.1，没有采集） | |
| 2a.d(1) 年付 10 万美元以上客户数（环比增速放缓） | 2026-09-30 | 历史不足：缺 2026-03-31，现有 06-30 → 09-30 一个环比（+98%） | 历史不足 | |
| 2a.d(2a) Ramp 企业付费采用率（FRED 月度，连续 3 个月下降） | 2026-10 | 正常：40.61→41.99→43.11→43.43→43.69→44.78 | 正常 | |
| 2a.d(2b) Ramp token 支出份额（周，最近 4 周 vs 前 4 周） | 2026-11-15 | 恶化：55.67 → 55.48（−0.20） | 在 1 个百分点容差下为正常；该序列会被追溯修订，建议只作旁证 | |
| 2a.d(3a) OpenRouter token 份额（周） | 2026-11-16 | 恶化：6.12 → 5.77（−0.35） | 在 1 个百分点容差下为正常；序列在 10 月初从 3% 跳到 6%，窗口跨过跳变 | |
| 2a.d(3b) OpenRouter 估算花费份额（周） | — | 未覆盖：价格自 11-27 起采集，无完整周 | 未覆盖（约 12-10 起可算） | |

网页抽查（本次在内置浏览器逐项打开，只读，未写库）：

- FRED `RAMPAIANTHROPIC`：2026-05 至 2026-10 六个点 40.61、41.99、43.11、43.43、43.69、44.78，与库一致。
- Ramp AI Index 页面：2026-10 Anthropic 采用率 44.8%（9 月 43.7%）与库一致；周度 token 支出份额：周末 11-15 为 58.7%（库 58.65）、周末 10-18 为 56.9%（库 56.93），一致。页面声明历史估算会被追溯修订（企业接入新供应商时补导历史用量），印证了库里同一周有多个版本、新版偏高 1.5–4 个百分点的现象。最近 2 周只有首版，旧周已多次修订，"最近 4 周对 前 4 周"天然偏向恶化。
- Terminal-Bench 4.0：官网切到 4.0 版后，Opus 5.5 64.8、Sonnet 5.5 61.8、Kimi K3.1 Pro 60.9、GPT-6 Astra 58.2、Fable 5.1 57.9、Opus 5 53.9、Fable 5 44.5，七个点与库一致。
- OSWorld 2.0 官方 JSON：库里的 Claude Opus 5 = 59.09，对应的是 reasoning=low、release v2.1/full 一行；GPT-5.6 Sol 62.72 与官方一致。
- Artificial Analysis 智能指数：只查到 OpenRouter 页面转载的榜单（来源注明 Artificial Analysis）：Fable 5.2 64.8、GPT-6.2 Astra 62.2、Gemini 4 Neon 61.5、Opus 5.5 59.1，与库一致。AA 官网条款禁止脚本访问，官网读数请你人工打开核对。Epoch 页面的榜单由前端图表绘制，没有读到文字，本次未核对，请你人工打开 epoch.ai/eci 核对 Fable 5.2 与 GPT-6.2 Astra 两个点。
- OpenRouter 排行页：页面的"市场份额"是请求数份额（周起始 11-23：Anthropic 5.8%），与库里的 token 份额不是同一口径，不能逐点比对；库里的数据取自官方日度 token 数据集，没有页面抓取。库的最新一周是 11-16，当前页面已有 11-23 周，12-03 的首次定时采集后会补上。
- Scale：本题只有 SWE-bench Pro 来自 Scale，库里已登记为"榜单停更，未接入"，没有可抽查的点值。

缺陷一（已确认，影响 2a.a）：OSWorld 官方文件对每个模型给出多行（推理强度 × 数据集版本 × 范围，Claude Opus 5 就有 20 行，partialScore 从 54.89 到 79.2）。采集在 `src/ats/data/sources/frontier_ai_capability.py` 里按（实验室、模型、评测、日期）去重，只保留文件里的第一行，Opus 5 留下的是最低强度那行 59.09，竞品 GPT-5.6 Sol 有 7 行，文件里的第一行恰好是 max/full 的 62.72，所以留下的是它的最高分，纯属巧合。结果 Anthropic 被误记为"失去第一"。

缺陷二（已确认，影响 2a.a、2a.c）：Terminal-Bench 官网当前默认是 4.1 版，采集读的是 4.0。4.1 里登记旗舰 Fable 5.2（11-09 发布）有成绩 65.8（Opus 5.5 同为 65.8），前三名是 Copilot Fusion 71.2（GitHub Copilot）、Opus 5.5/Fable 5.2 65.8、Gemini 4 Carbon 64.5，GPT-6.2 Astra 62.1。4.0 里没有 Fable 5.2 的成绩，所以 2a.c 的最新一代是空的。

待定事项（签字时一并答复）：

1. 缺陷一、二怎么处理：建议另开一个变更修复（OSWorld 按"同一数据集版本和范围内取各模型最高强度"；Terminal-Bench 同时跟踪 4.0 与 4.1，4.1 用于最新一代），修复后重跑本题；本题先按网页核对的读数签字，监测上线前以重跑结果为准。
2. Terminal-Bench 4.1 里 Copilot Fusion 71.2 是否算竞品模型：算则 4.1 下 Anthropic 失去第一，2a.a 变为未覆盖（1 项失去 + 2 项无读数，不能排除过半）；不算则保持第一。
3. 周度份额（Ramp token 支出份额、OpenRouter token 份额）：建议最近 4 周对前 4 周的均值下降要超过 1 个百分点才算下降（与设计 D6 的 1 个百分点容差一致）；Ramp 周度序列因追溯修订只作旁证，月度 FRED 序列参与判定。
4. 2a.b：任一有读数的综合指数不是第一就算恶化；GDPx 无读数时按有读数的指数判。
5. 2a.c：竞品追平日期取"竞品发布日"还是"首次采到日"（设计 D5）；最新一代没有成绩时判未覆盖，不退回比较前两代。

#### 13.4 修订与原始数据（2026-12-02，用户第二次答复后）

用户决定：

1. OSWorld：最新旗舰是 Claude Fable 5.2 / Opus 5.5、GPT-6.2 Sol / Astra、Gemini 4 Carbon / Neon；OSWorld 官方文件里没有这些模型（最新是 Claude Opus 5、GPT-5.6 Sol，没有 Gemini），榜单更新跟不上，放弃采集。2a.a 里 OSWorld 记"未覆盖（放弃）"，脚本已改。
2. Terminal-Bench 升到 4.1，看能否覆盖最新旗舰：官网 4.1 版已有 Fable 5.2 65.8、Opus 5.5 65.8、GPT-6.2 Astra 62.1、GPT-6.2 Sol 61.5、Gemini 4 Carbon 64.5、Gemini 4 Neon 61.2，覆盖全部最新旗舰。采集改动另行出方案，未实施。
3. Copilot Fusion 71.2 不算竞品。竞品范围：闭源只看 GPT（OpenAI）、Gemini（Google），开源只看 DeepSeek、Kimi（Moonshot），其余实验室（xAI、GitHub、腾讯、智谱、阿里等）不参与"第一名""最高竞品""领先窗口"的比较。脚本已加 `COMPETITOR_LABS`，应用到 2a.a、2a.b、2a.c、2b、3d、4 的竞品比较。
4. 周度份额：最近 4 周均值较前 4 周下降超过 1 个百分点才算下降。脚本已加 `WEEKLY_SHARE_MINIMUM_DROP`，应用到 Ramp 周度、OpenRouter token 与花费份额。
5. 用户要求：抽查不能只给结论，要给原始数据，由用户自己判断。下面是 2a.c、2a.d 各"未覆盖/历史不足"结论背后的原始数据。

脚本修订后 2a 的输出（生产库只读，仍是 Terminal-Bench 4.0 数据）：2a.a 未覆盖（保持第一 1、失去第一 0、无读数 3）；2a.b 正常；2a.c 未覆盖；2a.d(1) 历史不足；2a.d(2a) 正常；2a.d(2b) 正常（−0.20，未超过 1 个百分点）；2a.d(3a) 正常（−0.35）；2a.d(3b) 未覆盖。

原始数据一：2a.c 领先窗口（竞品追平 Anthropic 上一代旗舰所需天数，"比上一代缩短"才算恶化）

发布登记（config/data/model_releases.yaml，已确认的通用旗舰）：

| 实验室 | 型号 | 发布日 |
| --- | --- | --- |
| Anthropic | Claude Opus 4.8 / Fable 5 / Fable 5.1 / Fable 5.2 | 2026-05-28 / 06-09 / 09-01 / 11-09 |
| OpenAI | GPT-5.6 Sol / GPT-6 Astra / GPT-6.2 Astra | 07-09 / 09-04 / 11-17 |
| Google | Gemini 4 Argon / Gemini 4 Carbon | 10-13 / 11-10（10-28 首次限量公布，登记取全面开放日） |
| Moonshot | Kimi K3 / Kimi K3.1 Pro | 07-16 / 10-23 |
| DeepSeek | V4.1 Flash / V4.1 Flash 1017 | 09-10 / 10-17 |

Terminal-Bench 4.0（库里存的，官网 4.0 页同值）：

| 实验室 | 型号 | 分数 | 库里首次采到 |
| --- | --- | --- | --- |
| Anthropic | Fable 5 | 44.55 | 09-18 |
| Anthropic | Fable 5.1 | 57.88 | 09-18 |
| Anthropic | Opus 5.5 | 64.85 | 10-09 |
| Anthropic | Fable 5.2 | 没有成绩 | — |
| OpenAI | GPT-6 Astra | 58.18 | 09-18 |
| OpenAI | GPT-6.1 Sol | 58.18 | 10-09 |
| Moonshot | Kimi K3.1 Pro | 60.91 | 11-13 |
| Google | Gemini 4 Argon | 54.85 | 11-20 |

推算：Fable 5.1（09-01，57.88）被 GPT-6 Astra（58.18，登记发布日 09-04）追平，按竞品发布日 3 天，按首次采到日 17 天（首批采集 09-18，该成绩一开始就在）。Fable 5.2（11-09）在 4.0 里没有成绩，所以"最新一代"是空的，判未覆盖，不退回比较前两代。

Terminal-Bench 4.1（官网当前默认版本，本次只读网页，未入库）：Copilot Fusion 71.2（不算竞品）、Opus 5.5 65.8、Fable 5.2 65.8、Gemini 4 Carbon 64.5、GPT-6.2 Astra 62.1、GPT-6.2 Sol 61.5、Gemini 4 Neon 61.2、GPT-6.1 Sol 60.9、GPT-6 Astra 60.3、Kimi K3.1 Pro 59.7、Fable 5.1 57.6。按此，Fable 5.2 在 4.1 上 65.8，竞品范围内最高是 Gemini 4 Carbon 64.5，没有竞品追平，窗口自 11-09 起已满 23 天且仍然开着，上一代是 3 天，没有缩短。采集 4.1 之后这行才能由系统算出。

原始数据二：2a.d(1) 年收入贡献 10 万美元以上客户数（招股书原文）

| 时点 | 原文 | 库里有无 |
| --- | --- | --- |
| 2023-12-31 | approximately 20 | 有 |
| 2024-12-31 | approximately 200 | 有 |
| 2025-03-31 | approximately 400（S-1 与 424B4 的 MD&A 均有） | 没有（抽取遗漏） |
| 2025-06-30 | more than 600（S-1） | 有 |
| 2025-09-30 | more than 950 | 有 |
| 2025-12-31 | approximately 1,500 | 有 |
| 2026-03-31 | 全文没有披露 | — |
| 2026-06-30 | more than 6,000（S-1） | 有 |
| 2026-09-30 | more than 11,900 | 有 |

环比增速：2025Q2 +50%（400→600）、Q3 +58.3%（600→950）、Q4 +57.9%（950→1,500）；2026 年 1,500→6,000 跨两个季度，平均每季约 +100%，无法拆成 Q1、Q2；2026Q3 +98.3%（6,000→11,900）。判定"环比增速放缓"要比较最新一季与前一季的增速，前一季（2026Q2）需要 2026-03-31 的值，没有披露，所以历史不足。要到 Q4'26 年报（有 12-31 的值）才能比较 Q4 与 Q3 两个环比。参考：Q3'26 的 +98.3% 略低于此前两季的平均 +100%，差在原文"more than"的取整误差之内。库里漏了 2025-03-31 的 400，不影响本次判定，列入修复清单。

原始数据三：2a.d(3a) OpenRouter token 份额（Anthropic，周一起始，万亿 token）

| 周 | 前 4 周 09-28 | 10-05 | 10-12 | 10-19 | 最近 4 周 10-26 | 11-02 | 11-09 | 11-16 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Anthropic | 5.47 | 10.33 | 12.07 | 14.72 | 12.75 | 12.37 | 13.44 | 13.32 |
| 全站合计 | 165.9 | 171.8 | 164.0 | 188.0 | 193.6 | 209.5 | 211.3 | 314.9 |
| 份额 | 3.30% | 6.01% | 7.36% | 7.83% | 6.59% | 5.90% | 6.36% | 4.23% |

均值 6.12% → 5.77%，下降 0.35 个百分点，未超过 1 个百分点，判正常。要点：最近 4 周 Anthropic 自己的 token 量几乎持平（12.4–13.4 万亿，高于前 4 周均值 10.7 万亿），份额下降来自分母：11-16 周全站合计从 211 万亿跳到 315 万亿，OpenRouter 页面显示 DeepSeek V4.1 Flash 1017 近 30 天 315 万亿、增 269%，是低价模型的用量冲高。因此 token 份额会被廉价模型放大，估算花费份额（3b）更能反映客户选择。

原始数据四：2a.d(3b) OpenRouter 估算花费份额：数据产品返回状态 no_price_data，价格采集起点 2026-11-27，早于该日的每一周都标"无价格数据"，可用周数 0。第一个完整周是 11-30 起的一周，约 12-07 后有第一个读数；"最近 4 周对前 4 周"需要 8 个完整周，最早约 2027-01 下旬（周 01-18 结束后）。此前写的"约 12-10 起可算"是第一个读数的时间，不是可判定的时间，已更正。

原始数据五：2a.d(2b) Ramp 周度（Anthropic token 支出份额）各周的多个版本：09-27 周 51.45→52.98；10-04 周 53.17→55.67；10-11 周 54.32→57.12；10-18 周 52.85→56.93；10-25 周 52.16→56.01；11-01 周 49.32→51.97；11-08、11-15 周只有首版（55.28、58.65）。每次修订都向上，幅度 1.5 至 4.1 个百分点；Ramp 页面自述会追溯修订。前 4 周（09-27 周起）已经修订过，最近 4 周里有 2 周还是首版，比较天然偏向"下降"。

下一步决定：OSWorld 放弃后，2a.a 的分母 4 项里只剩 Terminal-Bench 有读数，另三项（SWE-bench Pro、OSWorld、GDPval-AA）未覆盖，"多数失去第一"无法排除，2a.a 将一直是未覆盖。需要用户定：保持分母 4 项（2a.a 长期未覆盖），还是换入已覆盖的其他智能体评测（如库里已采集的 Toolathlon、SpreadsheetBench 2、AutomationBench-AA，需先查是否覆盖最新旗舰），或改按"已覆盖项"的多数判。

#### 13.4 第三次修订（2026-12-02，用户答复"覆盖的有几项算几项、4.1 替代 4.0、客户数不要死板、领先窗口按发布日"）

用户决定与实现：

1. 2a.a：分母取有时效性读数的评测，有几项算几项；没读数的评测不计入分母，一项都没有才是未覆盖。`majority_lost` 已改。现在只有 Terminal-Bench 有读数，保持第一，2a.a 判正常（SWE-bench Pro、OSWorld、GDPval-AA 三项无读数，不计入）。
2. Terminal-Bench 4.1 替代 4.0，不并存：采集端 `src/ats/data/sources/frontier_ai_capability.py` 改为读 4.1（榜单名 `4-1-0`，取自 tbench.ai 官网自己的版本表：4.1 → leaderboard `4-1-0`，同一个 package；未直接请求接口），方法版本、标签、可比组、任务集都改为 4.1；已入库的 4.0 行保留不删，核对脚本只读每个评测的最新方法版本（`current_version_only`）。测试 `test_terminal_bench_reads_version_4_1_and_does_not_keep_4_0_alongside`。未合并、未采集：库里目前仍只有 4.0 行，下一次定时采集（首次约 12-04）或手动采集后才有 4.1 行；首次采集后须核对 Fable 5.2、Gemini 4 Carbon、GPT-6.2 Astra 能否对上发布登记。
3. 10 万美元客户数不要死板：新增 `growth_by_span`，环比算不了就用半年，再算不了用同比，取能算出的最短口径。现在环比、半年都缺值，按同比：2026-06-30 同比 +900%（6,000 ÷ 600），2026-09-30 同比 +1,153%（11,900 ÷ 950），增速没有放缓，2a.d(1) 判正常。原文是"more than / approximately"的取整数，同比口径下差距远大于取整误差。
4. 2a.c 领先窗口按竞品发布日计算，去掉"首次采到日"口径；最新一代若至今无竞品追平，按"至今天数"计，已不短于上一代即为正常，短于上一代则窗口还可能拉长、判历史不足。

2a.c 为什么现在仍显示未覆盖：Fable 5.2 的 65.8、Gemini 4 Carbon 64.5 来自我读官网 4.1 榜单，不在库里；核对脚本只读库。库里只有 4.0，里面没有 Fable 5.2，所以脚本读不到最新一代。用同样的数字做的场景测试 `test_lead_window_from_release_dates_with_an_open_latest_window`：上一代 Fable 5.1（09-01）被 GPT-6 Astra（09-04）追平，3 天；最新一代 Fable 5.2（11-09）至今 23 天无竞品追平（Copilot Fusion 不算竞品），结果为正常；若某竞品次日达到 65.8，则窗口 1 天，结果恶化。4.1 采集进库后，这一行由系统自己算出，预期值是正常。

脚本修订后 2a 的输出（生产库只读）：2a.a 正常；2a.b 正常；2a.c 未覆盖（待 4.1 入库，预期正常）；2a.d(1) 正常；2a.d(2a) 正常；2a.d(2b) 正常；2a.d(3a) 正常；2a.d(3b) 未覆盖（约 2027-01 下旬可判）。测试：核对脚本 53 项，采集端相关 93 项通过。

**13.4 签字（2026-12-02）**：用户确认 2a 各行预期值：2a.a 正常、2a.b 正常、2a.c 正常（待 4.1 入库后系统自算核对，现为未覆盖）、2a.d(1) 正常、2a.d(2a) 正常、2a.d(2b) 正常、2a.d(3a) 正常、2a.d(3b) 未覆盖。

### 13.5 问题 2b（2026-12-02 呈给用户，待签字）

脚本输出（生产库只读）：2b.a 正常；2b.b 未覆盖；2b.c 历史不足。

**2b.a 同等能力下每任务成本溢价**（数据来源 Artificial Analysis 快照 2026-11-27，库内只有这一期；成本历史从 11-27 起）

原始行（指数 / 每任务美元）：Claude Fable 5.2 Max 64.8 / 26.54；Xhigh 62.2 / 14.83；High 61.9 / 9.08；Medium 56.3 / 3.80。GPT-6.2 Astra Max 62.2 / 4.00；Xhigh 61.8 / 2.52；High 60.3 / 2.07；GPT-6.2 Sol Max 57.3 / 1.01。Gemini 4 Neon Xhigh 61.5 / 6.44；Gemini 4 Carbon High 60.1 / 7.76。

- 口径一（脚本主口径）：Anthropic 最高档 64.8 对比指数不低于 61.8（64.8 减 3）的竞品里成本最低者 GPT-6.2 Astra Xhigh（61.8 / 2.52），溢价 26.54 ÷ 2.52 = 10.5 倍。
- 口径二（逐档同分比）：Xhigh 62.2 对 Astra Max 62.2 / 4.00，3.7 倍；High 61.9 对 Astra Max，2.3 倍；Medium 56.3 对 Sol Max 57.3 / 1.01，3.7 倍。两种口径差别大，且最高档在竞品里没有分数不低于它的。
- 判定：溢价环比需要相邻两期，现有一期，历史不足；份额下降（OpenRouter token 份额，前 4 周均值 6.12 → 最近 4 周 5.77，降 0.35，不足 1 个百分点）未成立。两条件须同时成立才恶化，所以判正常。

**2b.b 推理毛利率**：招股书未披露，库里 `margin.inference_gross` 无值，判未覆盖。推理毛利率不披露时 E3 无法成立，待用户确认是否接受；1a.a 的代理口径（营业成本 ÷ 收入）可作旁证，但不等于推理毛利。

**2b.c 旗舰模型 token 价格的月度变化**（OpenRouter 每日标价，从 2026-11-27 起，共 6 天）

每日各家旗舰的输入 / 输出价（美元 / 百万 token）：

| 日期 | Fable 5.2 | GPT-6.2 Astra | Gemini 4 Carbon | Grok 4.7 | DeepSeek V4.1 Flash 1017 | Kimi K3.1 Pro | Tencent Hy4 | GLM-5.4 | Qwen4-Max |
|---|---|---|---|---|---|---|---|---|---|
| 11-27 | 8/40 | 8/40 | 2/10 | 2/6 | 0.181/0.725 | 0.240/8.40 | 0.417/1.25 | 无 | 1.425/4.275 |
| 11-29 | 同 | 同 | 同 | 同 | 同 | 0.253/8.8 | 同 | 无 | 同 |
| 12-01 | 同 | 同 | 2/10 | 同 | 0.02/0.2 | 同 | 同 | 无 | 同 |
| 12-02 | 同 | 同 | 4/20 | 同 | 同 | 同 | 同 | 1.4/4.4 | 同 |

脚本合成的月末指数：2026-11 为 1.747（11-30 当天 8 家混合价的中位数）。12-02 当天按同一算法是 1.4535（9 家），不是真实下跌，而是篮子变化。发现：

1. 篮子不固定：GLM-5.4 12-02 才在价格清单里出现，8 家变 9 家，中位数从 1.747 跌到 1.4535，纯属成分变化。
2. Gemini 4 Carbon 12-02 输入输出价都翻倍（2/10 → 4/20），需要核对是真实涨价，还是采集到了另一档（如长上下文档）的价格。
3. DeepSeek V4.1 Flash 1017 在 12-01 降价约九成（0.181 → 0.02），需核对是否为限时折扣。
4. 11 月只有 11-27 至 11-30 四天，不是整月；"连续 3 个整月"要等 2027-01-31 的读数，2027-02 初才能判。

待用户决定：价格指数是否改为固定篮子（只比较各期都有价格的厂商），或改用链式（相邻两期都有的厂商算环比）；"通缩加速"仍取最新月跌幅大于上月。

#### 13.5 修订（2026-12-02，用户答复）

用户决定与实现：

1. 2b.b：公司公开披露推理毛利率前用代理 =（收入 − 营业成本）÷ 收入，披露后改用披露值。代理读数：2025-09-30 43.8%；2025-12-31 52.1%；2026-09-30 85.7%（上半年累计 85.4%，营业成本占收入 14.6%）；2026 年一季度和二季度没有单季值，所以连续期数不足，判历史不足。"降价"这个前提脚本看不到，仍要另行确认。
2. 2b.c 固定篮子：闭源 Google、Anthropic、OpenAI；开源 DeepSeek、Kimi、Meta；不再含 xAI、腾讯、智谱、阿里。篮子里各期都有价格的厂商才参与指数（取各期交集）。当前 Meta 在 OpenRouter 价格里有模型（meta/muse-spark-1.3 1.25/4.25、meta/muse-wonder 4/20 等），但发布登记里没有 Meta 旗舰，所以暂缺，等用户确认旗舰型号与发布日后登记（config/data/model_releases.yaml）。
3. 价格变动：Gemini 4 Carbon 12-02 翻倍、DeepSeek V4.1 Flash 1017 12-01 降九成，用户确认都是限时折扣的开始或结束，不是常规调价。

固定篮子（5 家）后每日指数（中位数，美元 / 百万 token，输入 0.99 + 输出 0.01）：11-27 至 12-01 为 2.08（中位数恰为 Gemini 的价格），12-02 为 4.16（Gemini 折扣结束）。也就是说 5 家的中位数等于 Gemini 一家的价格，折扣的开始和结束会直接改写指数；另外 11 月只有 4 天数据。

悬而未决（等用户定）：折扣干扰价格指数怎么处理。建议改为：每家算当月全部日价格的中位数（短折扣不影响），再取各家环比变化的中位数作为月度价格变化，而不是用 5 家价格水平的中位数。数据攒够 3 个月之前这一行都是历史不足，不影响现在的签字值。

脚本修订后 2b 输出：2b.a 正常；2b.b 历史不足；2b.c 历史不足。测试 54 项通过。

**13.5 签字（2026-12-02）**：2b.a 正常（两种口径并列展示，判定在两种口径下都是正常）；2b.b 历史不足（代理口径，降价另行确认）；2b.c 历史不足（价格自 2026-11-27 起，篮子为 Anthropic、OpenAI、Google、DeepSeek、Kimi 五家，按各期当日中位数；折扣的开始与结束用户确认是限时促销；Meta 经用户确认不纳入，不登记旗舰；最早 2027-02 初可判）。

### 13.6 问题 3（2026-12-02 呈给用户，待签字）

脚本输出（生产库只读）：3a 恶化；3b 只列证据；3c 只列证据；3d 未覆盖。

**3a 新增年化收入与宣传口径差距**

库内 GAAP 单季收入（与 424B4 原文行 "Revenue $376 $787 $1,382 $2,040 $4,731 $11,555 $16,956" 一致，单位百万美元）：2026-03-31 4.731；06-30 11.555；09-30 16.956（十亿美元）。×4 后分别为 18.92、46.22、67.82；本季新增：06-30 +27.30（11.555 − 4.731 = 6.824 × 4），09-30 +21.60（16.956 − 11.555 = 5.401 × 4）。新增额环比下降，按文稿规则判恶化。同期单季收入环比增速仍有 +46.7%，上一季为 +144.2%。

差距（公司自报运行率 − GAAP×4）：库内公司自报运行率只有一个点，2026-10-31 为 810 亿美元。同一句原文还写"up $10 billion from September 30, 2026"，即 2026-09-30 约 710 亿美元，但这个数没有入库（抽取缺口）。按此，09-30 差距 = 71 − 67.82 = +3.2（约 4.7%）；06-30 公司没有披露运行率。一个点无法判断"持续扩大"，现在显示未覆盖；补上 71 之后应为历史不足。第三方运行率（TickerTrends 2026-06 为 69.6、2026-09-29 为 76.8；Sacra 2026-07 为 65、2026-10 为 80）与 GAAP 对比只作旁证，不与公司自报混用。

运行率定义（424B4 原文）："the sum of (i) our consumption-based fees during the trailing 28-day period ended on the measurement date, multiplied by 13, and (ii) our aggregate monthly subscription fees as of the measurement date, multiplied by 12." 它取最近 28 天，而 GAAP×4 是整季均值，增长快时两者天然有缺口，缺口大小本身不是恶化。

发现的缺陷：
1. 2026-09-30 的运行率约 710 亿美元（81 − 10）没有入库。
2. 第三方 Sacra 的"已实现期间收入 annual 2026 = 16.30"与 2026 上半年 GAAP 收入 16.286（S-1）几乎相同，很可能是上半年被标成了全年，需要核对原页面；它不参与判定。

**3b**：招股书对 Claude Cowork 等产品只在叙述中出现（Cowork 28 次、Claude Security 6 次），没有单独披露收入；"一直不单独披露"本身在文稿里算恶化，本项只列证据。

**3c**：按量 / 订阅（十亿美元）：2024 全年 0.29 / 0.10；2025 全年 3.80 / 0.79；2026 上半年 13.10 / 3.20；前九个月 26.30 / 6.90（订阅占 21%，原文 "$6.9 billion, or 21% of total revenue"）；前五大客户占比 25%。行业案例由监测里的模型判读，本项只列证据。

**3d**：SemiAnalysis GDPx 条款要求书面授权未接入；Harvey LAB-AA、APEX-Agents-AA 单项分数仅付费档，未覆盖。旁证（不在文稿清单）：AA 金融与会计指数 Anthropic 64.7，最高竞品 Gemini 4 Neon 65.1；AA 法律指数 Anthropic 63.3，最高竞品 Gemini 4 Neon 63.8，均略微落后。

待用户决定：
1. 3a 判恶化（按文稿字面规则）是否接受；
2. 710 亿的运行率要不要入库，并标明是由"810 亿 − 100 亿"推出；
3. Sacra 的标签错误是否修；
4. AA 金融、法律指数要不要纳入 3d。

#### 13.6 修订（2026-12-03，用户答复）

用户决定：3a 命中时叫"增长放缓"而不叫恶化；710 亿运行率可以入库；Sacra 有错就修，有官方披露 / SEC / S-1 的以官方口径为准、第三方为辅；AA 指数能采集就纳入。

1. 3a：只因新增年化收入环比下降而命中时显示"增长放缓"；"差距持续扩大"命中仍叫恶化。13.8 套规则时"增长放缓"按条件命中计（待用户确认）。
2. 运行率入库：它是公司的 Run-Rate Revenue（最近 28 天按量费用×13 + 当月订阅费×12），不是 ARR（订阅型年度经常性收入）。新增 `disclosure-derive`：基准候选已发布、基准值与增减额与目标日期在同一段原文时，生成带算式的候选，仍经人工确认（`disclosure_review.derive`、`disclosure_cli`、队列白名单、规格场景、测试）。生产写入：先备份 `var/backups/data-before-run-rate-derive-20261203.sqlite`（副本 quick_check ok），副本预演通过；经托管队列执行 derive（任务 3e16cc89）与 confirm（任务 71c5b11b），确认人 `lutong`；候选 `24170e221cdeb79c96fe83ed`，观测 `870cef3889efe154045c2526`，2026-09-30 = 710 亿，限定词 "derived: 81 − 10 billion"。从工作树的未合并代码执行。差距一项由未覆盖变为历史不足（09-30 差距 +3.2，只有一期）。
3. Sacra：原句"$16.3B in recognized revenue in the first half of 2026"被当成 2026 全年。解析器改两处：半年措辞不再记为年度；尚未结束年度的"已实现年度收入"不入库（测试 2 项）。库里同一序列有三条错误的 2026 年度行（11.5、16.3、16.3；观测 336aff75…、1fe86910…、55420ced…）。副本预演"改为 quarantined"通过（3 行，默认序列不再出现），生产库执行被权限分类器拒绝，**尚未执行**。合并解析器之前，定时采集仍用旧代码。
4. 3d：AA 金融与会计指数（Anthropic 64.7，Gemini 4 Neon 65.1）、法律指数（63.3 对 63.8）纳入；按"有读数的评测里多数落后"判，两项都落后 → 恶化。差距只有 0.4 / 0.5 分，要不要设门槛待用户定。AA 数值需用户手动核对。

脚本输出（生产库只读）：3a 增长放缓；3b、3c 只列证据；3d 恶化。测试：相关 4 个文件 126 项、队列相关 31 项通过。

Sacra 错误行撤回（2026-12-03）：用户自行执行改状态命令，影响 3 行。只读核对：观测 336aff75…、1fe86910…、55420ced… 状态为 quarantined（数据保留），2025 年 46 亿那一行仍为 accepted；问题 3 输出里 Sacra 年度序列只剩 2025 4.60，各行判定不变。解析器修复合并前，定时采集仍用旧代码，合并前后各核对一次是否有新的 2026 年度行。

**13.6 签字（2026-12-03）**：3a 增长放缓（差距一项历史不足）、3b 只列证据、3c 只列证据、3d 恶化（AA 金融与会计、法律两项指数均落后，不设门槛）。

### 13.7 问题 4（2026-12-03 呈给用户，待签字）

脚本输出（生产库只读）：4a 历史不足；4b 历史不足；4c 只列证据；4d 历史不足。

**4a** OpenRouter Anthropic token 份额（完整周，周一标记，%）：08-03 6.74、08-10 8.25、08-17 4.90、08-24 3.91、08-31 4.53、09-07 3.37、09-14 3.07、09-21 3.00、09-28 3.30、10-05 6.01、10-12 7.36、10-19 7.83、10-26 6.59、11-02 5.90、11-09 6.36、11-16 4.23、11-23 5.12。判定取观察期已满的最近一次竞品旗舰发布：DeepSeek V4.1 Flash（09-10）。基线 = 08-10 至 08-31 四周均值 5.40；回撤线 4.40。W1 3.07、W2 3.00、W3 3.30 低于回撤线，W4 6.01 回到线上，W5–W8 7.36、7.83、6.59、5.90。OpenRouter 分项正常。Ramp 采用率（FRED）：8 月 43.43（基线）、10 月 44.78（+1.35），11 月值未出，分项历史不足；两者合并为历史不足。更早的 Kimi K3（07-16）回放为恶化（8 周内未回到线上）。基线四周本身波动大（8.25 到 3.91）。

**4b** 云市场渠道占比（原文）：2023 11%、2024 32%、2025 47%；2025 上半年 44%、2026 上半年 48%（S-1）；2025 前九个月 48%、2026 前九个月 44%。乘收入得累计额（十亿美元）：2025 上半年 0.51、前九个月 1.22、全年 2.15；2026 上半年 7.82、前九个月 14.63。可算的单季：2025Q3 0.71、2025Q4 0.93、2026Q3 6.81；2026 一、二季度没有单季值，环比连续期数不足，故历史不足。换口径：半年 2025 下半年 1.64 → 2026 上半年 7.82（+376%）；同比 2025Q3 0.71 → 2026Q3 6.81（+859%）。占比 51% → 46% → 40% 下降，但绝对额上升（占比取整，单季误差约 ±0.25）。

**4c** 424B4 中 "Claude Marketplace"、"CrowdStrike" 各 0 处，"Agent SDK" 1 处，"Model Context Protocol" 3 处；只列证据。

**4d** 两份招股书都只给出一个时点：NRR 约 900%（2026-09-30），GRR 未披露。单季降幅比较需要连续 3 期，历史不足。

待用户决定：
1. 4a 是否只用 OpenRouter 判定、Ramp 作旁证（建议是，判正常）；
2. 4b 是否沿用客户数那一行的"环比、半年、同比取可算的最短口径"（建议是，判正常）。

#### 13.7 修订（2026-12-03，用户答复）

用户答复：4a 数据质量不高、难以监测，考虑放弃；4c、4d 信息不足，有信息就记录、无信息就跳过；4b 不能说历史不足，绝对额在增、依赖渠道在减，是好现象。

1. 4b：脚本改为用能算出的最短口径（`fall_by_span`），同比 2025Q3 0.71 → 2026Q3 6.81（十亿美元）没有下降，判正常。占比按单独期间：2025 上半年 44%、2025 下半年 48%、2026 上半年 48%、2026Q3 40%（原文的 47% 是全年、44% 是前九个月累计）。测试 57 项通过。
2. 4c：只记录证据。4d：记录 NRR 约 900%（2026-09-30），GRR 未披露；不参与判定，攒够 3 个季度后自动可判。
3. 4a：暂不改。文稿里 4a 被三条规则引用：E1（退出，份额回撤 8 周未恢复是必要条件之一）、R7（减仓，2a 已有信号时 4 周未恢复）、A4（加仓必要条件，4 周内恢复）。直接放弃会使 E1 永远无法成立；A4 恒为未覆盖，按"加仓条件含未覆盖项判为不满足"，加仓永远无法成立。待用户在处理办法中选择。

#### 13.7 签字（2026-12-03，放弃 4a）

用户答复：2a.d 已经披露了类似 4a 的信息，且竞品的含义不是一成不变的，把依赖 4a 的规则改成 2a.d 更好。

1. 4a 放弃。E1 的份额条件改为"同期 Ramp 或 OpenRouter 份额持续下降"；A4 改为"Ramp 与 OpenRouter 份额都没有持续下降（花费份额没有读数时按 token 份额）"；R7 只保留 NRR。
2. 实现：核对脚本去掉 4a 行和回撤回放函数，对应 5 项测试删除，剩 52 项通过。`ant-thesis-monitor` 的规格、设计 D6、任务 2.4 与 2.5 同步修改；两个变更 `openspec validate --strict` 通过。
3. 文稿《ANT 投资观测体系与行动指南》以 7 张建议卡提出（E1、A4、R7、优先级第 2 和第 3 条、问题 4 表 a 行、观测日历、改动记录），待用户接受。优先级第 2、3 条只针对问题 4 的份额信号，放弃 4a 后没有对象。

**13.7 签字（2026-12-03）**：4a 放弃；4b 正常；4c 只列证据；4d 历史不足（记录 NRR 约 900%，GRR 未披露，不参与判定）。

### 13.8 E / R / A 规则手算（2026-12-03 呈给用户，同日按 12-03 数据签字）

数据时点 2026-12-03。13.2–13.6 签字时用的是 12-02 的数据；`--as-of 2026-12-02` 回放与签字值一致。12-03 新到 OpenRouter 11-23 周，两行判定变化：

| 指标 | 签字值（12-02 数据） | 现在（12-03 数据） |
| --- | --- | --- |
| 2a.d(3a) OpenRouter token 份额 | 正常：6.12% → 5.77% | 恶化：6.95% → 5.40%（降 1.54 个百分点） |
| 2b.a 每任务成本溢价 | 正常 | 历史不足（份额已下降，溢价只有一期） |

2a.d(3a) 原始数据（Anthropic token / 全站 token / 份额，周一起始）：

| 周 | 10-05 | 10-12 | 10-19 | 10-26 | 11-02 | 11-09 | 11-16 | 11-23 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Anthropic（万亿） | 10.33 | 12.07 | 14.72 | 12.75 | 12.37 | 13.44 | 13.32 | 13.34 |
| 全站（万亿） | 171.8 | 164.0 | 188.0 | 193.6 | 209.5 | 211.3 | 314.9 | 260.8 |
| 份额 | 6.01% | 7.36% | 7.83% | 6.59% | 5.90% | 6.36% | 4.23% | 5.12% |

前 4 周与最近 4 周相比，Anthropic 周均 12.47 → 13.12 万亿（+5%），全站周均 179.4 → 249.1 万亿（+39%）：份额下降来自分母。

写法：成立 / 不成立 / 无法判定（缺数据，不当作持平，也不算触发）；加仓条件写满足 / 不满足。

| 规则 | 读数 | 结果 | 按 12-02 数据 |
| --- | --- | --- | --- |
| E1 竞品领先超 90 天，且份额持续下降 | 竞品没有领先（2a.a Anthropic 第一，4 项评测只有 Terminal-Bench 有读数）；OpenRouter token 份额下降 | 不成立 | 不成立 |
| E2 边际承诺强度连续两季偏高，且新增年化收入连续两季下降 | 强度：历史不足；新增额 +10.76 → +27.30 → +21.60（十亿美元），只降一季 | 不成立 | 不成立 |
| E3 降价后推理毛利连续两季下降，且份额下降 | 毛利代理 43.8% → 52.1% → 85.7%，不连续，历史不足；份额下降 | 无法判定 | 不成立 |
| R1（1a） | 两项都历史不足 | 无法判定 | 无法判定 |
| R2（1b） | RPO 覆盖率历史不足；GPU 价格没有连续下跌 | 无法判定 | 无法判定 |
| R3（2a） 窗口缩短或失去第一 | 窗口没有缩短（上一代 3 天，最新一代至今 24 天无竞品追平）；第一保持 | 不成立 | 不成立 |
| R4（2a） 客户数增速放缓且 Ramp 连降 3 个月 | 同比增速 +900% → +1153%；Ramp 采用率没有连续下降 | 不成立 | 不成立 |
| R5（2b） 溢价下降且份额下降 | 溢价只有一期；份额下降 | 无法判定 | 不成立 |
| R6（3） 新增额环比下降或差距持续扩大 | +27.30 → +21.60（增长放缓）；差距只有一期 | **成立** | 成立 |
| R7（4） NRR 单季降幅扩大 | 只有一个时点 | 无法判定 | 无法判定 |
| A1 窗口不短于上一代且保持第一 | 保持第一；窗口不短于上一代 | 满足 | 同左（呈交时为预期值） |
| A2 本季新增年化收入创新高 | +21.60 低于上季 +27.30 | 不满足 | 不满足 |
| A3 边际承诺强度不高于历史水平 | 历史不足 | 不满足 | 不满足 |
| A4 份额都没有持续下降 | OpenRouter token 份额下降；Ramp 采用率、token 支出份额正常 | 不满足 | 满足 |
| A5 当期无减仓信号 | R6 成立 | 不满足 | 不满足 |

汇总（两个时点相同）：退出信号没有；减仓信号只有问题 3 一个（R6），记录、下期复核，不降档；加仓不成立。

- 信号优先级：2a 没有减仓信号（R3、R4 不成立）；放弃 4a 后问题 4 没有份额信号，门控条款不适用。
- 复核点：本次不是。首份季报未发布（约 2027-02），上一个周六（11-28）没有旗舰刚满 8 周。结论为"观察中"。下一个复核点 12-12（Gemini 4 Argon 10-13 发布满 8 周后的首个周六）。
- 加仓禁止窗口：是。首份季报入库前；12-16 解禁日另有 12-09 至 12-23 的窗口，12-12 复核点在窗口内。
- A3 与 E2 要到约 2027-08 才可判（13.2），在此之前加仓条件不可能全部满足。

#### Terminal-Bench 4.1 合并与入库（2026-12-03，用户指示"4.1 采集要合并和入库"）

- 提交与合并：`23e7ac5`（榜单名、方法版本、可比组改为 4.1），合并 `e5c4131`；预演发现 4.1 榜单的 "Fable 5.2" 对不上发布登记（现行旗舰显示未评测），增加别名 `fable-5.2` 后另行提交并合并。只合并这两项，工作树其余改动未合并；未推送。
- 备份：`var/backups/data-before-terminal-bench-41-20261203.sqlite`（quick_check ok）。副本预演 41 条通过、0 隔离。
- 生产入库：经托管队列，任务 `37f904ae-d9f7-5dc4-9be4-bd329f30433f`，运行 `46f248806bd27e41bb74bc47`，41 条通过、0 隔离，0 次模型请求。
- 只读核对：现行旗舰单元格均为 4.1：Fable 5.2 65.76、GPT-6.2 Astra 62.12、Gemini 4 Carbon 64.55、Kimi K3.1 Pro 59.70、DeepSeek V4.1 Flash 1017 38.48。智谱 glm-5.4 未评测。4.0 旧行保留。
- 问题 2a 系统自算：2a.a 正常（Fable 5.2 65.76 对 Gemini 4 Carbon 64.55）；2a.c 正常（上一代 3 天，最新一代至今 24 天无竞品追平），与 13.4 签字的预期值一致。
- 合并后重启 dispatcher 与 serve（主理人 21:03 已结束并停在待审批），`/health` 返回 ok。
- 更正：13.4 修订里"下一次定时采集（首次约 12-04）后才有 4.1 行"不成立，定时采集读的是线上分支，合并前不会有 4.1。

#### 13.8 签字（2026-12-03）

- 用户答复："签字用 12-03 的数据"。签字值为上表"结果"一列（`--as-of 2026-12-03`），"按 12-02 数据"一列只作对照，不作期望值。
- 签字前用生产库重算全部指标：各行读数与表一致。呈交时 R3、A1 的窗口项是预期值，Terminal-Bench 4.1 当日入库后系统算出 2a.c 正常，两条结果不变，只改了读数措辞。
- 签字结果：E1 不成立、E2 不成立、E3 无法判定；R1、R2、R5、R7 无法判定，R3、R4 不成立，R6 成立；A1 满足，A2–A5 不满足。结论"观察中"，加仓不成立。
- 本表是 `ant-thesis-monitor` 任务 7.1 的期望值。

#### Sacra 半年收入修复与披露推算功能合并（2026-12-03，用户指示"一起合并"）

- 提交 `50fefd6`、`d6821ce`，合并 `c1da643`；相关 11 个测试文件 173 项通过。核对脚本与规划文档未提交、未合并；未推送。
- 合并后重启 dispatcher 与 serve（21:53），`/health` 返回 ok，新代码里 `ats data disclosure-derive` 可用。
- 重启日志出现 `workflow chief-daily -> complete`：这是 21:03 那次定时运行的认领状态（重启时重放当天这一拍，直接返回原认领），不是审批结果。只读核对：决策周期 `chief-20261203-130000` 仍为 `pending_approval`，无审批记录、无新订单。
- 只读核对：三条 Sacra 2026 年度行（`336aff75`、`1fe86910`、`55420ced`）仍为隔离，2025 年 46.0 亿美元保留；710 亿观测 `870cef38…` 仍为通过。
- 待核对：合并后首次定时采集为 12-04 07:50 UTC（北京时间 15:50 起），确认没有新的 2026 年度行写入。

### 13.9 观测项覆盖状态（2026-12-03）

覆盖状态只说有没有数据，与判定分开（有读数但期数不够的仍算已覆盖）。已覆盖：文稿口径要的读数能取到；部分：只有部分分项、代理或原文提及；未覆盖：没有可用读数。读数期间取自 2026-12-03 生产库的核对脚本输出，更新方式取自线上 `config/data/schedules.yaml` 与刷新日志。

合计 24 项：已覆盖 13、部分 9、未覆盖 1、已放弃 1。

| 指标 | 覆盖 | 最新读数期间 | 来源与更新方式 | 缺口与限制 |
| --- | --- | --- | --- | --- |
| 1a.a 算力费用 ÷ 收入 | 部分 | 2026-09-30 | 招股书抽取（手工，无定时） | 招股书不分推理与训练，只能用代理（营业成本与余项） |
| 1a.b 承诺付款 ÷ 年化收入 | 已覆盖 | 2026-09-30 | 招股书抽取（手工，无定时） | 仅 1 期 |
| 1a.c 边际承诺强度 | 部分 | — | 招股书抽取（手工，无定时）；读时计算 | 全部承诺合计只有 09-30 一期，比率还算不出 |
| 1b.a GPU 租赁挂牌价 | 已覆盖 | 2026-11-30 | GetDeploying，周 | 第三方挂牌价中位数，非成交价；判定只用 H100 |
| 1b.b RPO 覆盖率 | 已覆盖 | 2026-09-30 | 招股书抽取（手工，无定时）；读时计算 | 仅 1 期（0.1464） |
| 2a.a 智能体评测 | 部分 | 2026-12-03 | 前沿评测探测，周 | 4 项只有 Terminal-Bench 4.1 有读数：SWE-bench Pro 停更，OSWorld 放弃，GDPval-AA 付费 |
| 2a.b 综合评测排名 | 部分 | 2026-11-27 | AA、Epoch，周 | GDPx 需书面授权，未接入 |
| 2a.c 领先窗口 | 已覆盖 | 发布日 2026-11-09 | 评测周采 + 发布登记（人工确认） | 只用 Terminal-Bench 4.1 |
| 2a.d(1) 10 万美元客户数 | 已覆盖 | 2026-09-30 | 招股书抽取（手工，无定时） | 2025-03-31 约 400 家未入库；环比、半年算不出，只有同比 |
| 2a.d(2a) Ramp 采用率 | 已覆盖 | 2026-10 | FRED，周查月度序列 | — |
| 2a.d(2b) Ramp token 支出份额 | 已覆盖 | 2026-11-15 | Ramp 网页，每 10 天 | 追溯修订；仅部分企业；是否参与判定未定 |
| 2a.d(3a) OpenRouter token 份额 | 已覆盖 | 2026-11-23 周 | OpenRouter，周 | 偏开发者与编程工具 |
| 2a.d(3b) OpenRouter 估算花费份额 | 未覆盖 | — | OpenRouter 价格（日）+ 用量（周） | 价格 11-27 起采，还没有完整周 |
| 2b.a 每任务成本溢价 | 已覆盖 | 2026-11-27 | AA，周 | 仅 1 期；GDPx 未接入 |
| 2b.b 推理毛利 | 部分 | 2026-09-30 | 招股书抽取（手工，无定时） | 未披露推理毛利率，用代理 |
| 2b.c 旗舰 token 价格 | 已覆盖 | 2026-12-03 | OpenRouter 价格，日 | 整月数不足，约 2027-03 起可比较跌幅 |
| 3a 新增年化收入与宣传差距 | 已覆盖 | 2026-09-30 | 招股书抽取（手工，无定时）；Sacra、TickerTrends 周采作辅 | 差距只有 1 期 |
| 3b 非编程产品披露 | 部分 | 424B4 | 招股书抽取（手工，无定时） | 没有单独披露的产品收入，只有原文提及 |
| 3c 收入结构与行业案例 | 已覆盖 | 2026-09-30 | 招股书抽取（手工，无定时） | 定性项，监测里由模型判读 |
| 3d 非编程评测 | 部分 | 2026-11-27 | AA，周 | 5 项只有 AA 金融、法律两项有读数；GDPx 未授权，另两项付费 |
| 4a 竞品发布后份额回撤 | 已放弃 | — | — | 用户 2026-12-03 决定 |
| 4b 云渠道占比与绝对额 | 已覆盖 | 2026-09-30 | 招股书抽取（手工，无定时） | 单季额由相减得出 |
| 4c 生态嵌入 | 部分 | 424B4 | 招股书抽取（手工，无定时） | 只有零星原文提及，没有嵌入状态数据 |
| 4d NRR、GRR | 部分 | 2026-09-30 | 招股书抽取（手工，无定时） | NRR 约 900% 仅 1 期；GRR 未披露 |

后续要处理（供第 14、16 组与 `ant-thesis-monitor`）：

- 以招股书抽取为来源的 12 项没有定时任务。首份 10-Q（约 2027-02）后要先有 ANT 的 SEC 例行采集（16.2 启用后），再跑抽取（调模型）并人工确认。
- 12-04 是 4.1 评测探测、AA、Epoch 与 Sacra 的下一个定时窗口，需只读核对；其中 4.1 与 Sacra 是合并后的首次定时采集。

## 14. 纳入例行刷新与运维看板

### 14.1 任务清单（2026-12-04 起草，同日用户确认）

时间为 UTC，SEC 两个班次为台北时间。“最近运行”“数据最新时间”是 12-04 08:10（北京时间）的读数，早于当天的周任务。

| 任务名 | 规范来源标识 | 频率 | SLO（天） | 上游 | 最近运行 | 看板数据最新时间 |
| --- | --- | --- | --- | --- | --- | --- |
| epoch_capabilities_index_p7d_ingest | epoch_capabilities_index | 每 7 天 07:40 | 10 | Epoch 公开数据文件 | 11-27 成功 | 入库 11-27 |
| artificial_analysis_indices_p7d_ingest | artificial_analysis_indices | 每 7 天 07:50 | 10 | AA 免费接口 | 11-27 成功 | 入库 11-27 |
| getdeploying_gpu_prices_weekly_ingest | getdeploying_gpu_prices | 周二 08:10 | 10 | GetDeploying 周度文件 | 12-01 成功 | 入库 12-01 |
| openrouter_pricing_p1d_ingest | openrouter_pricing | 每天 07:45 | 2 | OpenRouter 模型清单 | 12-03 成功 | 入库 12-03 |
| openrouter_rankings_p7d_ingest | openrouter_rankings | 每 7 天 08:00 | 10 | OpenRouter 排行 | 12-03 成功 | 入库 12-03 |
| frontier_ai_capability_model_discovery_p7d | frontier_ai_capability | 每 7 天 07:20 | 10 | 第三方榜单 | 11-27 无新数据 | 入库 12-03（手动） |
| frontier_ai_capability_benchmark_probe_p7d | frontier_ai_capability | 每 7 天 07:25 | 10 | 第三方榜单 | 11-27 无新数据 | 同上 |
| frontier_ai_capability_official_release_probe_p7d | frontier_ai_capability_official_lab | 每 7 天 07:27 | 10 | 实验室模型卡 | 11-27 成功 | 入库 11-27 |
| frontier_ai_capability_full_audit_p7d | frontier_ai_capability | 每 7 天 07:35 | 10 | 同上榜单 | 11-27 无新数据 | 入库 12-03 |
| frontier_ai_labs_revenue_p7d_refresh | sacra_public_company_profiles、tickertrends_public_research | 每 7 天 07:50 | 10 | Sacra、TickerTrends | 11-27 成功（部分行暂缓） | 入库 11-13，数据期显示 2030（见下） |
| ramp_ai_index_fred_weekly | ramp_ai_index_fred | 周五 08:25 | 10 | FRED | 11-27 无新数据 | 入库 11-12 |
| ramp_ai_index_p10d_probe | ramp_ai_index | 每 10 天 07:30 | 35 | Ramp 网页 | 12-03 无新数据 | 入库 11-24 |
| defeatbeta_sec_index_daily | defeatbeta_sec_filing_index | 每天 08:00 | 3 | DefeatBeta 索引 | 12-03 无新数据 | 未登记 |
| sec_edgar_discovery_morning / evening | sec_edgar_submissions_index | 06:00、18:00（台北） | 3 | EDGAR，仅财报日前 3 天到后 1 天的公司 | 12-04 无新数据 | 未登记 |
| sec_official_body_morning / daily | sec_edgar_filing_body | 06:00、18:00（台北） | 3 | 上述索引 | 12-04 成功（预算顺延） | 发布 12-01 |

随 ANT 启用（16.2）才会展开的任务：`consensus_daily:ANT`、`company_financials_sec_daily:ANT`、`company_financials_weekly:ANT`；ANT 的财报日历与 SEC 发现也在启用后才覆盖。按任务 14 的顺序约束，启用后验收。

不设定时任务的计算与操作（第 1–3 项与任务 14 原文不一致；用户 2026-12-04 按建议确认，任务 14.1、14.6 的表述已改）：

| 项 | 现在怎么运行 | 说明 |
| --- | --- | --- |
| 披露指标抽取 | 手动 `disclosure-extract`，人工确认后发布 | 调用模型；首份 10-Q 约 2027-02 |
| 派生比率 | 读取时重算（design D13） | 没有任务行，看板上没有单独的数据最新时间 |
| 估算花费份额 | 读取时计算 | 同上；看板只能看两个上游任务 |
| 发布候选 | 读取时计算 | 任务原文已写明不设任务 |
| 时点值推算 `disclosure-derive` | 手动 | 操作员动作 |
| 注册文件补采、本地文件入库 | 一次性 | 不进例行 |

### 14.2 登记与调度配置（2026-12-04 只读核对）

- `ats data config` 退出码 0，catalog 校验 `valid=True`。
- `python -m ats.data.refresh validate` 通过。
- 上表任务的来源标识都在 `structured.yaml` 或 `unstructured.yaml` 登记；全部启用的采集任务没有未登记来源。上表任务都声明了频率与 `freshness_slo_days`。

### 14.3 中文注释（2026-12-04 只读核对）

- `tests/test_ops_dashboard.py` 17 项通过。
- 线上 `/dashboard/sources` 页面“缺说明”出现 0 次。

### 14.4、14.5 当前状态与发现（2026-12-04）

控制器由 launchd 触发（`refresh_controller_ticks.invocation_kind=launchd`）。上表任务最近一次运行没有失败；12-04 下午的周任务尚未运行，之后补运行记录与看板对账。

发现两个问题（当天用户要求修改，见下节）：

1. **TickerTrends 连续 4 次采集失败，看板仍显示正常。** 11-06、11-13、11-20、11-27 的来源检查都是 `validation_failed`。原因：归档接口现在拒绝 `offset=0`（返回 400，`param=offset, Invalid value`）；去掉该参数返回 200。同组的 Sacra 成功，任务记为 `succeeded partial_rows_held_back`，所以灯色没变。
2. **实验室收入的数据期显示 2030。** 来源是 Sacra 的收入预测行（期间 2030）被当成最新数据期。

不属于本 change、看板上已是红或黄的任务：`us_census_btos_weekly`、`tw_ic_exports_monthly`、`factset_month_end_ingest`、`company_financials_weekly.SKHY`。

### 14.5 两个看板问题的修复（2026-12-04）

1. **TickerTrends 采集失败。** 实际原因不只是 `offset`：归档接口不再接受任何 `offset`，返回格式也改成 `{"posts": [...], "nextCursor": ...}`。改为按游标翻页。
2. **组内来源失败不再显示正常。** 多来源的 `release-check` 任务里，有来源给不出数据时，运行记录写 `partial_route_failed:<来源>`。看板沿用既有规则：第一次标黄，连续第二次标红，并随状态变化推送。
3. **数据期。** Sacra、TickerTrends 报告的数据期只取已发生的期间：不计预测行和未过完年度的“全年实现值”，按期间结束日排序。

修复前的本地验证：
- 相关测试 145 项加 70 项通过，1 项跳过。
- 用新代码对线上页面做一次只读发现（不写库）：TickerTrends 得到 9 个候选，没有单篇失败；两个来源的数据期都是 2026-10。
- 看板上的旧值要到下一次来源检查后才会更新。

### 14.6 读取时计算跟随上游（2026-12-04，部分完成）

脚本与结果：`var/review/ant-task14-20261204/read_time_replay.py`，对生产库只读回放。

| 项 | 上游更新 | 上游失败或缺数据 |
| --- | --- | --- |
| 派生比率 | `as_of` 11-25（发布前）返回空；现在读出 RPO 覆盖率 0.1464、宣传与 GAAP 差距 31.76 亿美元（期间 09-30） | 缺输入的比率为 `not_computable` 并列出缺哪一项（`tests/test_disclosure_ratios.py`） |
| 估算花费份额 | `as_of` 11-28 的最新一周是 11-16；12-03 排行采集后最新一周是 11-23 | 价格缺口超限时该周为“无价格数据”，不回填（`tests/test_openrouter_pricing.py`） |

相关测试 53 项通过。**未完成**：价格从 11-27 开始采集，还没有任何一周有估算值。首个估算周是 11-30 至 12-06，预计 12-10 排行采集后可读；届时核对读数前移，再勾选 14.6。

### 14.7 故障注入（2026-12-04）

对象：`getdeploying_gpu_prices_weekly_ingest`。

做法与原计划不同：采集器的下载地址写在代码里，改配置地址不会生效。改为只让一次手动运行的进程访问不到 `getdeploying.com`（`var/review/ant-task14-20261204/fault_sitecustomize.py`），仓库代码与配置未改。

| 核对项 | 结果 |
| --- | --- |
| 失败记录 | 15:24 运行 `failed`；采集记录 `unreachable`，`getdeploying_unreachable:fault_injection_14_7_unreachable` |
| 数据不受影响 | 失败后仍是 877 行，未写入 |
| 看板 | 标黄“最近一次运行失败”，出现在页面顶部的异常列表（`sources_after_failure.html`） |
| 飞书推送 | 状态变化 1 条推送成功（`changes: 1`） |
| 当日日报 | 同一次触发发出日报（当天首次触发），过去 24 小时“失败 1”，需处理列表含本任务 |
| 恢复 | 15:25 不带开关再跑，`succeeded`，发布 16 行；回到绿色并推送恢复 1 条（`sources_after_recovery.html`） |
| 其他任务 | 注入前后非绿任务都是原有 4 个：`company_financials_weekly.SKHY`、`factset_month_end_ingest`、`tw_ic_exports_monthly`、`us_census_btos_weekly` |

背景：机器当天 15:00 重启，08:00 之后没有定时刷新，所以当天日报由这次手动触发带出。

### 14.4 例行运行实测（2026-12-04，ANT 启用前的部分）

12-04 的定时触发在 16:22（北京时间）开始、17:18 结束，到期 91 项，实际执行 53 项：成功 31、无新数据 22、失败 0。下表是清单里每个任务最近一次由 launchd 触发的运行（`claimed_at` 为 UTC）。

| 任务名 | 窗口 | claimed_at | 状态 | 原因 |
| --- | --- | --- | --- | --- |
| epoch_capabilities_index_p7d_ingest | 12-04 | 12-04 08:22 | succeeded | |
| artificial_analysis_indices_p7d_ingest | 12-04 | 12-04 08:22 | succeeded | |
| getdeploying_gpu_prices_weekly_ingest | 12-01 | 12-01 08:50 | succeeded | |
| openrouter_pricing_p1d_ingest | 12-04 | 12-04 08:22 | succeeded | |
| openrouter_rankings_p7d_ingest | 12-03 | 12-03 08:42 | succeeded | |
| frontier_ai_capability_model_discovery_p7d | 12-04 | 12-04 08:22 | succeeded | |
| frontier_ai_capability_benchmark_probe_p7d | 12-04 | 12-04 08:22 | no_change | |
| frontier_ai_capability_official_release_probe_p7d | 12-04 | 12-04 08:22 | succeeded | |
| frontier_ai_capability_full_audit_p7d | 12-04 | 12-04 08:22 | no_change | |
| frontier_ai_labs_revenue_p7d_refresh | 12-04 | 12-04 08:22 | succeeded | partial_rows_held_back |
| ramp_ai_index_fred_weekly | 11-27 | 11-27 09:13 | no_change | upstream_no_change |
| ramp_ai_index_p10d_probe | 12-03 | 12-03 07:32 | no_change | upstream_no_change |
| defeatbeta_sec_index_daily | 12-04 | 12-04 08:22 | succeeded | index_metadata_only |
| sec_edgar_discovery_morning | 12-04 | 12-03 22:55 | no_change | |
| sec_edgar_discovery_evening | 12-03 | 12-03 10:48 | no_change | |
| sec_official_body_morning | 12-04 | 12-03 22:55 | succeeded | partial_budget_deferred |
| sec_official_body_daily | 12-03 | 12-03 10:48 | succeeded | partial_budget_deferred |

`ramp_ai_index_fred_weekly` 的 12-04 窗口是 08:25 UTC，晚于本轮开始时间，下一轮才运行。

修复后的首次生产运行（`frontier_ai_labs_revenue_p7d_refresh`）：

- TickerTrends：发现 45 行，新增 6，未变 39，没有单篇失败。
- Sacra：发现 8 行全部未变；另有 1/9 个候选被质量门挡下（`partial`，该行本次未查）。没有新的 2026 年度行，库里最后一次是 10-30（已隔离）。
- 两个来源的数据期都是 2026-10。

TickerTrends 新增的 6 行（原文摘录供抽查）：

| 实体、指标 | 期间 | 值（亿美元） | 身份 / 状态 | 原文 |
| --- | --- | --- | --- | --- |
| Anthropic 年化收入 | 2026-10 | 800 | third_party_estimate | "The Journal's reporting provides an external reference point for our October tracking, placing Anthropic above the same $80 billion threshold captured by TickerTrends." |
| Anthropic 年化收入 | 2026-10 | 800 | media_reported（WSJ） | "Anthropic's annualized revenue run rate topped $80 billion at the end of October, up from the previous month, according to The Wall Street Journal…" |
| Anthropic 年化收入 | 10-30 | 823.3 | third_party_estimate | "TickerTrends tracked Anthropic's company-wide annualized revenue run rate at $82.33 billion as of October 30, 2026…" |
| Anthropic 过去期间收入 | 2026-Q3 | 168 | media_reported（FT），conflict | "Anthropic generated $16.8 billion in Q3 revenue, according to the Financial Times…" |
| OpenAI 年化收入 | 08-27 | 445 | third_party_estimate | "…from $44.50B on August 27 to $50.44B on September 24." |
| OpenAI 年化收入 | 09-24 | 504.4 | third_party_estimate | 同上句 |

待用户判断：前两行原文是"超过 800 亿"，入库为 800 的点值；第一行引用的是 WSJ 的门槛，却记为 TickerTrends 自己的估计。本次未改数据。Q3 的 conflict 来自与 Sacra 的 169.56 亿美元不一致。

同轮的只读核对：

- Terminal-Bench 4.1：本轮新增 1 行（GLM-5.4，44.24，12-02，Claude Code），没有新增 4.0 行。
- Epoch：264 行。与 11-27 相比中位变动 0.06%、最大 3.2%。Fable 5.2 173.4→172.87，GPT-6.2 Astra 172.82→171.38，Gemini 4 Carbon 169.68→168.89，Opus 5.5 168.67→168.27。
- AA 指数：1461 行。与 11-27 相比各指数中位变动约 0.6%–0.7%，个别序列最大 20%。
- `us_census_btos_weekly`（不属于本 change，此前为红）本轮成功。

### 14.5 看板状态对账（2026-12-04，ANT 启用前的部分）

页面快照 `var/review/ant-task14-20261204/sources_after_scheduled_run.html`（17:22 前后读取），脚本 `dashboard_reconcile.py`。

- 清单里 17 个任务的"最近尝试""最近正常运行""上次拿到新数据"三个时间与账本逐项一致。
- "数据最新"：`defeatbeta_sec_index_daily` 与两个 SEC 发现任务显示"未登记"，没有用运行时间代替；其余 14 个任务显示入库或发布时间。
- 17 个任务全部为绿色。全页非绿的是原有项：`company_financials_weekly.SKHY`、`factset_month_end_ingest`（红），`tw_ic_exports_monthly`（黄）。
- 实验室收入的数据期显示 2026-10（修复前为 2030）。

**14.4、14.5 暂不勾选**：随可交易名单生效的 ANT 任务（一致预期、公司财务、SEC 发现与正文等）要在 16.2 启用后验收。

## 16.3 解禁日（2026-12-07，部分记录）

用户 2026-12-07 确认：首个解禁批次为 **2026-12-15**。

依据：424B4 封面写明招股书日期为 2026-11-18；分批解禁的日期按“招股书日期之后第 N 天”计算。原文摘录在主目录 `var/review/ant-lockup-20261207/lockup_424b4_excerpt.txt`。

| 批次（招股书日期后第 N 天） | 日期 | 指南文稿原写（按 11-19 起算） |
| --- | --- | --- |
| 27 | 2026-12-15 | 12-16 |
| 48 | 2027-01-05 | 01-06 |
| 62 | 2027-01-19 | 01-20 |
| 76 | 2027-02-02 | 02-03 |

另有按 FY26、Q1、Q2 财报发布日相对计算的批次，财报日公布前无法定日期。

用户同日表示：禁止加仓的解禁窗口规则，以及 16.3 与解禁日的关系，重要性不高。16.3 的基线表逐项“已核对”与文稿回填尚未做，本任务不勾选。

## 16.1 试运行（2026-12-07，只跑 ANT，隔离沙箱，部分记录）

沙箱 `var/isolated/ant-trial-20261207/`（主目录，不入库）：生产配置加启用补丁，数据库与产物目录全部重定向，禁止券商写入；模型请求由包装层计数并设上限，逐条记入 `evidence/requests-brief.jsonl`。范围按用户 2026-12-07 的决定："只跑 ANT"。

| 项 | 结果 |
| --- | --- |
| 信息简报 | 候选 8 条；去重后 5 个不同标题，按标题人工核对误匹配 0；模型请求 7 次（其中 1 次抽取因输出长度截断） |
| 基本面例行 | ANT 发布"未覆盖"缺口投影，0 次模型请求 |
| 技术面 | ANT 发布"历史不足"占位（200 根不足），0 次模型请求 |
| 风控日报 | ANT 归入"L1 AI应用层（Token经济）"，占净值 6.1%，不再列"未分层" |
| 主理人周期 | 进入且不阻断（沙箱整轮已跑，1 次请求，不下单），见下 |

### 主理人周期对 ANT 缺口的处理（门检查，不调模型）

走真实决策周期的同一条路径（`decision_requirements.standalone` → `assemble.build_chief_snapshot`；脚本 `scripts/chief_real_path.py`、`chief_real_path_fresh.py`，输出 `evidence/chief_real_path*.out`、`cov_probe` 逐标的读数）：

- **沙箱原样跑：快照不完整**（唯一缺口 `fundamental_analysis ANT uncovered`）。原因不在 ANT：沙箱里其他 18 个标的的例行基本面读数已 86 小时，超过 72 小时窗口，被算作"无可用读数"；缺失数超过 `MAX_UNCOVERED_FUNDAMENTAL = 4` 的上限，规则按"整体故障"处理，ANT 因此留在例行模式里，被快照判为未覆盖。这是沙箱数据陈旧（周末后）造成的，**不是代码缺陷**。
- **把其他标的的例行窗口放宽到 30 天**（等价于生产里它们当日有新读数）：`fundamental_uncovered = ['ANT']`，`complete: True`，缺口 0，ANT 的简报与技术面均为 `fresh`。即 ANT 占 4 个名额中的 1 个，周期不阻断；风控的 `fundamental_uncovered` 规则对它只允许持有或减仓（`risk/checks.py:268`）。
- 未做：沙箱里完整跑一轮主理人（需要实时账户读数与模型请求，且其他标的数据陈旧，结果没有代表性）。第一次真实的主理人运行在 16.2 启用后的 21:00 周期，届时核对。

更正：本小节此前写"被 ANT 的缺口投影阻断、需要修复"，结论有误，已改。

### 启用配置使 9 个研究任务的配置谱系变化（2026-12-07，沙箱，0 次模型请求）

在沙箱里把"主理人单轮"推进到 `dr.validate`（`scripts/run_cli.py` 的 `__chief_once__`，`ATS_TRIAL_CAP=0`，输出 `evidence/chief-dry.*`）：
- 放宽沙箱里各任务的新鲜窗口后，快照完整，再往下卡在 `fixed input/vintage lineage differs: dispatcher:layer-review:layer:L1_app`。
- 逐任务比对计划要求的 `config:<路径>@<摘要>` 与现存最新投影（`scripts/lineage_probe.py`，输出 `evidence/lineage_probe.out`）：**8 个层评审 + 1 个行业复核**的现存投影都缺 `config/sectors/ai_hardware.yaml` 的新摘要；信息简报、基本面、技术面、宏观不受影响。
- 原因：启用补丁改了 `sectors/ai_hardware.yaml`（L1 名单加 ANT），所有读它的任务的历史投影都落在旧摘要上。这与 11-25 层评审跑在未提交配置上的那次同类。

后果：启用（16.2）合并之后，第一个决策周期要先**重算 8 个层评审和 1 个行业复核**，主理人才能通过谱系检查；单独拿现存投影跑 `ats chief run`（不经调度器重算）会被阻断，这是预期行为。近 10 天的历史用量：层分析师每次约 6–14 次请求、层轮动 1–2 次，合计每次不到 0.1 美元；主理人每天 1–2 次，每次约 17 万输入 token、约 0.03 美元。

### 沙箱重算与主理人单轮（2026-12-07，用户放行上限 24 次）

步骤与请求数（`evidence/requests-*.jsonl`；本节合计 22 次，加上简报 7 次共 29 次，本节在放行上限 24 之内）：

| 步骤 | 请求 | 结果 |
| --- | --- | --- |
| `workflow run --task sector-review`（周六链路：8 个层评审 + 行业复核） | 16 | 7 个层评审完成；L8 因第 17 次请求被上限拦下 |
| 同一命令补跑 | 5 | 7 个层复用；L8 与行业复核完成；"结构分析"3 次和"轮动综合"1 次因上限被拦（报"连接错误"），行业复核降级发布 |
| 主理人单轮（干跑，停在审批中断前，不放行任何订单） | 1 | 周期进入，`gap_report` 为空，未阻断 |

- 沙箱里原样重算后，8 个层评审与行业复核的谱系与新配置一致，主理人通过 `dr.validate`；这印证上一小节：启用后第一个周期要先重算这 9 个任务。
- 主理人产出 6 笔正股减仓（NVDA、NVDL、SNDK、GOOG、COHR、TSM），**没有涉及 ANT**；账户处于风控 EMERGENCY（回撤 -28.81%），本轮只减不加。周期终态 `risk_rejected` 的原因是订单规范化失败：`quote_outside_regular_session`（沙箱在美东周日晚运行，休市无报价），与 ANT 无关。
- 局限：行业复核的两个模型步骤被上限拦下而降级，主理人读到的行业复核不完整；为了让其他标的的旧读数通过新鲜度检查，沙箱把所有任务的新鲜窗口放宽到 30 天。因此本轮证明的是"周期进入且 ANT 的未覆盖不阻断"，不证明当晚决策质量。主理人上下文里 ANT 那一行的文字没有存下来，未逐字核对。

## 15.1 阶段关口：全量回归（2026-12-07）

测量：干净工作树，提交 368ffc7（ANT 第 1–14 组全部合入，含 16.3 之前），`PYTHONPATH=<工作树>/src`，用时 25 分 24 秒。结果文件在主目录 `var/test_runs/`：`ant-15.1-full.{log,xml}`；对比 `ant-15.1-compare.txt`（`compare_junit.py`，基线为 11-12 的 `switch-10-full.xml`：21 失败 / 3660 通过）。

| | 失败（含错误） | 通过 | 跳过 |
| --- | --- | --- | --- |
| 基线 11-12 | 21 | 3660 | 0 |
| 本次 | 81（59 失败 + 22 错误） | 4186 | 12 |

对比报告"新增失败"61 项、"仍失败"20 项、"已恢复"1 项。

**归因**：把这 61 项所在的 12 个测试模块，放到 ANT 第 1 组之前的干净提交（`6d8f24c`，同样的新建工作树环境）重跑：**61 项全部在没有 ANT 代码的提交上同样失败**，归因到本 change 的新增失败为 0。

61 项的构成（与 ANT 无关）：
- `test_phase_f_research_gate`、`test_phase_f_snapshot_dependencies`、`test_phase_f_opinion_execution` 等 44 项：决策路径夹具，与 `docs/TEST_BASELINE.md` 登记的"决策路径夹具债"同类。
- `test_factset_*_local` 等 17 项：需要主目录 `var/data_artifacts` 下的本地 PDF，新建工作树里没有，属环境差异。
- 其余零散几项（`test_layer_review`、`test_schedule_owner_switch`、`test_event_components` 等）同样在 ANT 前的提交上失败。

15.1 勾选。

## 16.2 启用（2026-12-07，启用与当晚定时运行均已核对）

用户 2026-12-07 确认"现在启用，批准补跑"。证据在 `var/review/ant-activation-20261207/`。

| 步骤 | 结果 |
| --- | --- |
| 合并前测试（临时工作树里先合并，再跑配置、层、风控登记、名册、新股基本面等 16 个模块） | 195 通过、2 失败；2 个失败（`test_sector_allocation_projection_published_with_input_refs`、`test_config_lineage_content_hash[sectors/ai_hardware.yaml]`）都在 15.1 对比里归因为"ANT 之前的提交同样失败" |
| 合并 `feat/ant-activation`（`933c0ec`）进主目录 | `76d5d91`，12:13（台北）；改 `pead.yaml`、`risk.yaml`、`sectors/ai_hardware.yaml`；不推送、不重启（`risk.yaml` 与 targets 每次运行重新读取；`get_config` 缓存的只有 `settings`、`watchlist` 和 `risk.limits`，本次未改） |
| 生产补跑 `workflow run --task sector-review --scope-kind sector --scope-id ai_hardware`（周六链路） | 两次共 **27 次**模型请求（第一次 17：层分析 8、证据裁决 9；第二次 10），约 0.04 美元；比估算的约 21 次多 6 次，原因是第一次 L2_cloud 的模型输出缺字段（校验失败）而重来。最终 8 个层评审 + 行业复核全部成功 |
| 配置谱系检查（`lineage_check.py`，零请求，对生产库） | 8 个层评审与行业复核的配置谱系已与新配置一致；只剩 ANT 自己的 3 个任务（简报、基本面、技术面）"无投影"，将由今晚的定时运行产出 |
| 完整决策路径检查（`gate_check.py`） | 快照不完整，缺口恰为 ANT 的简报、基本面、技术面三项"缺失"；符合预期，今晚 19:00 简报、20:00 基本面与技术面（都在 21:00 主理人之前）产出后才应通过 |

**启用当时未完成（已在下文"当晚定时运行"补齐）**：合并后第一次信息简报（19:00）、基本面（20:00）、技术面（20:00）与主理人（21:00）定时运行的结果，以及 12-07 之后的数据刷新里 ANT 任务（14.4/14.5 的 ANT 部分）。

### 当晚定时运行（2026-12-07 21:37 起只读核对，未发任何模型请求）

读取：`var/ats.sqlite`（`agent_runs`、`task_projection_envelopes`、`llm_calls`、`decision_cycles`）、`var/logs/dispatcher.err.log`、`var/data_refresh.sqlite`、看板 `/dashboard/sources`（21:39 抓取）。

| 运行 | ANT 结果 | 模型请求 | 判定 |
| --- | --- | --- | --- |
| 19:00 信息简报（`run-237714f4…`，ANT 于 19:11–19:13 处理） | 候选 8、选中 5、推迟 3、抽取 6 条事实，`published_with_deferred`；4 个事件分量：Baird 首次覆盖 Outperform/125 美元、CLSA 首次覆盖 Hold/105 美元、ANT 周一涨近 16%、SpaceX 因 Anthropic 等租用算力 AI 收入大增（标为传导、作用于层） | 7（抽取 6、事件评级 1），0.003 美元 | 通过。3 个来源都以 Anthropic 为主题，无误匹配；与 16.1 沙箱的 7 次一致 |
| 20:00 基本面例行 | `coverage.status = uncovered`，`reason = no_earnings_history`，"基本面未覆盖：无财报历史" | 0 | 通过 |
| 20:00 技术面 | `insufficient_history`，"历史不足（11 < 200 根）"，信号 `unavailable` | 0 | 通过 |
| 21:00 主理人 | 21:00、21:05、21:16 三次失败，原因都是宏观复核投影 `freshness_unconfirmed`（`dispatcher:macro-review:portfolio:…`），与 ANT 无关；21:28 的定时触发进入周期 `chief-20261207-132845`，21:33 为 `pending_approval` | 主理人 1 次（0.018 美元） | ANT 部分通过：`fundamental_uncovered = ["ANT"]`；快照含 ANT 简报与技术面；修订中 ANT 为"持有"，"加仓 ANT 博纳指纳入"列为考虑未采纳（理由：降风险状态禁止新买、无近期基本面研究、技术面历史不足）；风控复核含 `entity:ANT` 敞口 |

补充说明：
- 主理人成功前，21:27 有一轮宏观复核、ANT 简报与基本面例行的重跑（`run-afbe84a3…`，ANT 简报复用抽取，只多 1 次事件评级请求）。调度器在 21:05、21:16、21:33 各重启一次，同时主目录有他人未提交的主理人/决策需求代码在改，这轮重跑不是本核对发起的。宏观复核新鲜度失败的根因未查，不在本 change 范围。
- 21:04 生成了 ANT 的风险项登记（1 次请求）：6 个种子键（1a、1b…）都在，状态按材料判读，种子配置生效。

### 当晚数据刷新与看板对账（14.4、14.5 的 ANT 部分）

| 任务 | 运行记录 | 看板 | 判定 |
| --- | --- | --- | --- |
| `consensus_daily.ANT` | 12-06、12-07 两个窗口均 succeeded | 正常 | 通过 |
| `chain_evidence_daily.ANT` | no_change（`no_print_in_window`） | 正常 | 通过 |
| `sec_edgar_discovery_*` / `sec_official_body_*`（全局任务） | no_change | 正常 | 通过 |
| `company_financials_sec_daily.ANT` | 12-06 窗口 3 次、12-07 窗口 6 次尝试全部 failed，`command_or_result_failed`；对应入库运行（如 `b16ab3d0…`）状态 `zero_match`，发现 0 条 | 异常 · 从未正常运行；飞书 12:48 已推送 | **不通过**：companyfacts 还没有 ANT 的 XBRL 事实，结果是 `zero_match`；刷新分类（`src/ats/data/refresh.py:795`）只接受 succeeded/no_change 等状态，于是判失败并每小时重试。与 14.4"首份 10-Q 前与 ANT 财报相关的任务应为 no_change，不能是失败"冲突 |
| `company_financials_weekly.ANT`（DefeatBeta） | 启用后还没到周计划时间，无记录 | 异常 · 从未正常运行；飞书 12:48 已推送 | 待周六首跑；另外全部 19 个标的的该周任务 12-05 均失败，是既有问题 |

看板与运行记录逐项一致（最近尝试、最近正常运行、灯色与原因），14.5 的"对账一致"成立；但 14.4 的 ANT 部分有上面一项不通过，两项都不勾选。修复要在"来源层把首份定期报告前的 zero_match 记为 no_change"和"刷新分类放宽"之间取舍，先给用户方案。

**结论**：16.2 的验收（配置与登记测试通过；合并后第一次简报、基本面、技术面、主理人定时运行结果写入本节）满足，勾选。主理人前三次失败与 ANT 无关，已如实记录。

补充核对（2026-12-07 21:45，只读，0 次模型请求）：
- 主理人 21:00 被阻断的根因：宏观复核时效为 7 天（`planning.FRESHNESS_SECONDS["macro-review"]`）；12-05（周六）09:00 的定时宏观复核因模型接口 `Connection error` 以 `incomplete` 结束（`dispatcher.err.log` 12-05 09:11:19），上一份成功的宏观复核停在 11-28 01:00 UTC，到 12-07 21:00 已约 9.5 天。21:25 的手动宏观复核（`dd97a07d…`）补上后周期才进入。与 ANT 启用无关，不需回退 76d5d91。
- SEC 发现任务"通过"不等于覆盖了 ANT：`sec_edgar_discovery_*` 只查"财报前 3 天到后 1 天"的公司，而 ANT 的财报日历两个源当晚都报无日期（`finnhub-cal:ANT`、`yf-cal:ANT`，20:02）。在 ANT 有财报日期前，SEC 发现与正文不会为它运行；真实验收仍在 `ant-data-followups` 1.1。
- `company_financials_sec_daily.ANT` 修复（8ff7616，来源层：没有任何定期报告事实时记为 no_change，原因 `no_periodic_filing_yet`）：12-07 22:33 定时重试为 `no_change`（入库运行 `2bceeb4e…`），看板灯色"正常"、连续失败清零。14.4、14.5 的 ANT 部分仍不勾：`company_financials_weekly.ANT` 尚未到周计划时间。
- 14.5 另有一处待定（22:35 看板）：`company_financials_sec_daily` 各标的行的"数据最新"都显示"入库 12-02 15:41"，是整个数据集的最近入库时间，不是该标的自己的；ANT 没有任何 SEC 财务数据，按 14.5"取不到时显示'未登记'"应为"未登记"。这是看板既有口径（12-04 核对 17 个任务时未区分），勾选 14.5 前要先定：改看板按标的取，还是接受数据集口径。
- 处理（2026-12-08，用户选"按标的取"）：看板对按标的拆分、且数据源保存按标的结构化序列的任务（SEC 财务、第三方周度财务、公司 IR 财务、一致预期四组），改为取该标的自己的最近入库时间；三组公司财务同时显示该标的已结束期间中最晚的数据期。该标的没有数据时显示"未登记"，不再借用同一数据源的统一时间。规格增量补一条（`specs/workflow/ops-dashboard`）。看板定向测试 18 项通过；重启 serve 后 12-08 看板摘录如下：

  | 任务 | 标的 | 数据最新（改后） |
  |---|---|---|
  | company_financials_sec_daily | ANT | 未登记（原显示"入库 12-02 15:41"） |
  | company_financials_sec_daily | GOOG | 入库 10-30 15:12，数据期 2026-09-30 |
  | company_financials_sec_daily | NVDA | 入库 10-22 11:38，数据期 2026-07-26 |
  | company_financials_sec_daily | MRVL | 入库 12-02 15:41，数据期 2026-10-31 |
  | company_financials_weekly | ANT | 未登记（原显示"入库 11-21 17:12"） |
  | company_financials_weekly | SKHY | 未登记（DefeatBeta 无 SKHY，原同样借用 11-21） |
  | company_financials_weekly | NVDA | 入库 11-21 15:40，数据期 2026-10-31 |
  | company_financials_issuer_ir_daily | SKHY | 入库 12-01 15:49，数据期 2026-09-30 |
  | consensus_daily | ANT | 入库 12-07 15:02（一致预期不显示数据期） |

  按标的查询耗时 0.81 秒，整页加载约 1.7 到 2.1 秒。14.5 的 ANT 部分"取不到时显示'未登记'"现已满足；仍等 `company_financials_weekly.ANT` 周六首跑后与 14.4 一起对账再勾选。
- `company_financials_weekly.ANT` 副本库试跑（2026-12-08，用户要求不等周六；生产库 `.backup` 到会话临时目录，数据库、原始件、文档根都指向副本，0 次模型请求，1 次 DefeatBeta 读取，副本用后已删）：
  - DefeatBeta 快照（修订 `b91d5f9b…`，12-07 13:55Z）已含 ANT 938 行：年度 FY2023–FY2025；季度 2025-09-30、2025-12-31、2026-09-30 三表齐全，2026-06-30 仅资产负债表，2026 年第一、二季度无利润表。
  - 入库结果 `succeeded`：接受 64、隔离 0。期间：年度 3 个、季度 3 个、时点 4 个；TTM 行被日期格式过滤，不入库。
  - 数值与 424B4（11-19）一致：2026 年第三季度收入 169.56 亿美元（招股书"$17.0 billion for the three months ended September 30, 2026"），FY2025 收入 45.85 亿、净亏损 419.65 亿。Yahoo 的 TTM（收入 352.82 亿、净亏损 1208.97 亿）= FY2025 + 2026 年前九个月 − 2025 年前九个月（收入 45.85+332.42−25.45；净亏损 419.65+1040.39−251.07），是截至 2026-09-30 的滚动四季，不是 2026 财年；亏损主要来自营业外公允价值变动（2026 年前九个月其他收支净额 −1023.62 亿），TTM 经营亏损约 41 亿。
  - 读取侧：入库后 ANT 仍没有完整报告包（2026-09-30 缺季度 EPS，DefeatBeta 只给年度和 TTM 的 EPS），`_select_report_package` 与成分股财务读取均为空，与生产库一致。基本面覆盖判定读 PEAD 季度档案的实际值，不读这份数据，"无财报历史"不变。
  - 预期：周六自然运行应为 `succeeded`，满足 14.4 对该任务的要求；看板该行将显示"入库 12-12…，数据期 2026-09-30"。以周六真实运行记录为准再勾。

## 遗留任务拆出（2026-12-07）

用户决定把 3.1、6.1、10.2、16.3 拆出，原样不再在本 change 内完成，新建 change `ant-data-followups` 承接（其 tasks.md 1.1、1.2、2.1、3.1）。本 change 的 tasks.md 中这四项改为"已拆出"并写明去向。拆出范围与依据：

| 原任务 | 拆出原因 | 新位置 |
|---|---|---|
| 3.1 | 只做了离线部分；真实验收需要 ANT 首份 10-Q | followups 1.1 |
| 6.1 | ANT 首份 10-Q 前没有 XBRL；现阶段 RPO 走招股书抽取（第 7 组） | followups 1.2 |
| 10.2 | AA 页面无合规成本出口；规格已规定来源不提供时成本为空 | followups 2.1（仅记录结论） |
| 16.3 | 基线表逐项核对重要性低；解禁日 2026-12-15 已记录并可供 `ant-decision-integration` 使用 | followups 3.1 |

本 change 仍待办：14.4、14.5（ANT 部分）、16.2 等今晚定时运行核对；14.6 等 12-10 首个估算周。

## 14.4–14.6 周六首跑后的核对（2026-12-13，只读，0 次模型请求）

**14.4 例行运行（时间为台北）**

| 任务 | 最近窗口 | 结果 |
|---|---|---|
| company_financials_weekly.ANT | 12-12（首跑，15:28） | 成功，入库运行 `65383a5a…`：接受 64、隔离 0，与 12-08 副本库试跑一致 |
| company_financials_sec_daily.ANT | 12-07 至 12-12 | 每天无新数据（12-07 修复后重试通过） |
| consensus_daily.ANT | 12-07 至 12-12 | 每天成功 |
| chain_evidence_daily.ANT | 12-07 至 12-12 | 每天无新数据（`no_print_in_window`） |
| Epoch 指数、AA 指数、实验室模型卡、实验室收入 | 12-11 | 成功（收入部分行暂缓） |
| 前沿能力：新模型发现、基准分数、全量审计 | 12-11 | 成功，但 5 条 AA 路由 `parser_drift`（automationbench_aa、critpt、humanitys_last_exam、mmmu_pro、scicode） |
| GPU 租价 / OpenRouter 标价 / OpenRouter 排行 | 12-08 / 12-12 / 12-10 | 成功 |
| SEC 发现、SEC 索引 | 12-12、12-13 | 成功或无新数据 |
| SEC 正文 | 12-12 两班成功；12-13 早班失败 6 次 | `article_source_partial`，1 家公司缺覆盖，原因未查 |

12-11 的周任务因当天停机，于 12-12 中午补跑。每个任务都至少完成了一个完整周期；ANT 财报相关任务自 12-07 修复后没有失败。
`company_financials_weekly.ANT` 为"成功"而不是"无新数据"：DefeatBeta 已有招股书财务数据，不是 10-Q。

**14.5 看板对账（12-13 14:53）**：ANT 的 SEC 财务"未登记"、周度财务"入库 12-12 15:28，数据期 2026-09-30"、一致预期"入库 12-12 15:11"，
灯色均为正常；三个前沿能力任务为黄灯并列出 5 条失败路由。所列各行与上表运行记录一致。

**14.6 读取跟随上游（估算花费份额，按截至时间回放）**

| 截至（UTC） | 最新估算周 | 最新用量周 | 说明 |
|---|---|---|---|
| 12-04 12:00 | 无 | 11-23 | |
| 12-05 23:30 | 无 | 11-23 | 当天标价采集 4 次 `unreachable`，没有出现新期间 |
| 12-10 09:00 | 无 | 11-23 | 排行采集前 |
| 12-10 10:00 | 11-30 | 11-30 | 排行采集（09:26）后前移；Anthropic 估算花费份额 51.3% |

12-05 缺价一天，在 `max_snapshot_gap_days: 2` 以内，按规则用 12-04 的价格。

**核对中发现的下游缺陷（不属本 change）**：`agents/thesis/inputs.py` 读花费份额时取字段 `share`，产品输出的字段是
`estimated_spend_share`，所以 12-12 的论点监测仍写"估算花费份额还没有完整周"。现在只有 1 周，按规则本来也用 token 份额，判定不受影响；
不修的话，满 8 周后也不会切换到花费份额。
