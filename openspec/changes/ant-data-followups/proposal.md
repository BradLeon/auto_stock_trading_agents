# Proposal

## Why

`ant-data-onboarding` 要归档，但有 4 项任务在现在做不成或不再做原样：两项要等 ANT 首份 10-Q（约 2027-02）才有真实输入，一项的数据源没有合规出口，一项被用户判为重要性低。把它们留在原 change 里会让它永远归不了档，直接丢掉又会让"哪些事没验过"无处可查。因此拆出来，单独记账。

## What Changes

不改任何代码与规格，只登记 4 项遗留任务及各自的触发条件：

- **SEC 通路真实验收**（原 3.1 的未做部分）：ANT 首份 10-Q 发布后，对真实新上市发行人跑一遍"发现 → 正文 → XBRL → 实际值抽取"。离线部分已在原 change 完成并记录。
- **XBRL 增加 RPO 相关标签**（原 6.1）：RPO、12 个月内确认比例、购买义务到期分布。ANT 在首份 10-Q 前没有 XBRL，现阶段这三项由招股书正文抽取提供（已有 1 期）。
- **Artificial Analysis 成本字段**（原 10.2）：该页没有合规出口，不实现。本 change 只保留结论，并在 AA 页面或接口变化时复查。
- **上市时基线表核对**（原 16.3 的未做部分）：基线表逐项标"已核对"，回填 Claude 文稿。解禁日 2026-12-15 已在原 change 记录并交给 `ant-decision-integration`，不在本项范围。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

无。现有规格已覆盖：`data/frontier-ai-capability-benchmarks` 写明来源不提供成本时成本为空、不得用 token 价格估算；`data/company-disclosure-metrics` 描述了招股书正文抽取路径。

## Impact

- 无代码、配置、定时任务变化。
- 原 change 的 `verification.md` 第 3、6、10.2、16.3 节是这 4 项的依据，归档后路径变为 `archive/` 下对应目录。
- 与 `ant-thesis-monitor`、`ant-decision-integration` 无新依赖；它们对 16.3 的依赖只涉及解禁日，已满足。
