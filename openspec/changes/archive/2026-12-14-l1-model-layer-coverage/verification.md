# Verification

## 1. 指数纳入事件

- 1.1、1.2（2026-12-07，工作树 `feat/l1-model-layer`）：`tests/test_calendar_index_inclusion.py` 11 项通过；
  相邻测试（日历存储 / 产品 / 刷新 / 无财季标签、主理人上下文、风控日报）65 项通过。
  - 登记命令：`ats events register-index --entity ANT --index NDX --announced 2026-12-03 --rebalance 2026-12-18 --effective 2026-12-21 --source-url <Nasdaq 公告> --actor <登记人> --reason <理由>`；撤回用 `ats events withdraw --event-id index_inclusion:ANT:NDX`。
  - 主理人与风控都不经已声明的数据入口读日历：沿用基本面例行任务直接读日历数据产品的先例；`risk/assess.py`、`risk/checks.py` 不读日历（有测试守住）。
- 1.3：待用户批准写生产日历。

## 2. 风险项种子与命中键校验

- 2.1（2026-12-07）：`tests/test_risk_register_seed.py` 6 项与重大事件评审相关测试共 25 项通过。种子文字草稿见 `config/pead/ANT.yaml`，待 2.2 确认。
- 2.4 历史回放（2026-12-07，生产 `var/ats.sqlite` 只读；2026-11-24 至 12-03 共 67 份重大事件评审，均有当时的风险项清单）：
  - 按"命中项必须是清单键或以'清单外'开头"判定：67 份中 59 份不合规；命中项 459 个中 194 个不合规。
  - 不合规的 194 个命中项里：127 个是该标的的财报打分维度键（如 `gross_margin`、`china_mix`）；40 个是中文自由文本（如 `thesis: …`、`falsifier: …`）；27 个是其他英文键。
  - 38 份评审的不合规项**全部**是打分维度键。现行 skill 明确允许命中"论点行"，所以这些不是模型出错，而是规格与现行口径不一致。
  - 待用户决定（2.5）：① 直接拒绝还是先告警；② 打分维度键是否算合法命中项（建议算，否则 59/67 会被拒）。

## 3. 按比例归层与 L1 上限

- 3.1（2026-12-07）：`tests/test_risk_layer_split.py` 7 项通过；风控 / 订单审查 / 风控日报 / 行业配置相关 92 项通过。
  - 一只标的在风控日报里仍是一行（真实敞口表不重复计），行内标注各层比例；层权重、层破限、订单的层增量边界按比例计算。
  - 层键写错或比例不为 1 时，风控规则加载失败（不会静默把那部分敞口漏出层上限）。
- 3.2 拆层前后层暴露对比（2026-12-07 用户确认同意）：

  基于生产最近一份风控评估 2026-12-03T13:00 UTC（净值 210,225）的持仓，只改归层与 L1 上限重算；配置结论沿用当时的。
  
  | 层 | 拆层前权重 | 拆层后权重 | 配置结论 | 拆层前有效上限 | 拆层后有效上限 | 拆层前 | 拆层后 |
  |---|---|---|---|---|---|---|---|
  | L1_app | 5.46% | 10.70% | 无（静态） | 10.0% | 15.0% | 正常 | 正常 |
  | L2_cloud | 17.48% | 8.74% | 超配 | 25.0% | 25.0% | 正常 | 正常 |
  | L4_interconnect | 3.54% | 3.54% | 超配 | 15.0% | 15.0% | 正常 | 正常 |
  | L5_chip_design | 22.47% | 25.97% | 超配 | 20.0% | 20.0% | **破限** | **破限** |
  | L6_memory | 22.52% | 22.52% | 超配 | 20.0% | 20.0% | **破限** | **破限** |
  | L7_foundry_pkg | 15.74% | 15.74% | 标配 | 12.0% | 12.0% | **破限** | **破限** |
  
  GOOG 净敞口 17.48%（当时归层 L2_cloud）；ANT 净敞口 5.46%（当时归层 未分层）

  - 影响：`risk.yaml` 的层上限段与 `ai_hardware.yaml` 都变了，层评审 8 层与行业配置的谱系随之变化。合并进主工作树后，下一次主理人运行会要求先重跑层评审与行业配置（`tests/test_risk_lineage_tiering.py` 已按此改写）。
- 3.3：L5 名单加 GOOG（注明只有 TPU 部分属于本层），配置加载通过。
- 定向测试中另有 17 个失败（`test_phase_f_research_gate` 14、`test_config_lineage_content_hash` 1、`test_layer_risk_and_events` 1、`test_workflow_planning` 1），在基线 d2b56ac 的干净工作树上同样失败，非本 change 引入。

## 12-07 晚间：定稿、生产写入与第一段合并

