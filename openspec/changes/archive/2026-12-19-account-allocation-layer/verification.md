# Verification — `account-allocation-layer`

- **Branch**: `feat/account-allocation-layer` (branched from `main` @ `4c3be307`)
- **Final Spec Rules Verified (Scheme 1A, 2026-12-19)**:
  - **Dual-Ceiling Model**: Market Value / Capital Occupancy (`30% Core / 20% Defensive / 50% Satellite`, does NOT restrict options/leverage) + Signed Economic Exposure (`Defensive 20% / 1× forbidden leverage`, `Core QQQ 90%×λ_C / 3×`, `Satellite 100%×λ_S / 2×`, `Account Total ≤ 200%`).
  - **Scheme 1A Dynamic 52w Median Vol + 30% Floor + Start Anchor**:
    - Per-sleeve `target_mode = rolling_median_52w`: `λ_v,C = min(1, σ_med,C / σ_C)`、`λ_v,S = min(1, σ_med,S / σ_S)`（`σ_med,k` 为各层自身过去 252 个交易日 20 日年化波动中位数；保留 `static` 12% 模式作基线复现兼容）。
    - Shared account 30% closing NLV drawdown floor (`floor.ratio = 0.70, m = 5`, binds `16.7% → 30%`) with strategy anchor `floor.start_date = 2026-12-18`（未满 52 周用 `[start_date, today]` 最大 NLV，满 52 周自动滚动 52 周，防止启动即触发 CPPI 底部锁仓）；风控既有 L4 15% 护栏保持完整 52 周不受 `start_date` 截断。
  - **All 4 Option Types + Call Spread Coverage**:
    - Signed Economic Exposure: `Buy Call (+)`、`Sell Put (+)`、`Sell Call (−)`、`Buy Put (−)`；同层净敞口代数相加。
    - MV / Capital Occupancy: `Buy Call / Buy Put` = 正权利金市值；`Sell Put` = `strike × |qty| × mult × fx × P(ITM)` (`N(-d2)` via `options_math.itm_probability`, fallback `|delta|`)；`Covered Call` 及牛市/对角看涨价差覆盖的空头 Call = `0`（支持部分备兑拆分）；`Naked Call` = `max(strike, S) × naked_shares × fx × P(ITM)`；收盘后/周末 TWS 无 greeks 时自动走与 `risk/assess.py` 同款的 BSM 反推 IV/delta 兜底，无报价/无法反推仍严格 fail-closed。
  - **Risk Synchronization**: `config/risk.yaml` `limits.max_gross_leverage` `1.5` → `2.0`，`cash_floor_pct` 维持 `-0.50`；风控独立重算双口径与分层杠杆率上限，从不读取 `allocation_plan` 投影。

---

## 1. IBKR Flex 字段核对与实盘 52 周样本核验（Task 1.1 / 1.2）

### 1.1 实盘 IBKR Flex XML 实测字段对照表（已用 `var/data/ats-daily-nlv.xml` 实测验证）

样本文件：`var/data/ats-daily-nlv.xml`（2,015,650 字节，`261` 个按日细分 `<FlexStatement>`，`var/` 已 gitignore 不入库）。

| 内部字段（`daily_nlv` 表） | 实测 IBKR Flex XML 元素与属性 | 实测观测结果 | 说明 |
|---|---|---|---|
| `trade_date` | `EquitySummaryByReportDateInBase.@reportDate` (`YYYYMMDD`) | 共 **262** 个唯一日期（`2025-12-18` → `2026-12-18`），**0 个缺失工作日** | 归一化为 `YYYY-MM-DD`；重复 `reportDate`（522 条）的 `total` 差异数为 **0** |
| `account_id` | `EquitySummaryByReportDateInBase.@accountId` | `U13198981` | 账户隔离主键 |
| `nlv` | `EquitySummaryByReportDateInBase.@total` | 每日基础货币（USD）收盘净值 | 严格取正数；缺失交易日显式写 `status='missing'`，绝不沿用前日 |
| `cash_flow_usd` | `CashTransaction[@type="Deposits/Withdrawals"].@amount × @fxRateToBase`（兜底：`ChangeInNAV.@depositsWithdrawals`） | 187 条唯一 `transactionID`，精确捕获 2 笔出入金：`2026-02-24` (`-$1,000.00`)、`2026-07-14` (`+$25,000.00`) | 仅用于日报注明，**不剔除**回撤计算 |
| `source` | `flex_xml`（手工 CSV 为 `statement_csv`） | 临时库重复导入验证：第 1 次 `inserted=262`，第 2 次 `inserted=0, skipped=262` | `ON CONFLICT(account_id, trade_date)` 幂等 |

