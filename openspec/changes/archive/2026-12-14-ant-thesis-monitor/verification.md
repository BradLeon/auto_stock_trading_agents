# Verification

## 1.1 配置 schema 与加载器（2026-12-09，e9b2104、b605579）

- `src/ats/schemas/thesis.py`、`src/ats/config.py::load_thesis_config`；测试 `tests/test_thesis_config.py` 17 项通过。
- 用户决定（2026-12-09）：
  - 恶化形状按 `ant-data-onboarding` 13.2–13.8 签字核对表实际用到的口径（14 种 + any_of/all_of），原设计只列 4 种。
  - 解禁日与窗口直接读 `config/risk.yaml` `event_windows.ANT.lockups`（前 3 天、后 2 天），监测配置不另存。
- 加载时拒绝：未知形状（含嵌套）、未知序列、形状上的多余参数、规则引用不存在的指标或减仓规则、减仓规则所属问题不存在、指标既非数值也非判读、规则编号与段落不符、在监测配置里写解禁日。

## 1.2 `config/thesis/ANT.yaml` 与文稿逐条对照（2026-12-09 用户确认）

用户对草稿的修改（2026-12-09）：
1. 指标与问题改用通俗中文名，文稿编号记为 `doc_ref`。
2. 客户选择 5 个序列减为 3 个：去掉 Ramp 周度 token 支出份额；OpenRouter 花费份额与 token 份额合并为"OpenRouter 份额"（花费优先，没有读数时用 token）。E1、E3、A4 的份额只看 Ramp 企业采用率与 OpenRouter 份额。
3. 没有被任何 E/R/A 规则引用的 7 个指标自动归为背景读数，只记录（综合评测排名、行业 token 价格、非编程产品披露、收入结构与行业案例、非编程评测、云渠道收入、生态嵌入）。

与文稿正文的差异及处理：

| 差异 | 处理 |
| --- | --- |
| E1、A4、R7 原依赖 4a | 13.7 签字放弃 4a；文稿中 12-03 留下的 7 张建议卡于 2026-12-09 经用户指示全部接受（文稿 rev 27 → 38），文稿与配置一致 |
| 1a.a、2b.b 用公司披露拆分 | 披露前用营业成本代理（签字 13.2、13.5），配置以 `fallback` 声明，披露后自动改用披露值 |
| 3a 命中叫法 | 只因新增年化收入下降命中时叫"增长放缓"，差距扩大仍叫"恶化"（签字 13.6），配置在该部分写 `hit_label` |
| 2a.d 列 Ramp token 支出份额 | 2026-12-09 用户精简时去掉；文稿观测日历与 2a.d 行仍列此序列，未改文稿 |

精简不改变 13.8 签字结果：被去掉的 Ramp 周度序列在 12-03 判正常，未决定任何规则；OpenRouter 花费份额尚无完整周，按 token 份额判定，与签字口径一致。

## 第 2 组：确定性引擎（2026-12-09）

- 代码：`src/ats/agents/thesis/shapes.py`（形状）、`engine.py`（指标、E/R/A、复核点、禁止窗口）、`inputs.py`（生产读数）。
  核对脚本 `scripts/ant_indicator_check.py` 保持独立，未被引擎引用，以便两边对照。
- 测试 `tests/test_thesis_engine.py` 66 项（合成数据）：
  - 2.1 每种形状命中与不命中各一例（25 例）；读数带期数与来源。
  - 2.2 未覆盖不当持平、来源未覆盖原因保留、GPU 未覆盖不使 R2 成立、加仓条件含未覆盖项判不满足、代理口径何时启用、"降价"前提未确认时命中记为历史不足。
  - 2.3 按性价比追平、缺成本时标注、无评测时未覆盖、未关闭窗口已不短于上一代为正常。
  - 2.4 任一份额下降、全部未下降、花费份额不足 8 周时按 token 份额、够 8 周后改用花费份额。
  - 2.5 E1–E3、R1–R7、A1–A5 命中与不命中；单一问题只记录、两个问题降档。
  - 2.6 首份季报前禁止、解禁窗口（前 3 后 2）边界、发布满 8 周为复核点、季报入库后首次运行为复核点、非复核点为观察中、窗口内升档不可执行。