- 2.2：用户 12-07 确认六项种子（1a、1b、2a、2b、3、4）文字定稿，以 `config/pead/ANT.yaml` 为准。
- 1.3：12-07 21:00（北京时间）经用户批准，用 `ats events register-index` 写入生产日历 `var/data.sqlite`：
  事件 `index_inclusion:ANT:NDX`，宣布 2026-12-03 / 调仓 2026-12-18 / 生效 2026-12-21，
  来源 https://www.nasdaq.com/articles/anthropic-set-join-nasdaq-100-heres-what-it-means-stock ；写入前备份于
  `var/backups/l1-merge-20261207/data.sqlite.before-register`。从生产库渲染主理人"日历事件（只显示）"块已含该事件。
  已核对：12-07 21:28 主理人周期 chief-20261207-132845 的上下文含"日历事件（只显示）"块（166 字，dispatcher.err.log 21:29:55）。
- 2.3：经用户批准在生产初始化 ANT 风险项清单，1 次请求（fundamental_risk_register，deepseek-v4.1-flash，
  1693/844 token，$0.00053）。清单 `seeded=true`，含 1a–4 六项；判读：2a 未触及，其余 5 项未知（材料不含相关披露）。
- 2.6：第一段（至 097fcfc）以合并提交 9db7eb7 进入主工作树 `feat/provenance-observability`。
  合并前在临时工作树模拟"第一段 + 主目录他人未提交改动"，15 个定向测试文件 170 项通过，唯一失败
  `test_workflow_planning::test_ai_hardware_decision_plan_fans_out_and_pins_exact_dependency_instances` 为既有失败。
  他人未提交改动经 `--autostash` 原样保留，另备份于 `var/backups/l1-merge-20261207/`。合并后重启调度进程加载新代码。
- 第三段（347293b，拆层与 L1 15%）未合并：合并会改变层评审与行业配置的谱系，需先报告重跑请求数。
- 2.5（12-07 21:15）：用户决定登记键、预期维度键、`thesis:` / `falsifier:` 行三类都算有效命中（另加 `清单外：…`），
  不合规直接拒收。实现于 feat/l1-hit-check（56c0a07），合并提交 bd599a0 进主工作树并重启调度。
  - 拒收为普通 ValueError，调度不重试，不会多发请求；错误信息列出不合规项、可用键与维度。
  - 生产库只读副本重放 67 份历史评审：按新规则 9 份会被拒收（20/459 项；NVDA 2、ASML 2、TSLA 2、GOOG 1、AVGO 1、COHR 1），
    不合规项主要是 `expectation: …` 写法与无前缀的中文句子；评审 skill 已写明四种合法写法。
  - 定向测试：工作树 17 项、主工作树（含他人未提交改动）28 项通过。

## 12-08：第三段合并与重跑

- 3.1–3.3：用户 12-08 要求合并；合并提交 f8386a7 进主工作树 `feat/provenance-observability`，合并前 `config/risk.yaml`、
  `config/sectors/ai_hardware.yaml` 备份于 `var/backups/l1-merge3-20261208/`。定向测试 34 项通过；
  `test_config_lineage_content_hash[sectors/ai_hardware.yaml]` 1 项失败，合并前 HEAD 上同样失败（既有）。合并后重启调度。
- 合并改变层评审与行业配置的配置版本，经用户同意立即重跑
  `ats workflow run --task sector-review --scope-kind sector --scope-id ai_hardware`（run-6106254e42e7…，09:51–10:05 北京时间）：
  - 8 个层评审 + 行业复核全部 succeeded、attempts 1；9 份投影均记录新配置版本（risk.yaml `df45f485…`、ai_hardware.yaml `25a3f763…`）。
  - 模型请求 35 次、约 $0.037：证据裁决 18（成本未计）、层分析 8、结构分析 8、层轮动 1。比事先报的约 27 次多 8 次，多在证据裁决
    （12-07 那次为 9 次）。
  - 行业配置的名称里 GOOG 出现在 L1_app、L2_cloud、L5_chip_design 三层；ANT 仍无名称权重（无财务截面，属第二段待办）。
  - 重启后调度未补跑主理人，未多发请求；今晚 21:00 主理人以新投影为准，待核对。

## 12-08：第 4 组（名称权重）

- 4.1：用户 12-08 确认 D5 默认值——名称判断取层分析师对个股的判断；预算份额系数 增持 1.0、持有 0.6、减持 0.3；
  同层合计超预算时，量化与非量化权重一起按比例缩到预算内。
- 实施中发现 D5 的一个前提不成立：调度路径下行业复核从 `layer_analysis` 投影重建层结论，而投影不带层分析师的
  `name_calls`，所以层分析师对个股的判断从未到达行业配置（生产最新行业复核 8 层的 name_calls 全为 0）。
  已修：层投影新增可选 `name_calls`（空时不写入，旧投影哈希不变），行业复核据此重建。**新判断要等下一次层评审
  （12-12 周六例行或手动重跑）才会出现。**
