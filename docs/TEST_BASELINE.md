# 测试基线：入口、测量条件与归因判据

> 为什么有这份文档：基线数字只有在**命令、依赖范围、执行环境条件**三者一起给出时才可复核。
> 曾经出现的失败是「121 failed / 263 errors」被当成回归排查，而其中 263 项 error 其实是执行环境
> 的删除配额打断了 fixture setup——环境限制伪装成了业务失败。本文件固定这三要素，并给出
> 「环境性失败 vs 业务回归」的判据。

---

## 1. 唯一入口

```bash
./scripts/run_tests.sh                       # uv sync --all-extras + uv run pytest（参数透传）
./scripts/run_tests.sh --check                # 只装依赖并校验各可选分组均可导入
./scripts/run_tests.sh --batched 8            # 受限环境下的分批取证（不能替代全量基线）
./scripts/run_tests.sh tests/test_risk.py -k survival
```

脚本内部等价于 `uv sync --all-extras` + `uv run pytest -q --tb=no -rA --basetemp=<仓库内 tmp/>`。
**不要**用 `PYTHONPATH=src .venv/bin/python -m pytest` 替代：后者不保证可选分组已装入，缺分组时
失败会伪装成业务断言失败（`ats.runtime.optional_deps` 现在会把这种缺失显式报成
「模块 + 所属 extras 分组」）。

- **依赖范围**：`pyproject.toml` 声明的全部 extras——`data`、`broker`、`memory`（chromadb）、
  `schedule`、`memory_persist`、`channel`、`dev`。测试面需要**全部**装入；部署机仍按角色挑选分组
  （见 `docs/DEVELOPMENT.md` 第 1 节），`memory` 的 chromadb 只是未接入运行时，装它不代表部署依赖。
- **环境探针**：`--check` 会导入 `apscheduler`、`pandas_market_calendars`、
  `langgraph.checkpoint.sqlite`、`ib_async`、`fastapi`、`chromadb`，任一缺失即报出模块名与分组。

---

## 2. 测量记录

### 2.1 权威测量（验收判据）

#### 2026-10-07（Phase F task 13.6，本机 uv 环境）

| 项 | 值 |
|---|---|
| 命令 | `./scripts/run_tests.sh -p no:randomly --junitxml=… --deselect tests/test_factset_index_semantic_local.py::test_semantic_core_passes_with_exact_index_and_technology_reviews` |
| 依赖范围 | `uv sync --all-extras`（探针 6 个可选模块全部就绪） |
| 执行环境条件 | 本机执行、**删除配额阈值提至 100000**、`--basetemp` 在仓库内 `tmp/13.6/`；`uv` 0.12.15 托管 CPython 3.12.12（`.venv/pyvenv.cfg` 内 `uv = 0.9.25`） |
| 结果 | **45 failed / 3072 passed / 0 errors / 2 deselected（2533.42s ≈ 42 分钟）** |
| 归因后 | **0 例本 change 引入的回归**（详见下表） |

**为什么带 `--deselect`**：首次全量在 36% 处停在
`test_factset_index_semantic_local::test_semantic_core_passes_with_exact_index_and_technology_reviews`
（已登记的预存在 hang，`e80671a` 引入，语义 PDF 管线）。该 hang 使全量无法跑完，
故重跑时**只排除这一条**——被排除的是 1 个测试项（参数化 2 例），不是一批测试。
两次运行的读数分别存档，不把「跑到 36% 的部分」与「跑完全量的部分」混为一谈。

**45 例的四类归属**（`scripts/attribute_test_failures.py` + `git worktree` HEAD 对照）：

| 类 | 例数 | 判据 |
|---|---:|---|
| **A 既有失败** | 27 | 在 `git worktree add /tmp/ats-base HEAD` 的干净基线上**同样失败**（逐条 id 对照，非文件级） |
| **B 停用下单所致** | 16 | 用户 2026-10-06 裁决的 C3 决定（`AUTO_EXECUTION_ENABLED = False`，见任务 7.9）。**有意为之，不是回归**；恢复条件已记录在 `PHASE_F_GROUP_PROGRESS.md` 的 `PF-7-03` |
| **C 退役表守卫命中** | 1 | `test_data_layer_write_cutover` 命中本 change 新增的 `intake_verification.py`。**已在本轮修复**（见下） |
| **D 顺序依赖** | 1 | `test_write_lease`，隔离运行通过；全量中受前序测试影响 |

**C 类的处置**：`intake_verification.py` 的 `NEUTRAL_FACT_TABLES` / `PROJECTION_TABLES`
只是**分类标签**（让 7.3 能判定「分析角色把观点写进中立事实表」），不执行 SQL。
守卫按字面量匹配退役表名，因此命中。已把该模块加入守卫的 `SANCTIONED`——
与既有的 `ownership.py` 同属「**为管制而列出表名**」这一类，注释里写明了理由。

**加白名单后必须证明守卫没被削弱**（否则「加白名单」就是消音器）：
向该模块的**函数体内**注入一条真实的 `INSERT INTO evidence_facts`，守卫仍判失败
（`_probe_write` 被点名）——因为白名单只放了 `<module>` 作用域，函数体不在其中。
读侧的三处 `execute` 亦已逐一核对：两处参数化，一处 f-string 但只从硬编码的
6 元组 `_PRODUCTION_WATCH_TABLES` 取值、以 `mode=ro` 连接，且列的是**新表**
`data_evidence_facts` 而非退役表。

#### 2026-10-19（父 change 12.1，本机 uv 环境）

