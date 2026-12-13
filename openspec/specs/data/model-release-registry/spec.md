# data/model-release-registry Specification

## Purpose
登记前沿实验室旗舰模型的官方发布日期，作为领先窗口、模型发布复核点等计时的唯一起点，避免把成绩日期或抓取日期误当成发布日期。

## Requirements

### Requirement: 发布记录必须来自官方公告
每条发布记录 SHALL 包含实验室、模型标识、模型层级（通用旗舰或其他）、官方发布日期、官方公告链接与登记时间。发布日期 SHALL 取自实验室的官方公告或官方文档；没有官方来源的记录 SHALL NOT 被登记为已确认。

#### Scenario: 登记 Anthropic 新旗舰
- **WHEN** 运维者登记一个 Anthropic 通用旗舰模型，附官方公告链接与日期
- **THEN** 系统 SHALL 保存该记录为已确认，并可按实验室与日期查询

#### Scenario: 只有媒体报道
- **WHEN** 某模型的发布日期只有媒体报道、没有官方公告
- **THEN** 该记录 SHALL 保持候选状态，SHALL NOT 用于计时

### Requirement: OpenRouter 新上架型号提出发布候选
系统 SHALL 从每日保存的 OpenRouter 模型清单中找出发布候选：配置声明的实验室、在基线日期及以前的清单里没有、且尚未登记也未忽略的型号。归并 SHALL 只做机械处理（别名条目、`-latest` 条目不提候选，同一型号的批量版、免费版等变体合为一条），SHALL NOT 按型号名称推断层级。上架时间 SHALL 只作线索，SHALL NOT 被自动写成发布日期。候选 SHALL 经人工确认后才成为已确认记录。系统 SHALL 提供查看、确认、忽略和手工添加操作。

#### Scenario: 清单出现新型号
- **WHEN** 基线日期之后的清单出现某实验室的一个新型号
- **THEN** 系统 SHALL 生成一条发布候选并等待人工确认
- **AND** 确认前 SHALL NOT 启动任何计时

#### Scenario: 同一型号多个变体
- **WHEN** 同一型号的普通版和批量版同时上架
- **THEN** 系统 SHALL 只生成一条候选，并列出各变体

#### Scenario: 清单没有收录的发布
- **WHEN** 某实验室发布了一个不在清单里的模型
- **THEN** 运维者 SHALL 能手工添加记录，且已确认记录同样受官方链接要求约束

#### Scenario: 忽略候选
- **WHEN** 运维者忽略一条候选
- **THEN** 该型号 SHALL 不再作为候选出现，忽略记录 SHALL 含时间与理由（如给出）

#### Scenario: 没有基线清单
- **WHEN** 存储里没有基线日期及以前的清单
- **THEN** 系统 SHALL 报告无法判断新型号并说明原因，SHALL NOT 把全部在架型号列为候选

### Requirement: 待确认候选在每日日报中可见
有待确认候选时，每日数据采集日报 SHALL 列出数量与型号，并给出查看命令。读取候选失败时日报 SHALL 说明读取失败，SHALL NOT 省略该信息或阻止日报发出。

#### Scenario: 有待确认候选
- **WHEN** 日报生成时有两条待确认候选
- **THEN** 日报 SHALL 写明两条及其型号

### Requirement: 发布记录可按时点回放
下游 SHALL 能查询"截至某日已确认的发布记录"。更正发布日期 SHALL 保留更正前的值与更正原因，按更正前时点回放时 SHALL 返回当时的值。

#### Scenario: 更正发布日期
- **WHEN** 某记录的发布日期由 01-24 更正为 01-22
- **THEN** 按 01-23 回放 SHALL 返回 01-24 的旧值
- **AND** 当前查询 SHALL 返回 01-22 并带更正原因