- 4.2 / 4.3：`allocation_extras` 按 D5 给没有截面的成员"非量化"权重，两者都没有的以"无判断"出现（权重空、层缺口写明）；
  多层成员每层附归层比例，另给 `position_caps`（各层名称权重 ÷ 比例取最小）。主理人摘要行显示非量化名称、
  合并一行列出"无名称权重"成员、多层成员持仓上限。测试 `tests/test_sector_name_weights.py` 6 项。
- 生产库只读副本重放（最新行业复核 12-08 02:05 UTC 的真实截面与预算）：
  - 现在：L1 GOOG 15%（quant），ANT"无判断"。
  - 假设层分析师给 ANT"持有"：L1 GOOG 9.38%、ANT 5.62%（非量化），合计 15%。
  - GOOG 持仓上限 11.2%，由 L2_cloud 决定（L2 名称权重 5.6% ÷ 0.5）；L1 50%（ANT 持有时 31.3%）、L5 15.1%。
    GOOG 现持约 18.5%，主理人将看到它高于上限。上限只显示，不进风控规则。
  - 真实截面中另有 15 个成员 `data_ok=False` 且无判断，会以"无名称权重"出现：L2 META/CRWV/SPCX、L3 全部 4 个
    （VRT/ETN/GEV/BE）、L4 AAOI/CRDO、L5 NVDA、L6 005930.KS/STX/WDC、L8 AMAT。这是截面数据缺口，此前被静默丢弃。
- 定向测试：名称权重、投影、层映射、主理人相关 64 项中 63 通过；`test_chief::test_run_chief_cli_executes_when_decisions`
  在 HEAD 上同样失败（测试夹具的 risk.yaml 层名不含 L2/L5，第三段遗留）。顺带修正 `test_layer_mapping_and_budget`
  中第三段遗留的 GOOG 归层断言。
- 12-08 用户要求立即重跑。普通重跑全部复用上午投影（0 次请求），于是新增 `ats workflow run --no-reuse --reason`
  （55e5bf5），强制重跑 run-cb53532e0320…（14:54–15:04 北京时间）：9 个任务全部 succeeded，17 次请求、约 $0.041
  （层分析 8、结构分析 8、层轮动 1；证据裁决全部命中缓存）。
  - 层分析师给出 26 条个股判断，但 L1 只判断了 GOOG（持有），**没有判断 ANT**，ANT 仍为"无判断"。
  - 发现 D5 的缺陷：非量化份额按"系数 × 整层预算"计，一层有多个无截面成员时会把量化权重成倍挤压。L2 预算 25%：
    META 减持 3.4%、CRWV 减持 3.4%、SPCX 持有 6.8%，MSFT 从 15.7% 被压到 7.2%，GOOG 从 5.6% 压到 2.5%；
    GOOG 持仓上限因此从 11.2% 降到 5.0%（L2 决定）。待用户决定修法。
- 12-08 用户评审：截面的意义是排序相对强弱，不是每个标的都要配置；层分析应给出动态的仓位上限与调仓建议。
  用户决定先撤掉非量化权重：无截面成员只显示层分析师判断、不给权重；由名称权重推出的多层成员持仓上限一并撤掉
  （多层成员仍附归层比例）。D4/D5 与规格待按"上限 + 调仓建议"重新设计，4.2/4.3 的勾选以此为准。
- 同日排查 ANT 进不了 L1 证据链：①截面按证券代码 `ANT` 找证据，证据账本记 `ANTHROPIC`，`projection_extras` 未经
  `ledger_entity` 换名（未登记在任何任务里，第 9.3 验收会因此失败）；②`company_disclosure_metrics` 未接进商业化观察器
  （第 5 组）；③ANTHROPIC 约 140 条有效观测中 99 条无 concept（股价句属第 8 组、评测得分属第 6 组）。另 GOOG 不是 L1 任何命题的证人。
- 撤回后强制重跑 run（15:28–15:41 北京时间）：9 个任务 succeeded，17 次请求、约 $0.037。新行业配置（07:41 UTC）
  不含 position_caps；L2 量化权重恢复为 MSFT 15.9%、GOOG 5.5%、AMZN 3.6%；无截面成员只带判断、权重空。
  今晚 21:00 主理人读取此版本。重设计计划（上限 + 层内强弱 + 调仓提示，另补 5.0 ANT 实体映射）待用户 review。

## 12-08 晚：重设计（D4/D5 修订、D7 调仓提示、5.0）

- 用户 12-08 批准修改计划：层级输出改为"层上限与占用 + 层内相对强弱 + 调仓提示"，按推荐的五个决策点执行
  （提示在主理人组装时用实时持仓算；进入带前 ⌈n/3⌉、退出带后 ⌊n/3⌋；量化与判断冲突时并列、"减持"即可列换出；
  GOOG 暂不加为 L1 证人；不恢复多层持仓上限）。