| 项 | 值 |
|---|---|
| 命令 | `./scripts/run_tests.sh -p no:randomly --junitxml=… --deselect tests/test_factset_index_semantic_local.py::test_semantic_core_passes_with_exact_index_and_technology_reviews` |
| 结果 | 首轮 86 failed / 4334 passed / 21 errors；修复后最终全量 **57 failed / 4387 passed / 0 errors**（4444 个测试，81 分钟） |
| 归因 | 57 个失败：41 个旧批次/读取切换机制（被 10-15 裁决取代，只能从运维命令到达）、4 个决策路径夹具债、12 个 13.6 之前已登记的既有失败；没有产品缺陷。逐组根因、第一次失败的提交和处置见 `docs/archive/PHASE_F_PARENT_12_ACCEPTANCE_20261019.md` |
| 方法 | `scripts/attribute_test_failures.py` 按文件与签名归因；对没登记过的 72 个失败用 `git worktree` 在 8 个更早的提交上逐个对照，确定第一次失败的提交 |
| 之后的退役（2026-10-20） | Phase F 两个 change 归档后，读 git 忽略的 `docs/validation/` 记录、守卫已归档 change 的测试随之退役：删除 `tests/test_phase_f_record_guardian.py`、`tests/test_phase_f_progress_doc.py`，以及 `test_intake_cli.py` 中 3 个、`test_cutover_cli.py` 中 6 个校验 `PHASE_F_CUTOVER_RUNBOOK.md` 内容的测试。它们在 10-19 全量里都是通过的，所以失败数不变，通过数相应减少 |
| 旧调度器删除（2026-10-20） | 随 `src/ats/runtime/scheduler.py` 删除：`test_scheduler.py`、`test_scheduler_jobs.py`、`test_factset_semantic_schedule_local.py` 整份删除；`test_score_state`、`test_pead_async`、`test_events`、`test_chain_{articles,evidence,sources}`、`test_macro_strategy`、`test_sector`、`test_factset_earnings_insight`、`test_managed_cache_miss_local`、`test_workflow_data_cutover` 中只测旧级联/周报/打分窗口的用例删除；Phase F 调度与启动测试改为驱动 `dispatcher_daemon`。10-19 登记的 C 组里 `test_workflow_data_cutover` 那 1 个失败（检查旧调度器里一行导入）随之消失 |
| 旧手动入口与命名退役（2026-10-27，退役变更第 5 组） | 未重跑全量，按受影响文件对照。**新增**：`test_data_health_cli.py`（`ats data health --consumer` / `health-log`）、`test_retired_research_commands.py`（15 个旧命令返回替代写法且不运行分析师）、`test_schedule_owner_switch.py` 3 例（`pause`/`resume`、旧名只提示、有 running 认领时拒绝停用）。**改写**：`test_phase_f_startup_admission.py`、`test_phase_f_business_wiring.py` 里 3 处原本通过旧命令进入的用例改为直接调入口函数。**删除**：无测试文件删除。对照（同一批 id，干净基线 `3b2a745` 的 worktree 与当前树）：`test_phase_f_opinion_execution`（1 失败）、`test_phase_f_research_gate`（2）、`test_phase_f_schedule_runtime`（1）、`test_phase_f_scoped_intake`（8 失败 10 错误）、`test_phase_f_stage_one`（4）失败集合**完全相同**；`test_cutover_cli` 的 3 个失败与 `test_sector_allocation::test_sector_allocation_projection_published_with_input_refs` 在更早提交上同样失败；`test_phase_f_acceptance_reports` 25 例全过。`test_phase_f_independent_runner`（2 失败）、`test_phase_f_integration_evidence`（21 错误）两份当前树结果已有，干净基线上的对照仍在后台运行，出结果前不下「既有」结论。本批没有新增失败 |
| 登记修正与 allocation 退役（2026-10-27，退役变更第 6 组） | 未重跑全量，按受影响文件对照。**改写**：`test_legacy_retirement.py`（登记集合去掉 `task_projections.legacy_columns`、`evidence_fact_projections.legacy_observation_id`，改为断言二者留在 active 清册且无墓碑；`layer_verdict.allocation` 改断言 retired 且无消费方）。**新增**：`test_sector_viz.py` 1 例（历史行的 allocation 能读回，但展示档位只由 `layer_status` 推出）。**删除**：无。受影响文件：`test_sector_viz`、`test_layer_review`、`test_layer_report`、`test_layer_budget`、`test_sector`、`test_sector_cutover`、`test_layer_cutover`、`test_l1_analyst_context`、`test_legacy_retirement`、`test_retirement_clearance` 全过；`test_sector_allocation::test_sector_allocation_projection_published_with_input_refs` 1 例失败，在更早提交上同样失败（既有）。本批没有新增失败 |
| R4 旧分析代码删除（2026-10-27，退役变更第 7 组） | 未重跑全量，按受影响文件对照。**删除**：`test_monitor.py` 整份（5 例）；`test_broker_risk.py` 的 2 个 `assess` 用例；`test_triage.py` 里 4 个经 `pead.monitor` 驱动的用例；`test_information_analyst.py` 的 `test_monitor_chain…` 1 例；`test_collection_boundary.py` 里 `news_inputs` 的断言。**改写**：monitor 的两条保证（信息分析师不得发出预期变更、失败不发简报且不写 dossier）改为直接驱动 `documents.run_document_pass`；`test_triage` 剩余用例改指 `agents/information/triage`。对照：`test_triage`、`test_information_analyst`、`test_broker_risk`、`test_risk_validator`、`test_decision_risk_review`、`test_retired_research_commands`、`test_legacy_retirement`、`test_assurance_surface`、`test_information_closeout`、`test_information_output_quality`（196 例）、`test_phase_f_trader_a`、`test_dataflow_assurance`、`test_architecture_guards`、`test_fundamental_modes`、`test_intake`、`test_anthropic_consumer_boundaries`、`test_target_consumer_identity`、`test_dataflow_assurance_parity`、`test_phase_f_entry_evidence`、`test_phase_f_startup_admission`、`test_workflow_test_baseline` 全过；`test_collection_boundary::test_technical_review_publishes_per_entity_projections` 1 例失败，在 3b2a745 基线同样失败（既有）。**回归并修复**：`test_phase_f_business_wiring` 的 `run_layer_review` 用例失败，根因是第 5 组 2cd1fb5 误删 `@scoped_read("layer")`，已补回。本批没有遗留的新增失败 |
| 停用 / 恢复缺口修复（2026-10-27，退役变更 8.1 缺口 a/b/c） | 未重跑全量，按受影响文件对照（13 个文件 267 例，266 通过）。**新增 10 例**：`test_schedule_owner_switch.py` 9 例（作废触发恢复后不重跑、定时/手动跳过记录且去重、Dispatcher 拥有时无记录、停用区间内触发记为 `skipped_by_pause`、未结束的停用、从未迁移不算停用、已有认领不重分类、`voided_by_pause`、事件触发）、`test_workflow_ownership.py` 1 例（日历路径跳过记录且去重）。**删除 / 改写**：无。唯一失败 `test_phase_f_schedule_runtime::test_committed_result_survives_control_record_crash_without_republication` 在 3b2a745 基线同样失败（既有）。本批没有新增失败 |
| **全量权威测量（2026-10-27，退役变更 10.1）** | 命令 `./scripts/run_tests.sh -p no:randomly -v --junitxml=var/test_runs/retire-final.xml`（HEAD f74d21a，含缺口 a/b/c 修复）。结果 **73 failed / 4507 passed / 10 errors**（4590 个测试，2 小时 15 分）。**与 10-19 的 57 failed / 0 errors 不同，且差异不是退役造成的**：把这 83 个失败/错误涉及的 17 个文件，在退役变更起点 3b2a745（第 1 组之前）的干净 worktree 上用同一命令逐文件重跑，失败集合与现在**逐项一致（83 对 83，新增 0、消失 0）**。即退役 8 组改动没有引入任何失败，也没有修好任何失败。构成：test_batch_manifest 17、test_read_cutover 16、test_batch_cli 5、test_cutover_cli 3 共 41 个，沿用 10-19 裁决的「旧批次/读取切换机制」；test_phase_d_e2e 3、test_phase_f_research_gate 2、test_phase_f_schedule_runtime 1 等沿用既有登记；**10-19 之后、退役之前新出现的**有 test_phase_f_scoped_intake 18（8 failed + 10 errors）与 test_phase_f_stage_one 4（`unregistered implementation dependencies: …issuer_ir…`，由 issuer_ir_files 入库那批提交引入的指纹登记缺口）、test_research 4、test_factset_earnings_insight 4 等，它们在 3b2a745 就已红，不属于本 change，**未处置，只登记**。本 change 对测试集的净变化：4444 → 4590 个测试（含退役前其他变更），本 change 自己的删除/新增见上面第 5–8 组各行。 |
| 交易路径切换第 2 组（2026-10-28，`switch-trade-path-and-retire-r5` 2.1–2.9、2.11） | 未重跑全量，按受影响文件对照（调度/切换/审批/退役相关 21 个文件 417 通过，决策与上下文相关 234 通过，审批与排程新增文件全过）；**最终全量放在第 3 组之后，且必须先在干净 worktree 重测证据指纹基线（`src/` 已变）**。**新增测试文件**：`test_approval_cli.py`（18 例：待审批列表、风控未过不出现、hash 前缀、批准时刷新快照并对同一修订确定性复审、复审结论不同则拒绝、修改意见与 2 次上限、提醒不带链接、supersede、重复批准返回首个结果）、`test_trade_schedules.py`（14 例：停用时不注册且不在期望触发集、交易日历、启用后认领去重、补跑只补 resume 之后的 tick）、`test_decision_read_audit.py`（7 例：旧决策表读取白名单守卫）、`test_approved_not_executed.py`（6）、`test_chief_context.py`（7：风控状态块、陈旧与缺失标记）、`test_live_authorisation_provenance.py`（8）、`test_ibkr_client_id.py`（5）。**恢复**：`test_chain_to_factor.py` 3 例（Chief 看到量化与复合排名的分歧但没有权重、纯量化不增加内容、`feed_chief_basket` 关闭即撤）。**改写**：`test_chief.py`、`test_chief_snapshot.py`、`test_chief_temporal.py`、`test_phase_d_e2e.py`、`test_decision_snapshot.py`、`test_consumer_cutover.py`、`test_consumer_health.py`、`test_live_route_drill.py`、`test_retirement_clearance.py` 等改为驱动新的读取入口与审计表。**删除（共 18 个函数，随旧读取路径一起退役）**：旧上下文装配与双读对账（`test_assemble_*` 4 例、`test_sector_block_renders_layer_boom_scores`、`test_pead_block_renders_signal_chain_summary`、`test_dual_read_paths_agree_and_diffs_are_zero`、`test_dual_read_counts_disagreement`）、旧评分与交易历史读取（`test_score_actionable_once_then_consumed`、`test_recent_actions_shows_execution_status`、`test_unexecuted_proposal_does_not_hard_suppress`、`test_v1_is_background_to_the_chief`、`test_v2_is_actionable_to_the_chief`、`test_promoted_v1_becomes_actionable`、`test_consumed_score_stays_background`、`test_score_age_comes_from_the_run_not_the_monitor_bump`）、仅研究消费者可切换的两条旧约束（`test_only_research_read_consumers_can_switch`、`test_restore_only_moves_research_consumers`，已被 2.11 给 risk/trader 补读路由取代）。**登记、不处置的失败（本组之前就红，干净基线同样失败）**：`test_cutover_cli` 3、`test_sector_allocation::test_sector_allocation_projection_published_with_input_refs` 1、`test_collection_boundary::test_technical_review_publishes_per_entity_projections` 1、`test_phase_f_schedule_runtime::test_committed_result_survives_control_record_crash_without_republication` 1、`test_phase_f_research_gate` 2。本组没有新增失败；中途出现的 1 个（`owner_switch` 拒绝信息改词后 `test_schedule_owner_switch` 的正则不匹配）已修，复跑 25 通过。 |
| 交易路径切换 T0.8 全量（2026-10-29，`switch-trade-path-and-retire-r5` 3.4） | 干净 worktree `fdc56a3`，`pytest -q --tb=no -rA -p no:cacheprovider -p no:randomly -v`（worktree 的 `.venv` 链接主仓库环境、`PYTHONPATH` 指向 worktree；`uv sync` 因 onnxruntime 不在缓存无法离线完成），1 小时 15 分。**94 failed / 4586 passed / 9 skipped / 10 errors**；证据 `var/test_runs/switch-t08-full.{log,xml}`，对照 `var/test_runs/switch-t08-vs-retire-final.txt`。与 10-27 权威基线逐项对照：**新增变红 25**，其中 20 个 FactSet 本地测试缺 `var/data_artifacts`（不进 git；主仓库复跑 21/21 通过，属环境），5 个属本变更、已在 `aa174ac` 修复（新表归属登记、`statement_import` 大写字面量、`test_order_tagging` 与 `test_intake_verification` 2 个按新行为更新）；**不再红 4**（1.1 重写的 4 个决策路径夹具）；只在基线中的 21 例即第 2 组删除的 18 个函数；新增 130 个测试全过；其余失败集合与基线相同。同期 22 项订单追溯（`test_phase_f_integration_evidence`、`test_phase_f_independent_runner`）在 `fdc56a3` 干净 worktree 28/28；首次在 `09a36d0` 复跑时发现主理人上下文的字典渲染随读取来源变化，导致回放失配，已在 `fdc56a3` 修复。 |
| 交易路径切换 T0.1 修复（2026-10-29，`switch-trade-path-and-retire-r5` 3.6） | 未重跑全量，按受影响文件对照（交易路径 27 个文件 412 通过，另 32 个读路径相关文件见 `var/test_runs/switch-t01-fix-wide.log`）。**新增**：`test_chief_context.py` 实时账本、不可用陈述、口径与币种（替换原 3 例）；`test_chief_snapshot.py` 读不到账户即阻断、同一快照（2 例）；`test_instrument_ledger.py` 已实现盈亏三例；`test_internal_state.py` 币种不相加 1 例。**改写**：`test_instrument_ledger.py` 到期期权的已实现盈亏由空改为权利金加手续费；`test_phase_d_e2e.py`、`test_chief_snapshot.py` 信息简报改为不渲染。**新增护栏**：`conftest.py::_never_reach_tws`，测试连本机 TWS 端口即失败 |
| 交易路径切换 基本面按标的取模式（2026-10-29，`switch-trade-path-and-retire-r5` 3.7） | 未重跑全量，按受影响文件对照（33 个文件 628 通过；19 失败与 T0.8 基线逐项相同）。**新增**：`test_fundamental_per_target.py` 14 例（按标的分派、事件周期只要求触发标的、事件评审优先、简报按下游依据选取、配置血缘只含本标的） |
| 交易路径切换第 6 组全量（2026-11-07，`switch-trade-path-and-retire-r5` 6.6） | 工作区 HEAD 040ea55（6.1–6.5 已提交）加未提交的 `test_macro_strategy` 修正，`./scripts/run_tests.sh -p no:randomly --continue-on-collection-errors --junitxml=var/test_runs/switch-6.6-full.xml`，1 小时 21 分。**76 failed / 4842 passed / 32 errors**；证据 `var/test_runs/switch-6.6-full.{log,xml}`，对照 `var/test_runs/switch-6.6-vs-t08.txt`（基线 `switch-t08-full-a1d798f.xml`）。首跑在收集阶段中断：`test_macro_strategy` 仍导入已删的 `agents/macro/context.py`（e584737 删模块时漏查测试），删去专测该模块的 `test_injection_and_cascade`；`test_fills_fx` 用 `from tests.…` 导入、在 `uv run pytest` 下找不到包，属 e51cddc 非美元成交那批，未处置，只登记。与基线对照**新增变红 27**，在 6.x 之前的 e51cddc 干净 worktree 上同命令复跑归因：**23 个属本批（6.4）**——订单追溯 `test_phase_f_integration_evidence` 21 个（Clerk 的 `BROKER_STATE` 按步读取被冻结进录制，回放时带着录制那次的隔离目录发布成交，被 `ShadowLedgerWriteRefused` 拒绝）与 `test_phase_f_independent_runner` 2 个（风控在主理人运行里另开绑定时取当前时钟，回放判为未冻结输入；另一层是录制在 pytest 进程里走 conftest 的风控直读替身、回放子进程走真实统一入口），已修：Clerk 券商按步读取不进录制（同执行授权，回放由当次模拟券商重新产生）、风控绑定继承外层运行的时间点、`test_phase_f_independent_runner` 标记 `governed_decision_reads`；修后相关 26 个文件 500 通过，失败集合与全量中这些文件的失败集合相比只少不多（23 个恢复）。**其余 4 个在 e51cddc 已红**：`test_phase_f_stage_one` 未登记实现依赖（`issuer_ir.yaml`、`pead/*.yaml` 等）、`test_action_vocabulary`（`flex_statement` 大写 BUY/SELL）、`test_workflow_planning`（18 对 11 标的）、`test_phase_f_business_wiring`；`test_clerk_report` 1 个在基线中不存在、在 e51cddc 已红。**不再红 22**。另：`test_risk.py::test_pre_trade_blocks_buy_in_derisk` 与 `test_phase_f_paired_business` 同跑时失败（后者遗留的录制状态泄漏），在 040ea55 与 e51cddc 上同样复现，非本批。 |
| 交易路径切换第 7 组全量（2026-11-08，`switch-trade-path-and-retire-r5` 7.1–7.5，未合入） | 分支 `feat/switch-trade-g7` 提交 a18fd3f，在独立 worktree 里以 `PYTHONPATH=<worktree>/src pytest -rfE --continue-on-collection-errors --junitxml=var/test_runs/switch-7-full.xml tests` 运行（未加 `-p no:randomly`），1 小时 13 分。**75 failed / 4870 passed / 10 errors**；证据 `var/test_runs/switch-7-full.{log,xml}`，对照 `var/test_runs/switch-7-vs-6.6.txt`。与 6.6 全量对照：**新增变红 1**，`test_dataflow_assurance::test_dependency_content_change_invalidates_the_evidence`，属 worktree 环境——worktree 的 `var` 是指向主仓库的符号链接，测试临时文件解析到仓库之外，被「指纹路径必须在仓库内」拒绝，与本批代码无关，合入后在主仓库复验。**恢复 24**：c5b905a 修好的 `test_phase_f_integration_evidence` 21 个与 `test_phase_f_independent_runner` 2 个，以及 `test_fills_fx`（worktree 下 `tests` 包可导入）。其余失败全部在 6.6 名单内。本批改写的风控用例（原 `test_pre_trade_*` 改测 `review_revision`）全部通过。 |
| 交易路径切换第 8 组全量（2026-11-10，`switch-trade-path-and-retire-r5` 8.4–8.9） | 分支 `feat/switch-trade-g8` 提交 42c1d90，独立 worktree 里以 `PYTHONPATH=<worktree>/src pytest -rfE --continue-on-collection-errors --junitxml=var/test_runs/switch-8-full.xml tests` 运行，1 小时 19 分。**35 failed / 4138 passed**；证据 `var/test_runs/switch-8-full.{log,xml}`，对照 `var/test_runs/switch-8-vs-7.txt`（基线 `switch-7-full.xml`）。**删除 826 个测试**（随第 8 组迁移期工具退役），其中 **63 个原本失败**：10-19 登记的 41 个旧失败全在其内（`test_batch_manifest` 17、`test_read_cutover` 16、`test_batch_cli` 5、`test_cutover_cli` 3，四个文件整份删除），另 `test_phase_f_scoped_intake` 18（含 10 个 error）、`test_phase_f_stage_one` 4（删去的脚本用例）。新增 44 个（`test_consumer_scan` 等 8.1 迁入的用例）全过。**新增变红 13**：4 个属本组、已在 edaa936 修复——`test_cutover` 3 个测“激活成功”的用例（激活改 fail-closed 后改为断言拒绝，释放告警用例删除，`active_scopes` 用例改为写入历史激活行），`test_phase_f_persistent_runtime` 1 个仍导入已删测试模块的 `policy`；9 个属 worktree 环境——`test_phase_f_joint_cutover` 4、`test_phase_f_scoped_routes` 1、`test_phase_f_state_stop` 2、`test_phase_f_trade_stop` 1 的子进程 `uv run` 在 worktree 新建空 venv（链接主仓库 `.venv` 后 8 passed），`test_chief_loop::test_single_real_order_submission_path` 写死主仓库路径，合入后在主仓库复验。**恢复 0**；其余 22 个失败全部在第 7 组名单内。 |
| 交易路径切换第 9 组全量（2026-11-11，`switch-trade-path-and-retire-r5` 9.2–9.3） | 分支 `feat/switch-trade-g9` 提交 2b5330e，独立 worktree（`.venv` 链接主仓库、`PYTHONPATH=<worktree>/src`）以 `pytest -rfE --continue-on-collection-errors --junitxml=var/test_runs/switch-9-full.xml tests` 运行，45 分钟。**20 failed / 3656 passed**；证据 `var/test_runs/switch-9-full.{log,xml}`，对照 `var/test_runs/switch-9-vs-8.txt`（基线 `switch-8-full.xml`）。**新增变红 0。** **恢复 2**：`test_chief_loop::test_single_real_order_submission_path`、`test_phase_f_trade_stop::test_new_process_observes_stop_and_cannot_issue_or_submit`，第 8 组时属 worktree 环境失败，本次 worktree 已链接主仓库 `.venv`。**删除 528 个测试**（随读路由与资格机制退役：17 个整份文件与混合文件中的退役用例），其中 **13 个在第 8 组全量里是失败的**：9 个属第 8 组 worktree 环境（`test_phase_f_joint_cutover` 4、`test_phase_f_scoped_routes` 1、`test_phase_f_state_stop` 2、`test_dataflow_assurance` 1 的仓库外路径、`test_phase_f_persistent_runtime` 1 曾导入已删测试模块并已在 edaa936 修复），`test_cutover` 3 个已在 edaa936 修复，另 **1 个是长期既有失败**——`test_phase_f_schedule_runtime::test_committed_result_survives_control_record_crash_without_republication`（10-28 起登记），它测的冻结 → 交接协议随 `schedule_runtime.freeze/handover` 删除，不是修好。新增 31 个测试（`test_read_scope` 9、`test_trade_route_startup` 6、`test_tool_modules_unreachable` 6 等）全过。其余 20 个失败全部在第 8 组名单内。 |
| 交易路径切换收尾全量（2026-11-12，`switch-trade-path-and-retire-r5` 10.4，本 change 权威测量） | `feat/rebuild_workflow_dataflow` 提交 3896f69（含第 9 组合入、10.2/10.3 文档与 Yahoo 取价修复），独立 detached worktree（`.venv` 链接主仓库、`PYTHONPATH=<worktree>/src`）以 `pytest -rfE --continue-on-collection-errors --junitxml=var/test_runs/switch-10-full.xml tests` 运行，73 分钟（本机 8 GB 内存、交换区 14.8/15 GB 已满，比第 9 组慢）。**21 failed / 3660 passed**；证据 `var/test_runs/switch-10-full.{log,xml}`，对照 `var/test_runs/switch-10-vs-9.txt`（基线 `switch-9-full.xml`，脚本 `var/test_runs/compare_junit.py`）。**删除 0、新增 5**（`test_runtime_close_history` 5 个，全过），**恢复 0**。**新增变红 1，归因环境**：`test_phase_f_trader_a::test_later_handoff_failure_preserves_first_receipt` 全量中 `KeyError: 'order_results'`——该测试的报价新鲜度按真实时钟（30–60 秒），全量期间进程因换页长时间停顿，报价在第二笔交接前已过期，交易提前以过期返回；自第 9 组基线以来交易路径代码未变（src 只改了 `data/runtime/market_data.py`，交易路径不调用），主仓库单独运行通过、整份 `test_phase_f_trader_a.py` 连跑 3 次 75/75 通过。其余 20 个失败与第 9 组名单逐项相同。 |