- "降价后推理毛利连续两季下降"的"降价"（用户 2026-12-09 定，替代当日早先的"命中记为历史不足、待确认"）：
  配置 `after_flagship_price_cut: true`，由 OpenRouter 标价（标准挂牌，输入 0.99 + 输出 0.01 混合）与发布登记判断 Anthropic 通用旗舰降价——
  新一代发布标价低于上一代，或同一旗舰标价下调且到最新采集仍是低价（限时折扣不算）；取最近一次降价，以降价前最后一个季末为基期，
  之后连续两季下降才算；采集期内没有降价记正常（不适用），标价取不到记未覆盖。老型号用今天的标价，假设上市后未改价。
  生产数据：Fable 5.2（2026-11-09）混合标价 8.32，低于 Fable 5.1 的 10.4（−20%），基期 2026-09-30，最早约 2027-05 一季报后可判。

### 生产只读回放对照 13.8 签字（`--as-of 2026-12-03`，上次运行 11-28，0 次模型请求）

| 规则 | 签字 | 引擎 |
| --- | --- | --- |
| E1 / E2 / E3 | 不成立 / 不成立 / 无法判定 | 同 |
| R1、R2、R5、R7 | 无法判定 | 同 |
| R3、R4 | 不成立 | 同 |
| R6 | 成立 | 同（新增年化收入"增长放缓"） |
| A1 | 满足 | 同 |
| A2–A5 | 不满足 | 同 |
| 汇总 | 记录待复核（收入增长）、观察中、首份季报前不加仓 | 同 |

21 个指标的判定与 13.2–13.7 签字一致（OpenRouter 份额按 token 份额兜底为恶化，同 13.8 的 12-03 数据）。

按 12-09 数据回放：R5 由无法判定变为不成立（溢价已有两个月读数且未下降），非编程评测由恶化变为正常，其余同上；
复核点判为是（Gemini 4 Argon 10-13 发布满 8 周），与 13.8 预计的 12-12 周六复核点一致。

## 第 3 组：模型判读（2026-12-09）

- 3.1 `src/ats/skills/thesis-monitor/SKILL.md`；`config/settings.yaml` 新增 `thesis_narrator`（deepseek-v4.1-flash-1017，温度 0，
  function_calling，关闭推理，max_tokens 8192）。输入由 `narrator.build_context(result)` 组装，只接收引擎结果：
  指标读数与判定、规则结果、代码命中清单、定性指标（非编程产品披露、收入结构与行业案例、生态嵌入）的招股书片段；
  不含价格、持仓、盈亏或上次结论（测试按禁用词与函数签名检查）。按 12-09 生产数据组装的上下文约 8,800 字。
- 3.2 `narrator.narrate()`：缓存键 = 配置哈希 + 输入哈希 + 模型与提示版本，存 `llm_judgement_cache`（kind `thesis_narration`）；
  缺少定性判读的回答不入缓存。判读结果是独立对象 `Narration`，没有任何可改判定的字段；对非命中项的解释、对数值指标的
  "定性判读"一律丢弃并列出。
- 测试 `tests/test_thesis_narrator.py` 8 项：skill 加载与角色配置、输入边界、命中清单、相同输入第二次 0 请求、输入或配置
  变化重新请求、不完整回答不缓存、判读不改变代码结果。全部用替身模型，0 次真实请求；真实请求在 7.1 报数后再跑。

## 第 4 组：投影、报告、看板与推送（2026-12-09）

- 4.1 `ThesisMonitorPayload`（角色 `thesis_monitor`，`agent/task_projection.py`）：标的、运行日、配置哈希、结论、21 个指标
  （读数、判定、依据、代理 / 背景标记）、E/R/A 规则结果、信号优先级说明（引擎新增 `priority_note`）、复核点、加仓禁止窗口、
  模型判读（独立字段 `narration`）、上一期引用。继承 `_NonExecutableView`：`target_weight`、`qty`、`notional` 等字段在顶层
  被拒，规则与指标条目 `extra=forbid`，嵌套的数量字段同样被拒。发布与读取上一期在 `agents/thesis/monitor.py`；
  `architecture_guards` 登记它只读自己的投影。测试：含 `target_weight` / `qty` / `notional` 的草稿被拒、规则内含 `quantity`
  被拒、E1 成立只记为"成立 + 依据"。