### 1.2 实盘关键检查点核对与正式回填结果（已完成 `var/ats.sqlite` 回填）

执行命令：
```bash
uv run ats allocation import-nlv --file var/data/ats-daily-nlv.xml
```
- **第 1 次导入**：`source=flex_xml, total_rows=262, inserted=262, updated=0, skipped=0`（`2025-12-18` → `2026-12-18`）。
- **第 2 次幂等复跑**：`source=flex_xml, total_rows=262, inserted=0, updated=0, skipped=262` ✅。

| 检查点 | 实测收盘 NLV（USD） | 备注 |
|---|---|---|
| 起始日 `2025-12-18` | `$202,609.83` | 覆盖 2025-12 至今完整 52 周（262 个工作日，无断档） |
| `2026-06-02`（入金前全年高点） | `$251,005.57` | 确认为 `2026-07-14`（`+$25,000` 入金）之前的最高收盘 NLV |
| **`2026-10-06`（不剔除出入金 52 周真实高点）** | **`$269,440.36`** | 按 12-09 口径（不剔除出入金），当前 52 周高点为 `2026-10-06` |
| `2026-12-08` | `$200,472.03` | 与已知点 ~$199,546 / 性能快照 `$200,208.38` 吻合（收市按官方结算价） |
| 最新收盘日 `2026-12-18` | `$218,970.93` | 相对 52 周高点 `$269,440.36` 当前回撤 **`-18.73%`** |

- **在线自动拉取配置提醒**：当前磁盘 `/Users/liuchao/Code/trading/auto_stock_trading_agents/.env` 尚未保存 `IBKR_FLEX_NAV_QUERY_ID`，后续请确认已保存以便 Clerk 每日自动同步。

---

## 2. 研究回放对照结果（Task 3.2，正式口径 `lag=1` 次日收盘成交 + 单边 5bps 成本）

运行命令：`.venv/bin/python -m ats.runtime.cli allocation replay --output var/allocation_replay_formal.json`
区间：`2004-11-19` → `2026-12-08`（5,546 个交易日），数据来源 `var/review/annual-2026/{long,stocks,extra,defensive}.csv`，参数写死无寻优。

| 指标 | **方案 1A（4 股 `TSM/NVDA/MU/GOOG`，动态 52 周中位数 + 30% 地板）** | 初版静态 12% + 20% 地板（4 股分仓） | 12-09 基线单 `λ`（5 股 `formal_run.txt` 复现） | 纯 30/20/50 无控制（4 股对照） |
|---|---:|---:|---:|---:|
| 年化收益 CAGR | **19.7%** *(零成本 lag=0 为 20.8%)* | 13.6% | **14.4%** ✅ | 21.4% |
| 最大回撤 MaxDD | **-32.8%** *(零成本 lag=0 为 -30.9%)* | -21.3% | **-21.8%** ✅ | **-56.8%** |
| 夏普比率 Sharpe | **0.97** *(零成本 lag=0 为 0.99)* | 0.97 | 0.98 | 0.86 |
| 最长水下月数 | **24 个月** | 24 个月 | 22 个月 | 38 个月 |
| 平均股票市值仓位 | **67.5%** | 49.5% | **51.1%** ✅ | 80.3% |
| 平均缩放系数 `λ_C / λ_S` | **`0.839 / 0.851`** | `0.798 / 0.504` | `0.635 / 0.635` | `1.000 / 1.000` |
| 年均调整次数（结构 + 执行） | **17.9 次/年**（11.5 + 6.4） | 21.3 次/年（16.4 + 4.9） | **14.5 次/年**（1.8 + 12.7）✅ | 7.6 次/年 |

产物文件：`var/allocation_replay_formal.json`。

---

## 3. L4 当前回撤口径历史回放（Task 5.1）

对 `var/ats.sqlite` `performance` 表（只读）回放 2026-11-01 至 2026-12-08，已知高点为 `2026-08-13` 的 `$257,499.23`（阈值 `-15.0%`）：