#### 2026-12-13 长期失败清理（基于 607ed73，未重跑全量）

起因：`ant-thesis-monitor` 7.2 回归时，101 个测试文件里有 33 例在新旧两个提交上都失败，多数没有登记，盖住了架构护栏新增的违规。
本次逐例归因。命令：工作树内 `PYTHONPATH=$PWD/src <主目录>/.venv/bin/python -m pytest -q -p no:randomly <文件>`，不发真实模型请求。
结果：33 例中 **30 例测试过时、已按现行规格修好并通过；3 例是真实违规**，当日随后另行修好（见下）。
复测 18 个文件（上述 14 个，加同一夹具的 4 个）：`3 failed, 272 passed, 4 warnings in 468.74s (0:07:48)`，3 个失败即下述 3 例真实违规，当时尚未修。

| 用例 | 例数 | 归因 | 处置 |
|---|---:|---|---|
| `test_phase_f_research_gate`：六角色、固定需求、损坏拦截、所选模式失败 | 12 | 重大事件路由 11-21 上线（e9d001b）后，层评审改用 `LayerVerdictEventView`、简报多一次 `ComponentBatchView` 评级，假模型不认识这两个输出格式，层评审失败并阻断下游 | 假模型补两种输出（`risk_claims` 必填，L4 没有风险命题，给空列表） |
| 同文件：`test_actual_workflow_cli_…[fundamental-routine / sector-review]` | 2 | `workflow run` 自 10-20（29c6b4d）起先做数据产品健康检查，夹具只有一篇文档，被正确拒绝 | 该用例里健康检查替换为“健康”，并断言每个任务都被检查过；另加 1 例用真实检查，确认数据缺失时阻断且不调模型 |
| `test_layer_review`（投影发布、失败不发布、单层失败） | 3 | 同上：层评审要读信息简报，替身 `_Store` 没有 `task_projection_envelopes` | 替身补该读取，返回空 |
| `test_research` | 4 | 信息分析师只读目录登记的来源（ef97835），测试仍写旧来源名 `newsletter:SemiAnalysis`；生产采集写的是 `semianalysis` | 按采集管线的写法入库。失败用例改为现行行为：抽取失败即报错、不标已读、下次重试（原断言是“失败也标已读”）。另加“引文不在原文即丢弃”“第二次不再请求模型” |
| `test_anthropic_consumer_boundaries` | 1 | 11-12 补回该来源的每周采集任务（b321b5b），11-19 看板加了中文注释；两处都不是消费 | 只放过这一个任务（限定命令、来源、数据集）和它的注释；加 1 例反向测试，确认其他写法仍判违规 |
| `test_chain_regional_consumer` | 1 | 测试用了不存在的来源 id `kr_semi_exports`，也不在测试租约清单 | 改用真实 id `kr_semiconductor_exports`，并登记到 `conftest.TEST_ONLY_PERSISTENT_SOURCES` |
| `test_evidence_ai_production_workflow` | 1 | 10-25（72186c0，用户要求）起三个观察器的读数并入链证据引擎，L1 声明了同名命题；测试仍断言“不得声明” | 改为断言每个观察器都有对应命题，且该命题的证人是四个数据来源 |
| `test_evidence_work_adoption` | 1 | 证据观察员已并入层角色（`retired_consumers.evidence_observer → layer`） | 期望消费方改为 `layer` |
| `test_layer_risk_and_events` | 1 | 引用已归档变更目录里的暂存命题文件；该命题 11-21 已写进层配置 | 改读现行配置里的同一条命题，开关开/关的断言不变 |
| `test_schedule_owner_switch` | 1 | `fundamental-material` 上线后已列入初始负责人表，测试前提“没有负责人行”不再成立 | 显式删掉该行，重建“旧授权库”的前提 |
| `test_sector_allocation` | 1 | 时间写死 2026-09-23，投影有效期 7 天，9-30 起全部过期，引用为空 | 改为相对当前时间；同文件其余用例也因此重新测到有效投影，而不是全部走缺失分支 |
| `test_trade_schedules` | 1 | 共用夹具 `phase_d_frozen_harness.freeze_config` 把行业层裁成两层，但 12-07 起 GOOG 按业务拆层，风控配置引用了被裁掉的层，加载时被正确拒绝 | 夹具同步去掉指向被裁层的拆层；未知层名必须报错仍由 `test_risk_layer_split` 覆盖 |
| `test_workflow_planning` | 1 | 写死 11 个标的，现为 19 个 | 与 `pead.yaml` 的名单逐个比对，不再写死个数 |