- 4.2/4.3：名称条目只给层内排名、量化排名、层分析师判断、来源标注，权重一律为空；多层成员附比例。
- 4.4：`agents/chief/rebalance.py` + 主理人上下文块"层级调仓提示（只提示）"。期权行按 delta 并入标的净额。
- 5.0：层评审截面按 `ledger_entity` 换名。同时发现 L1 现有三条都是共同命题，不产出个股读数，5.0 要等 6.1 起草
  以公司为实体的截面命题后才见效（已写入 6.1）。
- 生产只读副本重放（行业复核 12-08 07:41 UTC + 库内最新风控审查 12-07 13:29 UTC，早于拆层，GOOG 仍只在 L2、
  L1 上限仍为 10%）：L2、L5、L6、L7 显示超限并列出先减顺序；L4 可加优先 LITE、COHR；L6 换出候选 SNDK；
  ANT、NVDA 层内无排名、不列为可加。今晚周期的 record_posture 会写入当晚账本的新审查。
- 定向测试：名称、投影、调仓提示、层映射、主理人与层评审相关，失败 4 项均为既有（test_chief 1、test_layer_review 3），
  test_sector_allocation input_refs 1 项亦为既有。

## 12-08 夜：L1 命题 ②④⑤ 与证据读数排名（D11）

- 用户 12-08"按草案确认"（`l1-claims-draft.md`）。写入 `ai_hardware.yaml`：② 加"可持续"、公司披露成独立序列、合同积压注释留着；
  ④ `ai_frontier_lab_relative_strength`（relative，ANTHROPIC / OPENAI / GOOG，四维 direct）；⑤ `ai_model_unit_economics`
  （GPU 租价、毛利代理；售价、单位能力成本、承诺覆盖注释留着）；L1 `name_ranking: evidence_readings`；删除"有意不声明"注释。
- 生产只读副本（12-08 17:35）试采：商业化 +1（Anthropic 2026Q3 季度收入 169.6 亿美元，环比 +47%，7 个季度 expanding）、
  竞争力 +13、单位经济 +5；第二次采集不再写入。不调模型重放 L1 命题聚合：② 只剩 OPENAI 沉默（只有第三方口径），
  ④ ANTHROPIC 5 簇、OPENAI 5 簇、GOOG 3 簇，⑤ 3 簇。
- 读数要点：Ramp token 花费份额三家 4 周持平（Anthropic 55.5%、OpenAI 40.2%、Google 1.5%）；Ramp 采用率 Anthropic、OpenAI
  3 个月各 +1.7pp、+1.1pp，Google 无该行；OpenRouter 份额三家均下降（DeepSeek 占 45.8%）；第三方评测领先 Anthropic 6/9、
  OpenAI 1、Google 1，同口径 3 项上 28 天无变化；GPU 租价 H100/H200/B200 上行；Anthropic 算力费用率 58%（趋势 mixed，
  Q2 48% 后回升）、毛利代理 86%（expanding，缺 2026Q1/Q2 单季）。
- 定向测试：新增 `tests/test_l1_lab_readings.py` 8 项；名称、投影、调仓提示、观察器、来源、层映射共 82 项通过；
  层评审 3 项、行业配置 input_refs 1 项、ai_hardware 配置血缘 1 项为既有失败。
- 生产重跑（12-08 18:01–18:14 北京时间，用户批准）：三源采集 +1/+13/+5；强制 sector-review 9 个任务成功，21 次请求
  （层分析师 8、结构 8、判读 4、轮动 1，已记录费用约 $0.037）。L1 expanding 0.60；④ resolved：ANTHROPIC strong
  （corroborated）、OPENAI neutral、GOOG weak（均 self_reported）；⑤ mixed（毛利代理支持、GPU 租价反驳）；
  行业配置 L1 超配 15%，名称 ANT 第 1/2、GOOG 第 2/2（basis 证据读数）。报告：Obsidian `L1层分析-基座模型-2026-12-08.md`。
- 发现：层分析师摘要误写"Anthropic 未上市、仅 GOOG 可交易"（截面块只给 ANTHROPIC 实体名）；名称理由截 200 字
  使 ANT 丢失对照段；覆盖率"3/2 members read"把非成员算入。待修。
- 已修（用户 12-08 决定只修不重跑，下次周度复核生效）：截面证据块把 ANTHROPIC 标为"即本层成员 ANT，已上市可交易"、
  OPENAI 标为"未上市，只作比较"；名称理由把对照放在前面；覆盖率只数成员。定向测试通过；
  test_layer_risk_and_events 1 项因 event-impact-routing 归档后缺 pending 文件失败，为既有问题。

## 8. 文章观测过滤（12-09）

