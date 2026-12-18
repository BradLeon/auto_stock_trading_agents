# Verification

## 第 4、5 组：解禁窗口与代理 beta / 代理簇（2026-12-08）

### 用户决定（2026-12-08）
- 解禁窗口：解禁日**前 3 天、后 2 天**（自然日，纽约日期）。规格示例的前后各 7 天会让 12-08 至 02-09 只剩 12-23 至 12-28 可加仓，用户改为前 3 后 2。
- 代理值：ANT `beta 2.0`，相关簇跟随 NVDA（NVDA 不在持仓则 SNDK），满 60 根日线后停用。
  依据：上市后 11 个交易日实测 beta 对 SPY 1.37、对 QQQ 1.05，年化波动 ANT 约 125%、QQQ 约 52%；
  与 SNDK 相关 0.79、GOOG 0.43、NVDA 0.18（样本太短，只作参考）；持仓 AI 标的 beta 中位数 2.16
  （NVDA 2.32、SNDK 3.40、COHR 2.16、TSM 1.24、GOOG 1.20，`var/risk_beta_cache.json`）。

### 4.1 / 4.2 解禁窗口
- 规则包：`config/risk.yaml` 新增 `event_windows.ANT.lockups`，日期取自 424B4（招股书日期 2026-11-18 后第 27/48/62/76 天，
  见 `ant-data-onboarding/verification.md`「16.3 解禁日」）：

  | 解禁日 | 窗口 | 批次 |
  |---|---|---|
  | 2026-12-15 | 12-12 至 12-17 | 6.0% |
  | 2027-01-05 | 01-02 至 01-07 | 6.0% |
  | 2027-01-19 | 01-16 至 01-21 | 7.0% |
  | 2027-02-02 | 01-30 至 02-04 | 7.0% |

  按财报发布日相对计算的批次（FY26、Q1、Q2）待财报日公布后再登记。
- 规则：`review_revision` 新增 `lockup_window`。直接买入被锁定标的（含映射到同一经济实体的包装产品）在单笔上限等检查之前就驳回；
  其他让该实体净经济敞口增加的订单在合并后果上驳回；减仓与持有不受影响。违规写明窗口起止与解禁日。
- 测试 `tests/test_risk_event_windows.py`：窗口内买单驳回并写明边界、窗口内卖单不受影响、映射到 ANT 的杠杆包装产品被驳回、
  其他标的与窗口外不受影响、评估列出进行中与下一个窗口、窗口与代理值计入规则集版本。
  - 与任务原文的差异：`TradeDecision` 目前只表示股票订单（`marginal.project_trade` 注释），期权订单在系统里写不出来，
    "通过期权增加敞口"改用"映射到 ANT 的杠杆包装产品"验证；合并后果检查按经济实体净敞口判定，期权订单将来出现时同样适用。
- 规则集版本：`ruleset_version` 现在也哈希 instruments 登记（layer_split、代理值都影响判定）；变更后为 `risk-6ae376cb54cf`。
  旧审查记录仍按其记录的版本可查。`event_windows` 与 `instruments` 不在层评审 / 行业配置的谱系段内，不需要重跑评审。
- 风险日报与风控上下文：结论段新增"解禁窗口（进行中 / 下一个）"与"代理值"行。

### 5.1 / 5.2 代理 beta 与代理簇
- `instruments.<SYM>.proxy: {beta, cluster_with, until_bars}`：没有 beta 读数且日线少于 `until_bars` 时用代理 beta
  （组合 beta、beta 贡献、压力测试都用它）；相关性算不出来时并入 `cluster_with` 中第一个在持仓里的标的所在簇；
  历史够了自动改用计算值并在日报注明"代理值停用"。未声明代理的标的保持原处理（beta 按 1.0、单独成簇）。
- 测试：历史不足用代理并标注、达到长度后切换、未声明代理保持现有处理。

### 用生产数据核对（只读）
TWS 未连（7496 拒绝连接），按 12-08 风控日报的正股持仓重建组合（不含期权），用新代码评估：
- ANT：`beta 用代理值（代理 beta 2）：只有 12 根日线（< 60）`；`相关簇并入 NVDA 所在簇`，簇为 ANT、NVDA、NVDL、TSM。
- 评估日 12-08：列出"下一个"窗口 12-12 至 12-17；买 ANT $2,000 被 `state_blocks_increase`（EMERGENCY 修复态）驳回，解禁规则未触发。
- 评估日 12-14：列出"进行中"窗口与"下一个"窗口 01-02 至 01-07；买 ANT $2,000 只有 `lockup_window` 一条违规。