**33 例之外一并恢复**：同一个 `freeze_config` 问题还让 `test_approval_cli`（1 失败 + 22 错误）、`test_phase_d_e2e`（1）、`test_chief`（1）
自 12-07 起全红。它们不在那 101 个文件里，所以没被发现。**说明 33 不是全部红项**；当前全量失败数未知，以下一次全量测量为准。

**3 例真实违规，已于 12-13 修好（用户批准方案甲，改的是代码不是测试）**

| 用例 | 原因 | 修法 |
|---|---|---|
| `test_consumer_scan::test_the_live_bypass_check_now_covers_all_ten_roles`、`::test_only_trader_carries_a_provider_read_at_all` | `agents/layer/layer_review.py` 直接导入 `ats.data.sources.l1_lab_readings`（c9c3244，12-09 引入，没有登记例外） | 读数台账移到 `ats.data.products.l1_reading_ledger`，两处调用改走该入口；生产数据只读比对，新旧台账逐字相同（不含 OpenAI 收入方向一行的实际读数，该行取数会写快照，比对时两边都停用） |
| `test_architecture_guards::test_the_guard_passes_on_the_current_tree_with_the_declared_exceptions` | 上面这处、`agents/sector/report.py` 的同一导入、`agents/thesis/inputs.py` 两处 | 前两处同上；后两处由 2de8088 修好 |