- 8.1 规则 `price_move_only/v1`（`data/stores/unstructured/price_moves.py`）：句中有股价/市值变动（股票词＋涨跌动词、
  市值、历史高低、盘前盘后、收盘价；"某某涨 N%"这种无主语写法只对 market/media 类型且未归维度的行生效），且去掉
  "股价/目标价/国债收益率"等短语后不含经营事实词（收入、订单、客户、发布、合同、监管、产能、指引、利润、费用、
  环比同比、产品价格、晶圆/DRAM/GPU、回购、并购报价、公告等）时排除。写入时不入库、记入新表
  `data_evidence_exclusions`；读取时 `observations` / `unmapped_observations` 过滤存量（`include_excluded=True`
  可看全部），`observations_by_id` 按引用原样返回。未改抽取 skill。测试 `tests/test_price_move_exclusion.py`
  20 项（排除 6 例、保留 8 例、写入与读取各 1）；证据库、归纳、来源、投影相关 60 项通过；层评审 3 项为既有失败。
- 8.2 生产库只读统计（12-09，`var/data.sqlite`，未作废观测 12,896 条）：会排除 1,336 条（10.4%）；类型 market 1,314、
  media 14、reported_actual 6、research 2；说话人 DOWJONES 1,332；涉及 212 个实体，前列 DOWJONES 192、NVDA 116、
  SPCX 38、MU 35、TSLA 31、SNDK 31、S&P 500 31；L1 相关 ANTHROPIC 19/141、GOOG 5/365、OPENAI 0/95。
  **被排除行中已归入命题维度（concept 非空）的为 0**，所以现有命题结论不变；变化在按实体的观测计数与归纳池。
- 调规则时剔除的误判（保留）：DRAM/NAND 现货价涨跌、GPU 租价、"opex 环比 +9%"、"pipeline +60%"、"BOM 中内存占比升到 34%"、
  18A 良率、市场份额下降、并购溢价、因公告而涨跌的股价句。仍会排除的边界：静态市值描述（"市值约 1.8 万亿美元"）、
  基金持股市值、分析师目标价较现价的涨幅——均无经营事实，按规则排除。
- 随机抽样 20 条（种子 20261209），待用户抽查：

| # | 实体 | 类型 | 证据原文 |
|---|---|---|---|
| 1 | ASML | market | ASML stock fell 4.7% to 1,780.34 last week. |
| 2 | CRWV | market | CoreWeave shares dropped 5.1% on Monday. |
| 3 | TSM | market | Nvidia partners TSMC and Foxconn rose nearly 10% each. |
| 4 | AMZN | market | Amazon.com Inc.'s shares are up $9.24 (3.8%) |
| 5 | MU | market | Micron stock has lost more than 30% since its red-hot run to a record high of $1,255 in June |
| 6 | ASE TECHNOLOGY | market | ASE Technology sliding 5.2% |
| 7 | PALO ALTO NETWORKS | market | Palo Alto Networks gained 3% |
| 8 | COHR | market | Astera Labs was dropping 10%, Coherent fell 4.4% and Applied Optoelectronics was down 5.1%. |
| 9 | NVDA | market | Nvidia shares were up 0.2% at $224.94 in early trading Friday. |
| 10 | MICROSOFT | market | Palantir slid 1.3% and Microsoft dipped 0.7% in the premarket. |
| 11 | CRWV | market | CoreWeave stock fell more than 6% to 50.33. |
| 12 | NIKKEI STOCK AVERAGE | market | Japan's Nikkei Stock Average also dropped 6% and is now officially in a bear market |
| 13 | ORCL | market | CoreWeave and Oracle gained 10% and 3.7%, respectively |
| 14 | DOWJONES | market | S&P 500 futures declined 0.3%. |
| 15 | ENERGY SELECT SPDR ETF | market | The Energy Select SPDR ETF declined 2.05% and the Health Care Select Sector SPDR Fund edged lower. |
| 16 | S&P 500 | market | The S&P 500 index shed 2.7%. |
| 17 | ARK GENOMICS ETF | market | ARK Genomics ETF popped 3.1%. |
| 18 | ARK INNOVATION | market | ARK Innovation lost 9% and ARK Genomics crashed 10.2%. |
| 19 | GERMAN BUND | market | The 10-year Treasury yield is up 0.6 basis points at 4.925%, while the 10-year Bund yield closed at 3.283%, according to Tradeweb. |
| 20 | AMZN | market | Amazon stock advanced 0.6% |

## 6.3 读数台账（12-09）

- `l1_lab_readings.reading_ledger` 逐项列出 ②④⑤ 声明的 25 项读数：来源与口径各占一行、不跨来源合成；代理标"代理"；
  未出观测的写原因（历史不足 / 未覆盖 / 缺输入），并声明这些不是持平。层配置 `reading_ledger: l1_lab_readings`
  声明范围；块进 L1 层分析师上下文（截面命题之后）与层报告"三、截面明细"之后。5.1 的"点数不足时在报告中写明"由此实现。
