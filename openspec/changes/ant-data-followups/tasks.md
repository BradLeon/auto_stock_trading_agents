# Tasks

## 1. ANT 首份 10-Q 后的真实验收（原 ant-data-onboarding 3.1、6.1）

触发条件：ANT 首份 10-Q 发布（预计 2027-02）。

- [ ] 1.1 对 ANT 真实跑一遍 SEC 发现 → 正文入库 → XBRL/companyfacts → 实际值抽取（先报请求数，经用户确认后执行）。验证：每一步都有产出，记录写入本 change 的 `verification.md`；失败步骤逐项说明原因。
- [ ] 1.2 `XBRL_CONCEPTS` 增加 RPO、RPO 中 12 个月内确认的比例、购买义务及到期分布的标签，并用 ANT 首份 10-Q 回放。验证：新增解析测试；回放结果与 10-Q 原文一致；与第 7 组招股书抽取的同口径读数（09-30 RPO 138 亿美元）衔接，差异逐项说明。

## 2. 结论记录与复查（原 10.2）

- [ ] 2.1 在本 change 的 `verification.md` 记录：AA 页面没有合规的每任务成本出口，不实现；非 AA 来源的成本已随成绩保存（见原 change 10.2 节）。验证：记录写入；复查触发条件为 AA 公布官方接口或页面直接提供成本字段。

## 3. 基线表核对（原 16.3 的未做部分，用户驱动，无期限）

- [ ] 3.1 与用户逐项核对 Claude 文稿的上市时基线表（首版 S-1 + 424B4），回填文稿。验证：基线表每项标为"已核对"，结果写入本 change 的 `verification.md`。解禁日不在本项内（已记录为 2026-12-15）。

## 4. L1 模型层读数余项（原 l1-model-layer-coverage 6.2 的未做部分）

这四项现在都在 L1 读数台账里列为"历史不足"或"未覆盖"，不出方向观测。规格沿用 `evidence/ai-model-economics-observer`，接入时不改规格；每项接入时同步改 `l1_reading_ledger.reading_ledger` 对应行与 `ai_hardware.yaml` 的维度声明，并按周/按期连续取数（不得取"最后 N 个点"）。层配置变化会让 L1 证据重判，接入前先报请求数。

- [ ] 4.1 估算花费份额（触发：价格满 60 天，约 2027-01-26，且有连续 8 个完整估算周）：接入读数器，与 token 份额并列；先把 `scripts/ant_indicator_check.py` 2a.d(3b) 读的字段 `share` 改为 `estimated_spend_share`（现在恒为"未覆盖"）。验证：有"出观测、历史不足"测试；读数与 `scripts/ant_indicator_check.py` 的 2a.d(3b) 一致。
- [ ] 4.2 旗舰模型标价（触发：同上，约 2027-01-26）：启用 `flagship_price_trend` 维度与 OPENROUTER 证人。验证：有"出观测、历史不足、未覆盖"测试；读数与核对脚本 2b.c 一致。
- [ ] 4.3 承诺覆盖与 RPO 积压（触发：承诺付款与 RPO 各满 3 期同期可比，最早约 2027 年中；现有同期可比 1 期）：启用 `commitment_coverage` 与 `contracted_demand_backlog`。依赖 1.2 的 XBRL 标签。验证：有"出观测、历史不足"测试；读数与核对脚本 1b.b 一致。
- [ ] 4.4 单位能力成本（触发：出现合规的每任务成本来源，复查条件同 2.1）：启用 `cost_per_capability`。验证：来源条款与历史深度写入 `verification.md`；没有来源就保持"未覆盖"。