### 定向测试
`tests/test_risk_event_windows.py` 9 项；风控 / 订单审查 / 层拆分 / 谱系相关共 67 项通过（代码改完后）；配置写入后
相关 27 项中 26 项通过，`test_config_lineage_content_hash[sectors/ai_hardware.yaml]` 为既有失败（合并前 HEAD 同样失败）。

## 第 1、2、3、6 组：主理人接入论点监测（2026-12-10）

### 1.1 快照可选类别（已勾）
- `decision_profiles.yaml` 的 `optional_categories.ai_hardware` 加 `thesis_monitor`（在 `profiles` 之外，档案哈希不变，
  测试对比 HEAD 版本）。`assemble.thesis_reviews`：`config/thesis/` 下每个标的取最新一份监测投影，已发布、不晚于本轮截止、
  不超过 8 天才冻结进 `optional_items`；过期写进 `optional_excluded`（标 `category: thesis_monitor`），不计缺口、不阻断。
- 主理人上下文新增「持仓论点监测（可选类别）」块：结论、复核点、加仓禁止、信号、优先级说明、规则结果、成立规则的依据、
  恶化指标读数、仓位档位；模型解释作附注；复核点上成立的退出规则列为"必须表态"。
- 测试 `tests/test_chief_thesis_monitor.py`（6 项）：有效时可见、过期不进快照且不阻断、晚于截止不读、只有复核点的退出要求表态、
  档案哈希不变。架构守卫允许 chief 读 `thesis_monitor`（读取方授权本就含 fundamental 生产者）。

### 1.2 / 3.3 主理人 skill（已改，未勾）
- `skills/chief/SKILL.md`：信号层级新增第 5 条（只有复核点可行动、退出必须表态、降档 / 记录待复核的区别、加仓禁止、档位一次只跨一档、
  同一读数不重复计数）；持仓复查须引用监测；有监测标的的 `invalidation` 须引用退出规则编号。
- 验证需要用合成快照让主理人真实跑，等用户批准请求数。

### 2.1 / 2.2 表态关口（已勾）
- `schemas/decision.SignalResponse`（标的、规则编号、propose / decline、理由）；主理人输出 `signal_responses` 可选，旧输出照常校验。
- `decision/signal_response.py`：从快照冻结的监测投影取复核点上成立的退出规则；缺表态、propose 却没有该标的的减仓 / 清仓单、
  decline 理由少于 15 字、有监测标的的订单 `invalidation` 没引用 E 编号，都列为缺失。
- `graph/chief.py`：`chief_decide` / `chief_revise` / `boss_revise` → `signal_gate` → `risk_gate`。缺失时退回 `chief_revise`
  （`decide.revise_after_signal_gate` 把缺失写进提示），不进风控；退回次数与风控驳回合计受 `max_risk_rounds` 限制，用尽转人工复核
  （先建周期行）。表态随修订理由落库，No Action 写进不行动理由。
- **开关**：`decision_profiles.yaml` 的 `thesis_signal_gate.enabled`，现为 `false`——只在修订理由与风控备注里记下"本会退回"，
  不退回。原因：主目录代码由定时任务直接运行，按设计的迁移顺序，关口要在 2.3 合成回放验证后再打开。
- 测试 `tests/test_thesis_signal_gate.py`（14 项）：缺表态被退回且不进风控、有理由通过、非复核点不要求表态、退回计入修订上限、
  无主理人的种子运行放行、修订提示写明缺失、表态随修订落库、只读快照冻结的投影、开关关闭时只记录、开关默认关闭。

### 3.1 档位（已勾）
- `schemas/thesis.Tiers`（observe < standard < target）；`config.load_thesis_config` 在声明了 `tiers` 时按
  `risk.yaml instruments.<SYM>.layer_key` 的层静态上限校验，超限加载失败并写明档位。未声明时配置摘要不变（仍为 12-09 两次运行的
  `cf68cd144b2f1c9e`）。测试 `tests/test_thesis_tiers.py`（4 项）。与设计稿的差异：L1 静态上限已于 12-07 由 10% 提到 15%。
- 3.2 档位数值待用户定。

### 6.1 交易日志（已勾）
- `journal_entries` 新增可空列 `thesis_basis_json`（启动时自动加列）：监测投影、与订单方向一致的成立规则（减仓看 exit/reduce，
  加仓看 add）及其依据（依据里有读数与变化量）、主理人对该标的的表态。测试 2 项（降档交易落库含规则编号与读数；无监测为空）。