- 顺带修正：算力费用率的证据行原写"是代理，不是公司披露的毛利"，改为"由公司披露的算力费用与收入计算，不是毛利"
  （下次周度复核时该行判读缓存会失效一次）。
- 样例（生产库只读）：`l1-reading-ledger-sample.md`，25 项中 19 项出观测，待用户确认格式。
- 发现与规格不一致、待用户决定：规格场景"毛利代理 2025Q3、2025Q4、2026Q3 三个单季，中间缺两季 → 连续期数不足，
  不出方向观测"，而 12-08 上线的读数器沿用收入趋势规则（≥3 点、≥60 天，不要求连续），现在对毛利代理出了 expanding 观测，
  ⑤ 的"支持"来自它。
- 测试：`tests/test_l1_lab_readings.py` 新增 3 项（缺读原因、来源分开与代理标注、上下文含台账），共 13 项通过；
  层评审、行业报告、配置相关 127 项通过，5 项为既有失败（层评审 3、行业配置 input_refs 1、层风险开关 1）。

## 7. L1 命题演进（12-09）

### 7.1 未归属观测池

- 核对结论：没有按证人表丢弃的路径。文章抽取时说话人不是任何命题的证人，`concept_menu` 只是不给它维度菜单，
  观测以 concept 为空入库（`agents/evidence/observer.py`）；`unmapped_observations` 不按实体或层过滤；
  提议者把全部层的已声明命题（含 L1）作为"已有命题"给模型。受治理读数器产出的 L1 观测都带维度，按设计不进池。
- 生产只读（12-09，8.1 过滤后）：未归属且未冻结的观测 8,909 条；池取最新 500 条，覆盖 11-30 至 12-08，
  其中 ANTHROPIC 13、OPENAI 9、GOOG 8。池按时间截断，约一周的窗口；这是现有设计，不在本项改动。
- 测试：`tests/test_chain_induction.py::test_l1_lab_facts_outside_every_witness_table_still_reach_the_gate`
  ——4 条合成的 L1 未归属观测（3 家说话人）全部入池并触发闸门；同批一条纯股价句被排除、不入池。

### 7.2 新领域评测可得性（只检索公开页面摘要，未下载数据；待用户决定接入哪些）

| 领域 | 评测 | 公开出口 | 历史与覆盖 | 版本与可比性 | 条款 | 建议 |
|---|---|---|---|---|---|---|
| 数学 | Epoch FrontierMath（Tiers 1–3、Tier 4） | Epoch 基准数据包 `epoch.ai/data/benchmark_data.zip`（元数据标 CC BY 4.0，未下载核对） | 2024 年起；三家都有成绩（二手来源称最好约 95%，未核实） | v1 与 v2 不可比；Tier 4 曾修正两题；OpenAI 可接触部分题目 | CC BY 4.0（同已接入的 Epoch 能力指数） | **候选，优先**：与现有 Epoch 采集同源同条款，按 v2 单独成比较组 |
| 数学 | MathArena（AIME/HMMT/USAMO 2026、ArXivMath 月度） | GitHub `eth-sri/matharena` 与 HuggingFace 原始答案 | 按赛事，每场一次快照；ArXivMath 月度有更新，部分早期轮次已弃用 | 每场题目不同，只能同场比较，不能拼时间序列 | USAMO 2026 数据集为 CC BY-NC-SA 4.0（非商业） | 候选，待查条款：非商业许可可能不适用于投资用途 |
| 密码学 | CryptanalysisBench（Carlini、Tramèr 等，NeurIPS 2026） | 论文与任务集；未见在线榜单 | 191 个任务、六类原语；只有论文时点成绩 | 一次性论文结果 | 未查 | **记为候选**：没有可追踪的读数 |
| 密码学 | AICrypto | 论文（arXiv 2507.09580，多版） | 选择题、CTF、证明题；各版本题量不同 | 版本间不可比 | 未查 | 记为候选：无榜单 |
| 生物制药 | LABBench2（FutureHouse） | 数据集与评测框架公开 | 只见聚合站单模型自报分数，无第三方多模型榜单 | 新版本，与 LAB-Bench 不可比 | 论文 CC BY-SA 4.0；数据集条款未查 | 记为候选：没有第三方多家成绩 |

- 结论：只有 FrontierMath 现在具备"免费公开出口 + 第三方成绩 + 三家可比"；其余或只有论文时点结果，或许可不清。
  接入 FrontierMath 需要：下载数据包核对字段与历史（下载前另报文件名与大小）、给 `frontier_ai_capability` 加评测、
  放开非百分比单位约束（如需要）。不调模型。
