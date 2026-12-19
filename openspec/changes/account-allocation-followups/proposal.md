# Proposal

## Why

`account-allocation-layer` 的第 1–6 组全部 19 项开发与验收任务（方案 1A 变种：每日收盘 NLV 序列、配置政策与治理、纯函数与研究回放、配置引擎与日报、风控双口径与 L4 52 周回撤护栏、研究快照与主理人承接关口）均已实现并通过完整测试与审阅，可合并入主干并归档。

余下的第 7 组（7.1–7.3：定时调度登记、≥ 20 个交易日影子运行与每周核对、用户本人切换强制模式）和第 8 组（8.1–8.2：强制模式首周端到端核对、首个月末月度归因）均属于**主干合并后的生产调度、影子期观察与上线验收**，受时间窗口（≥ 20 交易日、首月末）和"不得在合并前登记生产定时任务"的约束，无法在开发分支内完成。为了避免阻塞原 change 归档，又不丢失后续运维与验收账本，将其拆出为独立 follow-ups change。

## What Changes

登记主干合并后按时间窗口依次推进的 5 项运维与验收任务，本提案阶段不修改代码与主规格：

- **生产定时调度登记与 Flex 在线拉取确认**（原 7.1）：确认 `.env` 中 `IBKR_FLEX_NAV_QUERY_ID` 已保存并能在线拉取当日 NAV，随后在 launchd 与 dispatcher 中登记每日收盘后的 Clerk NLV 记录与配置计划生成任务（排在 Clerk 收盘 NLV 之后、主理人之前）。
- **影子期运行与每周核对**（原 7.2）：在 `mode: shadow` 下连续运行至少 20 个交易日，每周核对计划可复现性、回放与实盘一致性、草拟订单合理性及"假想驳回"清单。
- **切换强制模式**（原 7.3）：影子期验收通过后，由用户本人将 `config/allocation.yaml` 切换为 `mode: enforce` 并确认收紧记录及三处强制生效项（承接关口、风控驳回、研究快照必需类别）。
- **强制模式首周端到端核对**（原 8.1）：对"配置计划 → 主理人修订 → 承接关口 → 确定性风控 → 人工审批"全链路做一次只读一致性核对。
- **首份月度收益归因**（原 8.2）：第一个月末调用 `src/ats/allocation/attribution.py` 出具首份月度归因（配置效应、缩放效应、选股效应，单列暂缓偏离），并与持仓收益核对误差 ≤ 0.1 个百分点。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

无。相关主规格已在 `2026-12-19-account-allocation-layer` 归档时同步至：
- `openspec/specs/portfolio/account-allocation/spec.md`
- `openspec/specs/portfolio/allocation-policy-governance/spec.md`
- `openspec/specs/decision/research-snapshot/spec.md`
- `openspec/specs/risk/deterministic-review/spec.md`

## Impact

- 1.1 执行时将改动 launchd plist 与 dispatcher 调度配置（并在 `.env` 中补充 `IBKR_FLEX_NAV_QUERY_ID`，不入库）。
- 1.3 执行时由用户本人将 `config/allocation.yaml` 的 `mode` 从 `shadow` 切为 `enforce`（属于收紧操作，立即生效并写入政策版本库）。
- 原 change 的完整开发验证记录与方案 1A 回放/实盘/主理人验收见归档目录 `openspec/changes/archive/2026-12-19-account-allocation-layer/verification.md`。