修后 15 个相关文件：`327 passed`，护栏清单为空。此后这两个文件再红就是新问题。

**规格文字未同步（待定）**：`evidence/ai-production-penetration-observer`（“不得自动把该声明加入 Chain”）和
`data/anthropic-economic-index`（“首版不得注入 Chain、Sector”）仍是 10-25 之前的口径，与已上线的 72186c0 不一致。
上表 `test_evidence_ai_production_workflow` 按 72186c0 修正；规格文字要不要改，由用户定。

不采用补登记例外的做法：规格 `workflow/architecture-guards` 规定例外须与违规同批声明，不得先违规后补登记。

#### 历史权威测量

| 项 | 值 |
|---|---|
| 命令 | `uv run pytest`（全量） |
| 依赖范围 | `uv sync --all-extras` |
| 执行环境条件 | 执行环境**不设**文件删除配额；`uv` 托管 CPython 3.12.12（`.venv/pyvenv.cfg` 内 `uv = 0.9.25`） |
| 结果 | **135 failed / 1398 passed / 22 warnings（170.50s），error = 0** |
| 日期 | 2026-09-22 |

该数字已回填 `docs/ARCHITECTURE.md` §15.1，并附按簇归因（116 项同源 = 86%）。

### 2.2 受限环境测量（仅作对照，不得用作验收判据）