### 6.2 文档（已改，用户 2026-12-14 确认，含"退出须清仓、退出不受档位约束"两句）
- `docs/ARCHITECTURE.md` §10.1 新增可选类别说明，§10.2 新增表态关口（第 5 条）与交易日志、档位（第 6 条）；`risk.yaml` 注释说明退出信号
  不是风控规则、档位与层上限的关系。

### 定向测试
主理人 / 论点 / 日志 / 解禁 / 架构守卫 / 看板共 358 项通过；2 项失败为既有：`test_chief::test_run_chief_cli_executes_when_decisions`
（测试夹具缺 `L2_cloud`、`L5_chip_design` 层，`layer_split` 校验报错，approval_cli 同因）与架构守卫（`layer_review.py` 引用数据源）。

### 3.2 档位权重（2026-12-10，用户定）
- `config/thesis/ANT.yaml`：`tiers: {observe: 0.03, standard: 0.06, target: 0.09}`（观察仓 3%、标准仓 6%、目标仓 9%）。
- 依据：L1 静态上限 15%；GOOG 有 30% 计入 L1，ANT 在 L1 的实际余量约 9.8%；L1 降为标配时有效上限 15% × 0.6 = 9%，目标仓取 9% 不破限。
- 加载校验通过。监测配置摘要因此由 `cf68cd144b2f1c9e` 变为 `8f5b14261e0fe1cb`：下一次监测运行的计划配置哈希随之变化，
  不复用 12-09 的投影（周六本来就是新一期）；规则与指标未变，判定不受影响。

### 1.2 / 2.3 / 3.3 合成信号回放（2026-12-10，用户批准 3 次请求）

方法：脚本与全部输入输出在 `var/replays/ant-decision-20261210/`（`replay.py`，`run/context-*.txt`、`run/result-*.json`，不入库）。
底稿为 12-09 21:00 周期存档的完整上下文（待审批报告的审计段，ANT 5.8%，EMERGENCY 修复态），在「事件簇对齐」前插入用
`assemble.thesis_block` 渲染的合成监测块（规则名、档位取自真实 ANT 配置）；只发生产 `chief_decide` / `chief_revise` 的同一请求
（`decide.from_context` / `decide.revise_after_signal_gate`），表态检查用生产的 `signal_response.check`。不读账户、不建决策周期、不下单。
先用假模型走通（0 次请求）。

请求：3 次 deepseek-v4.1-flash-1017（输入约 16.8 万 token / 次），$0.0182 + $0.0065 + $0.0094 = **$0.034**；`llm_calls` 主理人行 27 → 30。

| 场景 | 合成信号 | 主理人输出 | 结果 |
|---|---|---|---|
| A（2.3、1.2） | 复核点 E1 成立（竞品性价比领先 102 天 > 90，同期份额下降），R6 成立 | ANT `sell`，`target_weight 0.03`（卖 48 股，标准仓 → 观察仓）；`signal_responses`：E1 propose，理由列出 E1 读数；持仓复查 trim 并引用监测投影；`invalidation` 引用 E1 | 关口通过；**删掉表态后同一修订被退回**（"ANT：E1 缺表态"） |
| A2（2.3） | A 的输出删掉表态作为上一版，走关口退回后的修订 | 补上 E1 propose 表态，订单不变，`invalidation` 引用 E1 | 关口通过 |
| B（3.3） | 复核点降档信号：R3（模型领先）与 R6（收入增长）成立 | ANT `sell`，`target_weight 0.03`（标准仓 6% → 观察仓 3%），持仓复查写明"一次跨一档"；表态 R3、R6 propose | 只跨一档，未清到 0；关口通过 |

- 与任务原文的差异：3.3 原文为"升档信号"，改用降档。底稿里 ANT 基本面未覆盖（只允许持有或减仓），12-12 起又在解禁窗口，升档会被
  既有规则挡住，测不到"只跨一档"。
- 观察：A 里 E1 是**退出**信号，主理人也按"一次只跨一档"减到观察仓而没有清仓。规格允许"减仓或清仓"，因此合规；退出信号是否应
  直接清仓、不受档位约束，待用户决定（skill 目前未区分）。
- B 中主理人另写了一条 `rule_id: 降档` 的表态（不是规则编号）。关口只核对退出规则，不受影响。