- 来源：epoch.ai/benchmarks/frontiermath、ourworldindata.org/grapher/ai-frontiermath-over-time、matharena.ai/competitions、
  github.com/eth-sri/matharena、arxiv.org/abs/2607.18538、arxiv.org/abs/2507.09580、arxiv.org/html/2604.09554v2。

## 9.1、9.2（12-09）

- 9.1 文档：`docs/ARCHITECTURE.md` 10.2 补按比例归层与 L1 15% 上限、13.1 补指数纳入事件；
  `docs/agents/SECTOR_ANALYST.md` 重写"L1 的读法"（三问、公司披露第一方序列、证据读数排名、读数台账、按比例归层、股价句排除）
  并更新上限表 L1 行；`docs/OPERATIONS.md` 第 6 节补 `ats events register-index` 用法。命令参数与 `ats events --help`
  一致，ANT 纳入 NDX 事件已在日历中（`ats events upcoming` 显示 12-18 `index_inclusion`），未重复登记。
- 9.2 阶段回归：`./scripts/run_tests.sh -p no:randomly` 跑层、行业、风控、证据、观察器、链路相关 51 个文件，
  **8 failed / 666 passed**。8 项在今天改动之前的 64c0833 干净工作树上同样失败，**新增失败 0**：
  层评审 3、行业配置 input_refs 1、层风险开关 1（均已登记）；另 3 项既有失败首次在此登记——
  `test_chain_regional_consumer`（需要托管队列租约）、`test_evidence_ai_production_workflow`
  （断言生产化命题不在 chain claims，L1 已有该命题）、`test_evidence_work_adoption`（snapshot_consumer 断言为旧值）。

## 用户决定（12-09）

- 毛利代理口径：**保留现状**（不连续单季按 `frontier_labs_revenue_trend/v1` 判方向，证据行列出缺失单季并标代理）；
  规格 `evidence/ai-model-economics-observer` 的场景已相应改写。
- 8.2：用户抽查 20 条，确认均为行情数据，可以排除。勾选 8.2。
- 6.3：台账格式确认。勾选 6.3；5.1 的"点数不足在报告中写明"由台账实现，一并勾选。
- 7.2：若是有效补充，接入 Epoch FrontierMath（先核对数据包，下载前报文件名与大小）。
- 9.3：同意提交补跑申请（先报请求数）。
- 6.2 余项：在 `ai_hardware.yaml` 与 `l1_lab_readings.py` 写 TODO 注释（估算花费份额、旗舰标价约 2027-01-26；
  单位能力成本待合规来源；承诺覆盖满 3 期；RPO 积压与 Google 分部另立采集）。

## 9.3 生产补跑 sector-review（12-09 09:11–09:29 北京时间，用户批准）

- 命令 `ats workflow run --task sector-review --scope-kind sector --scope-id ai_hardware`，退出码 0；报告：Obsidian
  `产业链证据-AI硬件-2026-12-09.md`、`事件评级校准-2026-12-09.md`。
- 请求 40 次：层分析师 8（$0.0306）、结构 8（$0.0035）、轮动 1（$0.0014）、判读 23（DeepSeek flash，输入约 15.0 万、
  输出约 3.0 万 token，费用未记录）。**判读比预估（1–4）多 19 次**，原因：8.1 读取过滤后，每个实体"最近 200 条观测"的
  窗口向前补进更早的行（MSFT 23、NVDA 33、CRWV 19、AMZN 6、GOOG 5 条），这些实体所在命题的证据簇变化、缓存未命中，
  重判 17 条命题与 6 个截面。属一次性迁移；也与已登记的"每实体只读最近 200 条"问题同源。
- L1 结果：状态 expanding、信心 0.55；④ ANTHROPIC strong（corroborated）、OPENAI neutral、GOOG weak（均 self_reported）；
  ② supportive、③ unknown、⑤ mixed。层分析师摘要不再误写 ANT 未上市。
- 行业配置：L1 由超配降为**标配**（预算 9%），唯一依据是事件侧新增的论点外冲击（两家前沿实验室披露加密弱点并限制最强模型访问）；
  名称 ANT 第 1、GOOG 第 2（证据读数），GOOG 另在 L2（第 2）、L5（第 4）各列一条。
- 风控：12-09 风控日报 L1 暴露 11.2%（GOOG 30% 拆分 + ANT），按 12-09 前的"超配"上限 15% 为正常；
  **L1 改为标配后有效上限 15% × 0.6 = 9%，下次风控日报会判 L1 破限**，入该层的新买单被拦，主理人可能提减仓。

### 7.2 续：Epoch 数据包核对（12-09，用户同意下载）

- `epoch.ai/data/benchmark_data.zip` 2.36 MB，92 个文件，README 写明 CC BY 4.0（署名即可）。文件只在会话临时目录解压、只读。
- FrontierMath 分为 5 个文件。成绩全部由 Epoch 自己运行（第三方），带标准误和运行时间：