- 4.2 `agents/thesis/report.py`：「持仓论点监测-<标的>-<日期>.md」，首段"数据覆盖"，依次为结论、规则、指标（代码算出），
  第四节模型解释（标明不改变判定），第五节说明与局限；同日重跑写 `-v2`，不覆盖。`report_publishers` 登记 `thesis-monitor`。
  样例（待用户确认格式）：`samples/持仓论点监测-ANT-合成样例.md`（替身读数 + 手写合成解释）、
  `samples/持仓论点监测-ANT-生产只读-2026-12-09.md`（12-09 生产只读读数，未请求模型）。
- 4.3 看板 `/dashboard/thesis`（及 `/dashboard/thesis/<标的>`）与流程运行页的 `thesis_monitor` 渲染；页面与报告由同一份
  `sections()` 生成。测试用测试库经路由取页，逐格核对与报告一致。生产库尚无监测投影，本地打开核对留到 7.1 首次真实运行后。
- 4.4 `monitor.notify_if_changed`：只比较指标状态、规则结果、复核点标记（模型解释的措辞变化不算）；首期推送"首期监测"；
  推送失败只记录不抛错。飞书消息用 info 类型。测试：无变化不推送；指标 / 规则 / 复核点任一变化推送一条；首期推送；推送失败不抛错。
- 测试 `tests/test_thesis_monitor.py` 19 项；连同 thesis 其余测试与运维看板测试共 131 项通过。
  `test_architecture_guards.py::test_the_guard_passes_on_the_current_tree…` 失败于 `agents/layer/layer_review.py` 引用
  `ats.data.sources.l1_lab_readings`，与本组无关，未改动。
- 4.2 用户 12-09 反馈：格式可以，但依据缺数字。已改：各形状的依据写出所用读数与变化量（例如 R6"新增年化收入环比下降：
  2026-06-30 273.0 亿 → 2026-09-30 216.0 亿，变化 −56.9 亿（−20.9%）"），历史不足时列出现有读数；规则依据带上所引指标的完整依据；
  金额按"亿"显示并在说明中注明单位为美元。两份样例已重新生成。

## 第 5 组：调度（2026-12-09）

- 5.1 任务 `thesis-monitor`（角色 `thesis_monitor`，无依赖，资源组 llm，超时 900 秒，同日 12 小时内复用）：
  `workflow/planning.py`（范围 = `config/thesis/` 下的标的；计划登记 `thesis/<SYM>.yaml` 与 `risk.yaml`）、
  `workflow/dispatcher.py`（`_thesis_monitor_adapter` → `agents/thesis/entry.run_monitor`）、消费者映射（`fundamental`）、
  `workflow_owners.yaml`、`research_schedules.yaml`（周六 11:00 台北，行业复核 09:30 之后）、`event_routes.yaml`
  （并入财报"已发布"路由；路由只取第一条匹配规则，所以不能另起一条；`routing.route_applies` 让没有监测配置的标的不排出该任务，
  日历派发、等待记录、版本对账、覆盖核验四处都用它过滤）。
  - 新任务在生产库没有负责人行：`schedule_runtime.current_owner` 对研究类工作流的缺行按 `legacy`（暂停）处理，
    首次经批准的 `ats dispatch resume` 才登记（与 fundamental-material 同一机制）。不这样做，常驻调度读到新时间表会因
    "owner missing" 报错。
  - 生产核对（只读）：`ats dispatch coverage-expected` 的 12-12 窗口列出 `thesis-monitor entity:ANT`；对日历里全部财报事件跑一遍
    `owner_mode`（324 次）不报错；文档里的手动命令能建出计划（实例 `thesis-monitor:entity:ANT`，配置 `risk.yaml`、`thesis/ANT.yaml`）。
  - 常驻调度在 21:21 重启以加载新代码（运行中的旧代码每轮会读改过的 `event_routes.yaml`，会因未知任务名拒绝整份路由）；
    重启后正常，12-09 的首席决策周期仍是待批准。
