# Tasks

> **前置条件**：`feat/account-allocation-layer` 已合并至 `main` 主工作树（定时任务直接运行主工作树并写入生产库，切勿在未合并前登记调度）。
>
> 验收结果写入本 change 的 `verification.md`。

## 1. 调度与影子运行（原 account-allocation-layer 7.1–7.3）

- [ ] 1.1 （原 7.1）确认 `.env` 中已保存 `IBKR_FLEX_NAV_QUERY_ID`（`ats-daily-nlv` Flex Query ID）并手工测试一次在线拉取当日收盘 NLV；随后在 launchd 和 dispatcher 中登记每个交易日收盘后的配置计划任务，排在 Clerk 记录收盘 NLV 之后、主理人之前。验证：手动触发一次，看到每日收盘 NLV 记录、配置计划、配置日报和任务账本记录，写入 `verification.md`。
- [ ] 1.2 （原 7.2）影子运行（`mode: shadow`）至少 20 个交易日。每周核对：配置计划能按同日输入完全复现、研究回放与实盘计划逐日一致、草拟订单金额与正股持仓上限合理、风控"强制模式下将驳回"清单合理，以及 `floor.start_date: "2026-12-18"` 与 L4 独立 52 周回撤护栏各自按口径运行。验证：每周的核对记录写入 `verification.md`。
- [ ] 1.3 （原 7.3）影子期结束后，和用户逐项过验收清单，由用户本人将 `config/allocation.yaml` 的 `mode` 切换为 `enforce`。验证：政策版本库中有这条收紧记录；切换当日主理人承接关口、风控强制驳回规则、研究快照 `allocation_plan` 必需类别同时生效，写入 `verification.md`。

## 2. 集成核对与首月归因（原 account-allocation-layer 8.1–8.2）

- [ ] 2.1 （原 8.1，触发：1.3 切换至 `enforce` 后第一周）做一次端到端只读核对：配置计划 → 主理人修订 → 承接关口 → 确定性风控 → 人工审批，核对各环节引用的政策版本（`policy_version`）、计划标识（`allocation_plan_id`）和规则集版本（`ruleset_version`）是否一致。验证：核对表写入 `verification.md`。
- [ ] 2.2 （原 8.2，触发：运行满第一个完整自然月末）出具首份月度归因，分别给出配置效应、缩放效应和选股效应，并单列主理人暂缓造成的偏离。验证：归因各项之和与按持仓和价格计算的当月实际收益吻合，误差在 0.1 个百分点以内，结果写入 `verification.md`。