| 文件 | 行数 | 时间 | Anthropic 最佳 | OpenAI 最佳 | Google 最佳 | 判断 |
|---|---|---|---|---|---|---|
| frontiermath.csv（v1） | 100 | 2025-03 至 2026-06-08 | 47.2% | 52.4% | 39.0% | 已停更，被 v2 取代 |
| tiers_1_3_v2 | 133 | 2026-06-09 至 12-03 | 95.1%（Fable 5.2） | 93.7% | 91.2% | **接近饱和**，三家差距在 4 个百分点内 |
| tier_4_v2 | 89 | 2026-06-09 至 12-03 | 100% | 100% | 97.6% | **已饱和**，没有区分度 |
| tier_4（v1） | 104 | — | — | — | — | 已被 v2 取代 |
| erdos（开放研究问题） | 20 | 2026-08-28 至 11-27 | 2.9%（2/68） | 10.3%（7/68） | 7.4% | 未饱和，但样本小：标准误 2–4 个百分点，三家差距约 1–2 个标准误 |

- 同一数据包里的 exploitbench（网络攻防）只有 20 行，止于 2026-04，没有日期列，不可用；没有密码学或生物制药的评测文件。
- 结论：Tiers 1–3 v2 与 Tier 4 v2 已饱和，接入只会增加平局，**不是有效补充**。Erdős 是唯一能区分三家的研究级数学读数，
  但样本小，而现有"领先"规则取最高分、不看标准误，按它会把这一项判给 OpenAI，可能是噪声。待用户决定。
- 用户决定（12-09）：**暂不接入** FrontierMath（含 Erdős）。数学、密码学、生物制药三个领域都记为候选；
  等 Epoch 出未饱和的新版本、Erdős 样本变大，或领先规则改为考虑标准误时再评估。勾选 7.2。

## 6.2 收口与读数比对（2026-12-14）

- 比对方法：对生产库只读运行 `scripts/ant_indicator_check.py` 与 `reading_ledger`，逐项比对两边都有的读数。用的是 2026-12-14 的当前数据，
  **不是任务里写的 2026-12-07**；没有另做 12-07 时点回放。

| 读数 | 核对脚本 | 台账 | 结论 |
|---|---|---|---|
| OpenRouter token 份额（Anthropic，4 周均值） | 6.92 → 5.75 | 6.92 → 5.75 | 一致 |
| Ramp 花费份额（Anthropic，4 周均值） | 55.57 → 59.79 | 修复前 55.0 → 59.5；修复后 55.6 → 59.8 | 修复后一致 |
| 算力费用率 2026Q3 | 58.2% | 58.2% | 一致 |
| 毛利代理 2026Q3 | 营业成本 ÷ 收入 14.3%，判历史不足 | 85.7%，出观测 | 数值一致；判定不同是用户 12-09 决定保留的口径 |
| 承诺覆盖、旗舰标价 | 历史不足 | 历史不足 | 一致 |
| 估算花费份额 | 未覆盖（脚本读错字段 `share`，应为 `estimated_spend_share`） | 历史不足（1 个估算周，只展示） | 都不出方向；脚本在 `ant-data-followups` 4.1 一并改 |

- 份额的方向阈值两边不同：核对脚本看均值下降是否超过 1 个百分点，L1 读数器看相对变化是否达到 10%。本次未改。
- **发现并修复的缺陷**：Ramp 周序列里周日与周五两种标签并存（11-01、11-08、11-15 为周日，11-06、11-13、11-20、11-27、12-04 为周五），
  读数器取"最后 8 个点"，两个窗口含重叠的周、实际只跨约 5 周。12-04 那周 Google 被判为上升（1.39 → 1.71，+23%），按间隔 7 天取周是持平
  （1.66 → 1.71，+3%）；Anthropic、OpenAI 方向不变。修法：`weekly_run` 从最新一周起每次退 7 天，凑不齐连续 8 周就不出观测；
  OpenRouter 份额同样处理。新增 2 项测试，在旧代码上均失败。
- 波及：错误读数于 2026-12-13 写入证据库；最近一次 L1 层结论（12-10）用的是 11-15 那周，当时三家均为持平，未受影响。
- 余项（估算花费份额、旗舰标价、承诺覆盖与 RPO 积压、单位能力成本）转到 `ant-data-followups` 4.1–4.4，代码与配置里的 TODO 已改指向。
- 回归：直接相关的 70 个测试文件 6 failed / 1039 passed / 1 skipped。其中 5 项在改动前的 45d0657 干净工作树上以相同原因失败；第 6 项
  `test_phase_f_research_gate::test_actual_workflow_cli_real_health_gate_blocks_missing_products` 只在主目录失败（走本机代理联网被测试拦下），
  同一份改动应用到干净工作树后通过。**新增失败 0**。
