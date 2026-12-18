# Proposal

## Why

`ant-data-onboarding` 要归档，但有 4 项任务在现在做不成或不再做原样：两项要等 ANT 首份定期报告（10-K 或 10-Q，以先到者为准，预计是 2027 年 2–3 月的 10-K）才有真实输入，一项的数据源没有合规出口，一项被用户判为重要性低。把它们留在原 change 里会让它永远归不了档，直接丢掉又会让"哪些事没验过"无处可查。因此拆出来，单独记账。

2026-12-14 补充：`l1-model-layer-coverage` 归档时，其 6.2 还有四个读数因历史不足或没有合规来源接不了，同样转到这里。

## What Changes

登记遗留任务及各自的触发条件，现在不改任何代码与规格：

- **SEC 通路真实验收**（原 3.1 的未做部分）：ANT 首份 10-K 或 10-Q 发布后，对真实新上市发行人跑一遍"发现 → 正文 → XBRL → 实际值抽取"。离线部分已在原 change 完成并记录。
- **XBRL 增加 RPO 相关标签**（原 6.1）：RPO、12 个月内确认比例、购买义务到期分布。ANT 在首份定期报告前没有财务 XBRL，现阶段这三项由招股书正文抽取提供（已有 1 期）。
- **Artificial Analysis 成本字段**（原 10.2）：该页没有合规出口，不实现。本 change 只保留结论，并在 AA 页面或接口变化时复查。
- **上市时基线表核对**（原 16.3 的未做部分）：基线表逐项标"已核对"，回填 Claude 文稿。解禁日 2026-12-15 已在原 change 记录并交给 `ant-decision-integration`，不在本项范围。
- **L1 模型层四个读数**（原 `l1-model-layer-coverage` 6.2 的未做部分）：估算花费份额（约 2027-01-26）、旗舰标价（约 2027 年 3 月初）、承诺覆盖与 RPO 积压（满 3 期，约 2027 年 5 月）到期接入；单位能力成本没有合规来源，只记录结论与复查条件。接入时会改读数器和层配置。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

无。现有规格已覆盖：`data/frontier-ai-capability-benchmarks` 写明来源不提供成本时成本为空、不得用 token 价格估算；`data/company-disclosure-metrics` 描述了招股书正文抽取路径；`evidence/ai-model-economics-observer` 已写明四个 L1 读数的口径和"历史不足不出观测"。

## Impact

- 第 1–3 组无代码、配置、定时任务变化（1.2 除外：新增 XBRL 标签）；第 4 组到期时改 L1 读数器、读数台账与 `ai_hardware.yaml`，会触发 L1 证据重判。
- 原 change 的 `verification.md` 第 3、6、10.2、16.3 节是这 4 项的依据，归档后路径变为 `archive/` 下对应目录。
- 与 `ant-thesis-monitor`、`ant-decision-integration` 无新依赖；它们对 16.3 的依赖只涉及解禁日，已满足。