| 测量 | 命令与条件 | 结果 |
|---|---|---|
| 全量，仓库内 `--basetemp` | 沙箱执行环境，删除配额 50/轮 | 120 failed / 1147 passed / **266 errors**（536s） |
| 全量，不受删除配额 | `--basetemp` 同上，关闭沙箱守卫 | 81 failed / 825 passed / **648 errors**（146s） |
| 分批取证 | `scripts/run_tests_batched.py --batch-size 6`，23 批 | 133 failed / 1161 passed / **264 errors**（877s），其中环境性 12 |
| 对照：默认临时根 | 沙箱执行环境，无 `--basetemp` | 全部测试 error（`PermissionError: EEXIST`，pytest 默认临时根无法创建） |

三次受限测量的 error 都是**同一现象**：从某个测试序号起，其后所有测试在 setup 阶段失败
（不受限那次从第 906 个测试起、共 648 项，全部为 setup 中断）。**这是环境限制，不是回归**——
被中断的测试从未执行到断言。

---

## 3. 执行环境的两条限制与影响范围

1. **默认临时根不可用**。沙箱代理了文件系统操作，pytest 创建 `/…/T/pytest-of-*` 时得到
   `PermissionError: EEXIST`，整库跑会全数 error。**对策**：`--basetemp` 指向仓库内目录
   （`scripts/run_tests.sh` 已默认如此，目录为 gitignore 的 `tmp/pytest-basetemp/`）。