- 5.2 流程页：`catalog_zh.yaml` 新增说明（是什么、读哪些数据、谁在用、坏了影响什么）；从未切到 dispatcher 的研究工作流、
  以及首次切换之前的计划格显示"已暂停"而不是"应跑未跑"；切换后漏跑仍显示"应跑未跑"（新测试）。
  待第一次周六例行运行后核对格子与运行记录一致、人为跳过显示"应跑未跑"，未勾。
- 5.3 `docs/ARCHITECTURE.md`（数据—Agent 对接图、角色契约表、Payload）与 `docs/OPERATIONS.md`（时间表、财报路由、报告表、
  手动运行与切换命令）。手动命令在 7.1 真实运行时按原样执行。
- 测试：`tests/test_thesis_schedule.py` 9 项，`tests/test_ops_dashboard.py` 新增 1 项；相关 16 个测试文件 332 项通过。
  4 项失败与本组无关，在未改动的 HEAD 上同样失败（owner-switch 初始化、ai_hardware 计划扇出数、layer_split 未知层、
  layer_review 引用数据源）。
- 数据读取：定时运行与回放一样用只读连接读平台数据库，不记录消费快照；写入只有投影与判读缓存。

## 7.1 第一次真实运行（2026-12-09 21:57 台北，用户批准"先手动跑一次"）

- 走调度器的手动运行（`ats workflow run --task thesis-monitor …`）被拒：调度器下任何运行都要求负责人已是 dispatcher
  （`check_owner`），而切换负责人即启用周六定时，用户只批准了先跑一次。改为直接调用运行入口 `agents/thesis/entry.run_monitor`
  （不经调度，负责人保持暂停），脚本见 scratchpad `manual_run.py`。
- 结果：投影 `329b7afb0a37395858cb51a98dd4f18a`，结论"维持"（复核点：Gemini 4 Argon 满 8 周；减仓"记录待复核"：收入增长 R6；
  首份季报前禁止加仓）；报告 `持仓论点监测-ANT-2026-12-09.md` 写入 Obsidian 目录；飞书推送"首期监测"一条。
- 模型请求 1 次（`llm_calls`：deepseek-v4.1-flash-1017，输入 7,368 / 输出 857 token，$0.00056，finish_reason tool_calls）。
- 4.3 核对：看板 `/dashboard/thesis` 显示 2026-12-09 这一期，报告各表格的每一格都在页面上；报告文件与按投影重新渲染的文本逐字一致。
- **缺陷**：模型把三个定性指标名写成"名称（说明）"（例："非编程产品披露（非编程产品的单独披露）"），按名称严格匹配被当作越界
  全部丢弃，报告里没有定性判读；回答因"缺少定性判读"未入缓存。已修：`narrator._name()` 去掉括号说明后再匹配，SKILL 写明只抄括号前的
  名称，新增测试。命中解释（OpenRouter 份额标"口径变化"、新增年化收入、R6）与摘要正常，均引用了具体数字。
- 因有缺陷，未启用周六自动运行；修复后的效果须再请求 1 次验证。

### 第二次真实运行与启用（2026-12-09 22:07 台北，用户批准"再跑一次"）

- 同样经运行入口直接调用。投影 `59804a576b3f14913a8b2598855cf182`，报告 `持仓论点监测-ANT-2026-12-09-v2.md`。
  1 次请求（输入 7,413 / 输出 887 token，$0.00057）；回答完整，已入缓存（`llm_judgement_cache` kind thesis_narration 1 条）。
- 修复生效：三条定性判读都写入报告（非编程产品披露、收入结构与行业案例、生态嵌入均为"无法判断"，各有理由与招股书引用）。
- 第一次运行即复核点（Gemini 4 Argon 满 8 周后的首次运行，结论"维持"）；第二次已不是复核点（结论"观察中"），所以两次分别覆盖
  "复核点"与"普通运行"，复核点是真实触发而非模拟。第二次的飞书推送内容为"离开复核点"（复核点标记变化，按规格推送）。