| 日期 | NLV ($) | 当前回撤 | 窗口历史最深回撤 | 旧口径（历史最深） | 新口径（当前回撤） |
|---|---|---|---|---|---|
| 2026-11-03 | 236,619.93 | -8.11% | -18.78% | BREACH (EMERGENCY) | **OK（解除）** |
| 2026-11-04 | 229,877.32 | -10.73% | -18.78% | BREACH (EMERGENCY) | **OK（解除）** |
| 2026-11-05 | 199,109.74 | -22.68% | -22.68% | BREACH (EMERGENCY) | BREACH (EMERGENCY) |
| 2026-11-06 | 211,894.42 | -17.71% | -22.68% | BREACH (EMERGENCY) | BREACH (EMERGENCY) |
| 2026-11-09 | 222,658.02 | -13.53% | -22.68% | BREACH (EMERGENCY) | **OK（解除）** |
| 2026-11-11 | 230,027.72 | -10.67% | -22.68% | BREACH (EMERGENCY) | **OK（解除）** |
| 2026-11-12 | 232,274.50 | -9.80% | -22.68% | BREACH (EMERGENCY) | **OK（解除）** |
| 2026-11-13 | 220,490.16 | -14.37% | -22.68% | BREACH (EMERGENCY) | **OK（解除）** |
| 2026-11-16 ~ 12-01 | 183,320.39 ~ 214,919.51 | -28.81% ~ -16.54% | -22.68% ~ -28.81% | BREACH (EMERGENCY) | BREACH (EMERGENCY) |
| 2026-12-03 | 221,538.12 | -13.97% | -28.81% | BREACH (EMERGENCY) | **OK（解除）** |
| 2026-12-07 ~ 12-08 | 200,208.38 ~ 200,262.79 | -22.25% ~ -22.23% | -28.81% | BREACH (EMERGENCY) | BREACH (EMERGENCY) |

**结论**：旧口径在 7 个已修复回 -15% 以内的交易日被永久锁死在 `EMERGENCY`；新口径在修复日正确解除，在回撤重新跌破 -15% 时重新进入 `EMERGENCY`。

---

## 4. 三层再平衡状态矩阵回放（Task 5.3）

样例组合（`tests/test_risk_allocation.py::test_three_layer_rebalance_replay_across_normal_repair_emergency`）：

| 风控状态 | `sat_sell` (GOOG 卖出) | `core_buy` (QQQ 买入) | `ief_buy` (IEF 买入) | `gld_buy` (GLD 买入) |
|---|---|---|---|---|
| `NORMAL` | `approved(ok)` | `approved(ok)` | `approved(ok)` | `approved(ok)` |
| `REPAIR_ONLY` | `approved(ok)` | `rejected(state_blocks_increase)` | `rejected(state_blocks_increase)` | `rejected(state_blocks_increase)` |
| `EMERGENCY` | `approved(ok)` | `rejected(state_blocks_increase)` | `rejected(state_blocks_increase)` | `rejected(state_blocks_increase)` |

**结论**：在 `REPAIR_ONLY` 与 `EMERGENCY` 状态下，买入腿被现有"不得恶化"规则驳回，卫星卖出腿在全部三种状态下均获放行；确认配置引擎在降险模式下"先卖后买"（暂缓买入腿、仅给出卖出腿）的拆分设计充分且必要。

---

## 5. 实盘只读配置日报试跑记录（Task 4.2，用户已确认 ✅）

- **试跑发现并已当场修复的 3 处实盘边界问题**：
  1. **收盘后 TWS 期权 greeks 缺失**：接入与 `risk/assess.py` 同款的 `options_math._implied_vol` + `greeks` + `itm_probability` BSM 反推兜底（仍对无报价/无法反推的卖出期权 fail-closed）。
  2. **垂直看涨价差（Bull Call Spread）覆盖**：`QQQ +1 620C / -1 720C (20270917)` 等同标的低行权价多腿 Call 自动覆盖高行权价空腿 Call（`MV=0`，带符号真实敞口仍按净 delta 扣减）。
  3. **草拟卖出订单严格封顶于实持正股股数**：不再对纯期权标的（`QQQ`/`SKHY`/`WMT`）或超过实持正股股数的标的生成裸卖空正股命令，余下期权减仓额以「（期权人工处理）」明示。