2. **删除配额**。pytest 运行期清理临时编号目录会累计删除量，触及配额后守卫以 `SystemExit` 打断
   fixture setup；`tests/conftest.py` 的 autouse fixture `_isolate_db(tmp_path, …)` 使每个测试都依赖
   临时目录，故障因此被**放大**为整库级失败。
   **影响范围**：配额触发点之后的全部测试，表现为 setup 阶段 error，与被测代码无关。
   **对策**：①在不受该配额约束的环境测量；②或按文件分批运行（`--batched`），每批一个独立
   pytest 进程与独立临时目录根。

> 分批取证**不能**替代全量基线：批次之间不共享进程内状态、临时目录生命周期与全局缓存，
> 跨批次的顺序依赖与资源竞争不会显现。它只用于**枚举失败**，判定回归仍以全量基线为准。

---

## 4. 归因判据（环境性 vs 业务性）

判定顺序（`ats.workflow.test_baseline` 实现了同样的规则，可直接跑
`render_summary(summarize(parse_junit_xml(...)))`）：

1. **setup/teardown 失败**（JUnit `<error>`）优先判为环境性候选；call 阶段失败（`<failure>`）
   是业务断言失败。
2. 命中已知环境签名即判环境性：`SAFE_DELETE_BULK_CONFIRM_REQUIRED`、删除配额、
   `pytest-of-` / 临时目录 `PermissionError`、`SystemExit`、只读文件系统、设备无空间。