- 与签字核对表对照：两次运行的 21 个指标判定与 15 条规则结果，和 as-of 12-03 回放（即 13.8 签字的结果，见第 2 组记录）逐项相同，无差异。
- 启用：用户条件"若无问题可批准启用周六自动跑"已满足，`ats dispatch resume --workflow thesis-monitor`（负责人日志 switch → dispatcher，
  fundamental 健康检查 ok，警告"ANT: no financial rows"）；常驻调度重启后的工作流清单含 thesis-monitor。首次定时运行 2026-12-12 11:00 台北。

## 5.2 流程页核对（2026-12-13）

- 首次周六例行：2026-12-12 11:00 台北，`run-20dca1fd745d25c5fab615572d003829` 完成，1 次模型请求 $0.0006；流程页 12-12 格子
  为"完成"且引用同一运行号，12-05（启用前）为"已暂停"。
- 跳过一次：把 `ats.sqlite` 与 `phase_f_dispatch.sqlite` 备份成副本，在副本里删掉 12-12 这次运行，用同一个 `workflow_grid` 读取，
  12-12 变为 `missed`（应跑未跑）。生产库未改动。

## 7.2 阶段回归（2026-12-13，未通过）

- 方法：两个干净工作树，当前版 4577ad7 与改动前 69be71f（本 change 第一个提交之前），`PYTHONPATH=<工作树>/src`，
  `pytest -q -p no:randomly`，研究任务流与投影相关 101 个测试文件（其中 8 个是改动前没有的新文件）。
- 结果：当前版 34 failed / 1525 passed；改动前 33 failed / 1377 passed。33 个两边都失败，未逐条登记在 `docs/TEST_BASELINE.md`。
- 按测试名新增 1 个：`test_workflow_triggers.py::test_event_route_rejects_unadmitted_release_material`。旧断言没有包含 5.1 有意加入
  财报路由的 thesis-monitor；已更新断言，并加上"NVDA 经 `route_applies` 过滤后不含 thesis-monitor"。复跑通过。
- 被既有失败掩盖的新增 1 处：`test_architecture_guards.py::test_the_guard_passes_on_the_current_tree_with_the_declared_exceptions`
  两边都失败，但当前版多 2 条违规，均来自 `agents/thesis/inputs.py` 的 `ProductionInputs.open`：直接导入
  `ats.data.stores.structured.repository` 与 `ats.data.stores.unstructured.platform`。角色代码不得绕过数据产品层直接打开数据库。
  只是结构问题，读数与判定不受影响。**修复前 7.2 不勾选。**
- 另有缺陷待修：`_series_openrouter_spend_share_weekly` 读字段 `share`，产品输出的是 `estimated_spend_share`。

### 7.2 修复与复核（2026-12-13，通过）

- 架构违规：新增 `data/products/readonly.py`（`open_readonly_products` / `ReadOnlyDataProducts`：只读、不登记消费快照，提供公司披露、
  派生比率与文档原文）；`ProductionInputs` 只接收数据产品，删除 `open`。护栏扫描只剩改动前已有的 2 条（layer、sector 读
  `l1_lab_readings`）。
- 花费份额：改读 `estimated_spend_share`；新增测试用真实产品输出比对，避免再读不存在的字段。
- 修改前后按截至 12-03 03:00 与 12-12 03:00（UTC）各算一次：两次的 37 项判定、规则结果与结论全部一致；唯一变化的序列是 12-12 的
  花费份额，由空变为 2026-11-30 那周 51.27%，依据文字由"未覆盖"改为"历史不足（需要连续 8 个完整周，现有 1 周）"。0 次模型请求。
- 测试：涉及论点监测、OpenRouter、披露指标与护栏的 49 个文件，8 failed / 633 passed；8 个失败在 69be71f 上同样失败，失败原因
  逐行相同（只有随机编号不同）。此前 101 个文件的对照中仅有的 2 处新增已分别更新断言和修复，新增失败为 0。