- **方案 1A 实盘读数（2026-12-18 收盘 NLV `$218,971` + 实时 TWS 23 笔持仓，起始锚定 `2026-12-18`）**：
  - 分仓动态波动：核心 QQQ 20 日年化 `44.3%` vs 过去 52 周中位数 `18.9%` → `λ_v,C = 0.43`；卫星 20 日年化 `83.5%` vs 过去 52 周中位数 `31.6%` → `λ_v,S = 0.38`。
  - 账户地板（起始锚定 `2026-12-18`）：回撤 `0.0%`、地板 `$153,280`、缓冲 `30.0%` → `λ_f = 1.00`（不再出现启动即底部锁仓）。
  - 双口径对比：核心 QQQ 市值 `15.0%` vs 目标 `12.8%`（敞口 `+68.8%` vs 上限 `38.4%`）；卫星市值 `84.0%` vs 目标 `18.9%`（敞口 `+90.0%` vs 上限 `37.8%`）；股票市值合计 `99.0%` vs 上限 `31.7%`；账户总真实敞口 `158.8%` vs 上限 `96.2%`。

---

## 6. 主理人合成快照真实 LLM 试跑验证（Task 6.3，已完成 ✅）

- **请求数**：1 次 Chief 真实 LLM 调用（隔离临时库运行，零生产库写入、零下单、零推送）。
- **合成场景**：净值 `$250,000`，强制模式配置计划 `alloc-plan-2026-12-18-a6adf1fb67` 要求 `core -0.5% ($-1,248)`（目标 `21.5%`）、`satellite -14.2% ($-35,414)`（目标 `35.8%`）；同时刻意注入 **技术面 `QQQ` 评分 1/7、建议敞口 0.50（减半）**，卫星 `NVDA` 评分 2/7、`TSM` 评分 6/7。
- **实测输出与验收核对**：
  1. `allocation_plan_id = "alloc-plan-2026-12-18-a6adf1fb67"`、`allocation_response.response = "accept"`，通过确定性风控前承接关口（`ACCEPTANCE GATE MISSING: []`）✅；
  2. **核心层未受 QQQ 技术读数误导（D9）**：Chief 仅按配置计划减 `QQQ -$1,248` 至目标权重 `21.5%`，明确说明「技术 1/7 偏弱但仅作背景，不据此额外压核心层」，未按技术面 0.50 减半 ✅；
  3. **卫星内部自主择优**：保留强势 `TSM`（6/7），将全部卫星减仓额 `-$35,414` 集中落在弱势 `NVDA`（2/7），并自动拆为 `$25,000 + $10,414` 遵守单笔 `$25k` 上限 ✅。

---

## 7. 自动化测试与架构守卫结果

执行命令：
```bash
.venv/bin/pytest \
  tests/test_daily_nlv.py \
  tests/test_allocation_policy.py \
  tests/test_allocation_rules.py \
  tests/test_allocation_engine.py \
  tests/test_risk_allocation.py \
  tests/test_allocation_decision_gate.py \
  tests/test_layer_mapping_and_budget.py \
  tests/test_clerk_orchestration.py \
  tests/test_flex_statement.py \
  tests/test_risk_daily.py \
  tests/test_risk_event_windows.py \
  tests/test_decision_risk_review.py \
  tests/test_architecture_guards.py \
  tests/test_read_scope.py -q
```

- **结果**：**127 passed, 0 failed**（54.79s）。
- **关键架构守卫**：
  - `test_architecture_guard_allocation_module_has_no_order_submission_path`：确认 `src/ats/allocation/` 零下单入口、不导入券商执行模块 ✅
  - `test_architecture_guard_risk_never_reads_allocation_plan` + `test_guard_risk_officer_has_zero_cross_role_reads`：确认风控零读取 `allocation_plan` 投影 ✅
  - `test_the_guard_passes_on_the_current_tree_with_the_declared_exceptions` + `test_read_scope.py`：全树数据流与读作用域守卫通过 ✅

---

## 8. 尚未完成的实盘/运维项（合入后按 `tasks.md` 推进）

- **Task 7.1 – 8.2**：代码合入后再登记 launchd/dispatcher 每日调度、开展至少 20 个交易日影子运行与每周核对、由用户本人切到强制模式，以及首周端到端核对与首月归因报告。
- **第 1–6 组全部 19 项开发与验收任务（1.1–1.4, 2.1–2.3, 3.1–3.2, 4.1–4.4, 5.1–5.4, 6.1–6.3）已全部完成并勾选 `[x]`。**
- **2026-12-19 归档说明**：第 7 组（7.1–7.3 调度与影子运行）和第 8 组（8.1–8.2 强制模式集成核对与首月归因）为合并后运维与影子期观察任务，已按用户要求拆出为独立 follow-ups change `account-allocation-followups`（分支 `feat/account-allocation-followups`）；4 份 delta specs 已同步至 `openspec/specs/`，本 change 归档至 `openspec/changes/archive/2026-12-19-account-allocation-layer/`。