### 退出信号即清仓（2026-12-10，用户决定）
- 回放 A 中主理人对 E1 只减到观察仓。用户决定：**退出就清仓**，不受档位"一次只跨一档"约束。
- 改动：`skills/chief/SKILL.md`（退出 = `sell`、`target_weight 0`，减一部分不算执行退出；档位只管减仓 / 升档信号）；
  `decision/signal_response.check`（表态为提案时，须有该标的 `sell` 且 `target_weight == 0` 的订单，否则视为缺表态退回）；
  关口退回提示、上下文"必须表态"提示、`SignalResponse` 字段说明；规格 `decision/thesis-signal-response` 与 design D2/D3 同步。
- 测试：`test_a_proposal_must_clear_the_position`（无单、只减到观察仓、买单都被退回；清仓通过）。按新规则，回放 A 的输出
  （`target_weight 0.03`）会被关口退回；B（降档到观察仓）不受影响。未重跑模型请求。

### 7.1 阶段关口回归（2026-12-10，后台）
- 范围：决策链、风控、主理人、审批、日志、书记员、交易员、执行授权、论点监测与架构守卫相关的 58 个测试文件
  （`tests/test_(chief|decision|risk|approval|journal|e2e|trade|trader|thesis|execution|clerk|order|architecture_guards|information_visibility)*`）。
- 方法：按 `docs/TEST_BASELINE.md` 的 A 类判据逐条 id 对照——同一批文件分别在当前代码（`fe75a12`）与决策改动之前的干净工作树
  （`3e7ab30`，`git worktree`，`PYTHONPATH` 指向各自的 src）上运行，`-p no:randomly`。
- 结果：当前 **5 failed / 651 passed / 22 errors**；基线 5 failed / 623 passed / 1 skipped / 22 errors。失败与错误的 27 个 id
  **完全相同，新增失败 0**（多出的 28 项通过是本 change 新增的测试）。
- 27 项既有失败的归属：
  - `test_approval_cli` 22 errors + 1 failed、`test_chief::test_run_chief_cli_executes_when_decisions`、
    `test_trade_schedules::test_a_new_chief_cycle_supersedes_yesterdays_waiting_and_rejected_cycles`：测试夹具的层名册缺
    `L2_cloud`、`L5_chip_design`，`risk.yaml` 的 GOOG `layer_split` 校验报错（l1-model-layer-coverage 拆层后遗留）。
  - `test_architecture_guards`：`agents/layer/layer_review.py` 直接引用数据源 `l1_lab_readings`。
  - `test_clerk_report::test_the_position_check_compares_with_the_previous_snapshot`：顺序依赖（单独运行通过，D 类）。

### 打开表态关口（2026-12-10，用户决定）
- `config/workflow/decision_profiles.yaml`：`thesis_signal_gate.enabled: true`（在 `profiles` 之外，档案哈希不变）。
  前提：2.3 合成回放通过、7.1 回归新增失败 0。测试 `test_the_switch_is_on`。
- 主理人周期在常驻调度进程内运行；为让今晚 21:00 的周期用上快照可选类别与关口代码，常驻调度须在当天研究任务结束后、21:00 前重启。

### 7.2 解禁窗口观察（2026-12-18 核对，生产库只读；用户 12-18 接受并归档）
- 窗口：2026-12-15 解禁，前 3 后 2，即 12-12 至 12-17（`risk.yaml` `event_windows.ANT.lockups`）。
- 窗口内的主理人周期：
  - `chief-20261214-130000`：修订 1、2 都没有 ANT 订单；上下文采纳 L1"ANT 增持"但注明受加仓禁止约束，没有下单。后被 12-17 周期取代。
  - 12-15：没有主理人周期（另有一条 12-15 19:00 起状态停在 running 的运行记录，未查，与本项无关）。
  - 12-16：定时周期因账户实时状态不可用被阻断；13:52 补跑的 `chief-20261216-135252` 进入人工复核，没有 ANT 订单。
  - `chief-20261217-130000`：修订 1、2 都没有 ANT 订单，"考虑未采纳"里写明 ANT 有加仓禁止；等待用户批准。
- 风控驳回 2 次，规则都是 `marginal_policy`（GOOG），与 ANT 无关。
- 结论：窗口内没有 ANT 加仓提案通过风控，满足验收条件。**限制**：同期账户处于 EMERGENCY，禁止一切新买，主理人未提出 ANT 加仓，
  `lockup_window` 规则在生产中没有实际拦截过订单，只有合成测试证据；下一个窗口是 1-02 至 1-07（1-05 批次）。