3. 命中 `No module named X` 且 X 属于某个 extras 分组 → 环境性（依赖缺失），并报出模块与分组。
4. 其余按根因签名分簇：`no such table: <table>`（同一缺失表）、
   `unexpected keyword argument '<arg>'`（接口签名漂移）。
5. 单一环境性簇占比 ≥ 25% 时，判定为**整库级环境性中断**：给出放大机制说明与受影响范围，
   **不以逐项业务失败的形式呈现**。
6. 未匹配任何签名的失败进入 `unattributed`，必须标注数量与归因归属，不得以「其余失败」带过。

### 4.1 分批取证结果（2026-09-22，23 批）

| 簇 | 类型 | 规模 | 判据 |
|---|---|---:|---|
| `missing table: source_documents` | 业务 | 45 | 同一张缺失表；位于 `_retire_data_tables()` 的 DROP 名单 |
| `missing table: evidence_observations` | 业务 | 33 | 同上 |
| `interface signature drift: consumer` | 业务 | 9 | 调用方传入被调方不接受的关键字参数 |
| `missing table: data_sources` | 业务 | 7 | 同一张缺失表 |
| `missing table: newsletter_cursors` | 业务 | 4 | 同一张缺失表 |
| `missing table: document_candidates` | 业务 | 3 | 同一张缺失表 |
| `interface signature drift: legacy_repository` | 业务 | 3 | 接口签名漂移 |
| `missing table: document_versions` / `evidence_failures` | 业务 | 各 1 | 同一张缺失表 |
| `environmental: 守卫以 SystemExit 打断 fixture setup` | 环境 | 12 | setup 阶段 `SystemExit: 1` |
| `unattributed` | 业务 | 279 | 未匹配已知签名，逐项归因后登记（本阶段不要求清零） |

前 8 簇共 106 项 + 签名漂移 12 项即缺陷 ① 的同源失败面，与 §2.1 权威归因的
「101 项缺表 + 12 项签名漂移」方向一致（分批与全量的计数口径不同，故不完全相等）。

---

## 5. 复现方式

```bash
# 1. 装依赖并校验
./scripts/run_tests.sh --check

# 2. 全量（不受删除配额约束的环境）
uv run pytest -q --tb=no -rA --basetemp=tmp/pytest-basetemp/run --junitxml=tmp/baseline.xml

# 3. 归因摘要
uv run python -c "
from pathlib import Path
from ats.workflow.test_baseline import parse_junit_xml, summarize, render_summary
print(render_summary(summarize(parse_junit_xml(Path('tmp/baseline.xml').read_text()))))"

# 4. 受限环境：分批取证
uv run python scripts/run_tests_batched.py --batch-size 6
```

## 6. 逐例归因（13.6 用法）

`test_baseline` 给的是**簇**的摘要；13.6 要求对**每一例**给出根因与处置，因此需要逐例
对照。判定必须以**测试 id** 为单位，不能以文件为单位——同一个文件里可能既有既有失败
也有本轮新增。

```bash
# 4a. 逐例归因：按文件分组、按消息签名归并，并与已登记清单对照
uv run python scripts/attribute_test_failures.py tmp/baseline.xml \
  --registered tmp/13.6/registered-preexisting.txt

# 4b. 对「未登记」的失败，在干净基线上复跑同一批 id —— 这是判定「既有」的唯一硬证据
git worktree add /tmp/ats-base HEAD
PYTHONPATH=/tmp/ats-base/src uv run python -m pytest <同一批 id> -q --tb=no \
  --basetemp=/tmp/ats-base-tmp
git worktree remove /tmp/ats-base --force
```

**为什么必须在干净 worktree 上对照，而不是凭印象改判**：「看起来眼熟」不是判据。
本次 45 例里，若只按「印象」判，会把 16 例**用户明确裁决的停用下单**当成新回归去「修」——
而修它的正确动作是补授权（方案 A），不是改测试。

**顺序依赖与真回归的区分**：全量失败但在**隔离**运行下通过的，是顺序依赖
（`test_write_lease` 即此类），不是回归。反之隔离运行仍失败的才是真问题。

## 与 Phase A 验收的关系

Phase A（`openspec/changes/establish-workflow-contracts-and-green-baseline`）的实测基线、
失败归因与「需求场景 → 验证方式」对照表记录在 `docs/archive/PHASE_A_ACCEPTANCE.md`。本文件定义
「怎么测、怎么归因」，那份文件记录「测出来是什么」。
