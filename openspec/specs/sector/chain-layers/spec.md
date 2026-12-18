## Purpose

定义产业链「层」这个分析与风控单元的契约：一个层要同时成立于需求传导位置、截面可比性与
风险相关簇三重职责；层与 subgroup 的分工；层键更名后历史数据仍可解析的规则。

## Requirements

### Requirement: 层的三重职责

一个产业链层 SHALL 同时充当三个单元：① 需求传导链上的一个位置；② 截面排序的 cohort；
③ 风险预算与相关簇的单元。新增或调整层时，配置 SHALL 使这三者指向同一组公司；当某组公司
在 ② 上不可比但在 ③ 上同向时，它们 SHALL 归入同一层并以 subgroup 区分。

#### Scenario: 驱动因素不同的公司不得共用一个 cohort

- **WHEN** 一层内的公司由**互不相同的定价机制**决定盈利（如产能垄断型服务商与商品化周期品）
- **THEN** 系统 SHALL 把它们切分为不同的层，各自拥有独立的 `weight_cap` 与独立的景气结论
- **AND** 拆分后每层的截面 z 分 SHALL 只在该层内部计算

#### Scenario: 同向但不同产线的公司同层分组

- **WHEN** 一组公司股价由同一个周期 beta 驱动（如存储 bit 周期），但产线与工艺不同
- **THEN** 系统 SHALL 把它们归入同一层（风险簇成立）
- **AND** SHALL 以 subgroup 标注其产线归属，作为叙述与比较的分组标签

#### Scenario: 截面 z 分的作用域是层

- **WHEN** 计算某层的截面 z 分
- **THEN** 标准化 SHALL 在**整层样本**上进行，subgroup SHALL NOT 作为标准化的作用域
- **AND** subgroup 的用途 SHALL 限于分组叙述与比较；层级结论 SHALL 按 subgroup 分开讲述
- **AND** 一层是否设置 subgroup SHALL 由配置决定；未设 subgroup 的层，其标的敞口性质与定价机制
  SHALL 写在标的 `note` 中，供分析师在叙述层区分

### Requirement: AI 硬件八层结构

`ai_hardware` 的层结构 SHALL 为八层，按需求传导顺序排列：应用/Token经济、云服务、
数据中心电力与冷却、互联与网络、芯片设计、存储、代工与先进封装、半导体设备。
每层 SHALL 声明自己的 `question`、`tickers`、以及（若适用）`subgroup`、`cohort_extra`、
`structure_notes`、`witness_roster`、`claims`。

#### Scenario: 存储层与代工封装层分离

- **WHEN** 加载 `ai_hardware` 配置
- **THEN** 存储三巨头（SK 海力士 / 美光 / 三星）SHALL 位于存储层
- **AND** 台积电 SHALL 位于代工与先进封装层
- **AND** 两层 SHALL 各自拥有独立的 `weight_cap`

#### Scenario: 互联与网络自成一层

- **WHEN** 加载 `ai_hardware` 配置
- **THEN** 光互联、铜连接、衬底 SHALL 位于同一个互联与网络层，subgroup 保留原有区分
- **AND** 电力与冷却 SHALL 位于独立的一层
- **AND** 因网络/交换或光 DSP 收入而与互联层同业的芯片设计公司 SHALL 以 `cohort_extra`
  参与互联层排序，其风险归属仍留在芯片设计层

#### Scenario: 层内命题随层迁移

- **WHEN** 一条命题（claim）所描述的主体被移入新层
- **THEN** 该命题 SHALL 挂载在新层之下，其 `witness_roster` 与 `expect_from` 保持不变
- **AND** 命题的 `feeds_factor` 声明 SHALL 仍指向该层截面的结构因子

### Requirement: 命题的层归属由被判断的主体决定

一条命题 SHALL 挂在它**所判断的对象**所在的层，而不是其证人所在的层。证人声明
（`witness_roster` / `expect_from` / `witnesses`）SHALL 允许跨层，且 SHALL NOT 因层结构变动
而被重切。

#### Scenario: 主要证人在别层

- **WHEN** 一条命题的某个维度，其主要发声方在另一层（如封装产能维度的主证人是代工厂，
  而命题判断的是存储供给）
- **THEN** 该命题 SHALL 整条留在被判断主体所在的层
- **AND** 该证人 SHALL 保留在证人声明中，SHALL NOT 因不同层而被移除

#### Scenario: 拆层不重切证人表

- **WHEN** 一个层被拆分为两层
- **THEN** 原命题的证人声明 SHALL 逐字保留
- **AND** 系统 SHALL NOT 以「是否同层」为依据增删证人

### Requirement: 命题缺口必须可见

一个层 SHALL 允许没有任何命题，但该状态 SHALL 是**显式声明**的，并 SHALL 与「有命题但本期
无结论」在下游输出中区分开。当某层的标的不被任何命题声明为证人时，系统 SHALL 能报出这批
标的及其未映射观测的数量。

#### Scenario: 新层暂无命题

- **WHEN** 某层拆分后不携带任何命题
- **THEN** 配置 SHALL 显式留空该层的命题列表并记录原因与下一步
- **AND** 下游输出 SHALL 标注该层为「无命题」，SHALL NOT 表述为「证据不足」

#### Scenario: 标的未被任何命题声明

- **WHEN** 某个标的不出现在任何命题的证人声明中
- **THEN** 系统 SHALL 能列出该标的及其观测中未映射到任何维度的条数
- **AND** 该数量 SHALL 作为判断是否需要新建命题或扩充证人声明的依据

#### Scenario: 声明证人的判据

- **WHEN** 考虑把某个实体加入命题的证人声明
- **THEN** 判据 SHALL 是该实体**是否已在产出可归属的读数**
- **AND** 对取不到文档、或只能给出与既有证人重复表述的实体，SHALL NOT 声明

### Requirement: 层键更名的历史兼容

层 SHALL 支持声明 `legacy_keys`（历史层键列表）。系统在读取历史记录（命题结论、
历史周度评审）时，SHALL 把历史层键解析到声明了该键的当前层；历史记录本身 SHALL NOT 被改写。

#### Scenario: 历史层键解析到新层

- **WHEN** 存储层声明 `legacy_keys: [L5_fab]`，且历史命题结论中存在 `layer = L5_fab` 的行
- **THEN** 按存储层查询历史时 SHALL 返回这些行
- **AND** 原始记录中的层键值 SHALL 保持为 `L5_fab`

#### Scenario: 一个历史键映射到多个新层

- **WHEN** 一个历史层键被两个当前层同时声明（拆分场景）
- **THEN** 两个层查询历史时 SHALL 都能看到该键下的行
- **AND** 系统 SHALL 在展示历史对比时标注该段历史属于拆分前的合并口径

#### Scenario: 未知层键

- **WHEN** 某条历史记录的层键既不是当前层键、也未被任何层声明为 `legacy_keys`
- **THEN** 系统 SHALL 跳过该行并记录一条警告，SHALL NOT 让整次读取失败

### Requirement: 风险层限额与层结构一一对应

`sector_layer_caps` SHALL 为每一个当前层提供 `weight_cap`。加载配置时，若存在层没有对应
限额、或存在限额没有对应层，系统 SHALL 报出该不一致。

#### Scenario: 限额缺失

- **WHEN** 配置中新增了一层但未在风险限额中声明
- **THEN** 加载 SHALL 产生一条明确指出该层键的错误或警告
- **AND** 该层的截面预算 SHALL 退化为保守默认值而非无限额

### Requirement: 报告文件按当前层键产出

每周产出的层报告 SHALL 只覆盖当前存在的层。以历史层键命名的既有文件 SHALL NOT 被删除或
改写——它们是当时口径下的记录；但系统 SHALL NOT 在同一次运行中同时产出新旧层键的文件。

#### Scenario: 拆层后不再产出旧层键的文件

- **WHEN** 一个层被拆分或更名后运行周度评审
- **THEN** 产出的报告 SHALL 只使用当前层键
- **AND** 历史上以旧层键命名的文件 SHALL 保持原样

#### Scenario: 每个当前层都有报告

- **WHEN** 周度评审完成
- **THEN** 每一个产出了结论的当前层 SHALL 有对应的报告文件
- **AND** 未产出结论的层 SHALL 在跨层报告中被列为缺失，而不是静默省略

### Requirement: 单票层的截面降级

当一层的可用样本不足以计算截面 z 分时，该层 SHALL 跳过截面排序，仅产出景气与配置结论，
并在输出中显式标注「截面不适用」。

#### Scenario: 层内只有一只票

- **WHEN** 某层参与排序的样本少于两个
- **THEN** 系统 SHALL NOT 产出该层的排序 basket
- **AND** 该层的层级结论 SHALL 仍然产出，并标注截面不适用及其原因
- **AND** 该层的预算 SHALL 全额落在该唯一标的上，受单票限额约束

### Requirement: 文章类见证方必须由定时抽取产生观测
被声明为命题见证方的文章来源，其已入库文章 SHALL 由定时任务抽取为中性观测，适用于所有登记了该来源为证人的层。每篇文章的同一版本 SHALL 只抽取一次。抽取 SHALL 只读取已入库的文章版本，不得为抽取再次访问文章来源。抽取前过滤的范围 SHALL 由该来源被登记为证人的命题推导，SHALL NOT 写死某一层。每次运行的模型请求数 SHALL 有上限，超出部分留待下次运行。

#### Scenario: 新一期 SemiAnalysis 入库

- **WHEN** 一篇新的 SemiAnalysis 文章入库，且提及 SemiAnalysis 被登记为证人的命题所涉实体
- **THEN** 下一次抽取运行 SHALL 为其产生说话人为 `SEMIANALYSIS` 的观测
- **AND** 观测 SHALL 指向该文章的版本与原文位置

#### Scenario: TrendForce 文章涉及非 L5 的层

- **WHEN** 一篇 TrendForce 文章只涉及 L6 存储命题的实体或关键词
- **THEN** 该文章 SHALL 通过预抽取过滤并产生说话人为 `TRENDFORCE` 的观测
- **AND** 过滤 SHALL NOT 因为文章与 L5 无关而跳过它

#### Scenario: 同一文章再次运行

- **WHEN** 已抽取过的文章版本未变化
- **THEN** 抽取运行 SHALL 跳过该文章，不发出模型请求

#### Scenario: 与命题无关的新闻

- **WHEN** 一条 IBKR 新闻不提及 DOWJONES 被登记为证人的任何命题所涉实体，也不命中这些命题的关键词
- **THEN** 系统 SHALL 不为其调用模型，并记录为已检查、不相关

#### Scenario: 超出单次请求上限

- **WHEN** 待抽取文章所需请求数超过单次上限
- **THEN** 运行 SHALL 只处理上限内的文章，记为成功的 `partial` 并注明剩余数量

### Requirement: 风险命题按独立来源计数
产业链配置 SHALL 支持 `kind: risk` 命题，只用于整层或跨层的共同风险。风险命题的证据 SHALL 按独立来源计数：同一出版方或同一原发报道的转载 SHALL 计为一个来源。风险命题被判为"承压"或"兑现" SHALL 至少有 2 个独立来源，且其中至少 1 个为一手或权威来源（官方文件、监管或立法机构文本、公司公告、主流通讯社原发）。经营命题（common / relative）现有的独立公司说话人门槛 SHALL 不变。公司特有的风险 SHALL NOT 写成风险命题。

#### Scenario: 只有转载
- **WHEN** 5 篇报道都转载同一篇通讯社原文
- **THEN** 它们 SHALL 计为 1 个独立来源，风险命题 SHALL NOT 因此被判为"承压"

#### Scenario: 两个独立来源含一个权威来源
- **WHEN** 一份立法草案文本与一篇独立媒体报道都指向出口限制收紧
- **THEN** 出口准入风险命题 SHALL 可被判为"承压"

#### Scenario: 经营命题不受影响
- **WHEN** 一条经营命题只有 2 家公司发声
- **THEN** 其判读 SHALL 仍按既有的独立公司说话人门槛处理

### Requirement: 上市公司的证券代码与证据身份分离
命题证人上市后，其证券代码 SHALL 只用于交易直接相关的请求（行情、持仓、下单、风控、财报与监管文件、目标名单）；命题证人、证据账本、新闻、评测与结构化实体 SHALL 继续使用公司名称身份。登记表声明了证据身份的公司，按证券代码取得的文件抽出的证据 SHALL 记在该证据身份下，按证券代码查询证据 SHALL 读到同一批记录；同一经济主体 SHALL NOT 同时以两个身份出现在命题的证人计数或证据簇中。与普通词或其他主体同形的裸代码出现在他人文件中时，SHALL NOT 自动归到该公司。

#### Scenario: 公司自己的注册文件与第三方报道
- **WHEN** 按 ANT 入库的注册文件与 Sacra 的收入读数各自产生关于 Anthropic 的证据
- **THEN** 两者 SHALL 记在 `ANTHROPIC` 下
- **AND** L1 商业化命题 SHALL NOT 出现第二个叫 ANT 的证人

#### Scenario: 蚂蚁集团的报道
- **WHEN** 其他公司或媒体文件里的抽取结果以 "Ant" 指代一个主体
- **THEN** 该记录 SHALL NOT 归到 `ANTHROPIC`

#### Scenario: 改动前后的回归核对
- **WHEN** 登记 ANT 之后用同一份数据重跑 L1 三个证据观察器
- **THEN** 观察器读数与命题证据簇 SHALL 与登记之前一致，差异 SHALL 逐项列出

### Requirement: 标的可按声明比例归入多层
风控配置 SHALL 允许为一个标的声明按比例归层（各层比例为正且合计为 1），与单一层键互斥。声明比例的标的：
- 风控的层暴露 SHALL 按持仓权重乘以各层比例计入各层。
- 订单对各层的增量 SHALL 按同一比例计算，任一层越过其有效上限时按该层的规则处理。
- 单票上限、beta、相关簇与压力情景 SHALL 仍按整只标的计算。

行业配置中该标的 SHALL 在每个所属层分别出现，并注明本层只对应其业务的哪一部分。比例 SHALL 只来自配置，模型 SHALL NOT 修改。

#### Scenario: GOOG 按 30/50/20 归层
- **WHEN** 风控配置声明 GOOG 归层 L1_app 0.3、L2_cloud 0.5、L5_chip_design 0.2，GOOG 持仓占净值 17.48%
- **THEN** 风控日报 SHALL 在 L1 计入 5.24%、L2 计入 8.74%、L5 计入 3.50%
- **AND** GOOG 的单票上限检查 SHALL 仍按 17.48% 计算

#### Scenario: 买入 GOOG 时某一层越限
- **WHEN** 一笔 GOOG 买单使 L5 的暴露超过 L5 的有效上限，而 L1、L2 未越限
- **THEN** 风控 SHALL 按 L5 的层上限规则处理这笔订单，并在原因中写明是 L5 按 20% 比例计入的增量

#### Scenario: 比例配置错误
- **WHEN** 某标的的归层比例合计不为 1，或同时声明了单一层键
- **THEN** 加载 SHALL 报错并指出该标的，不得按任何一方静默处理

### Requirement: 层命题可随能力与叙事演进
层命题清单 SHALL 可以随产业演进而增加、修改或到期，变更 SHALL 由用户批准后写入配置，模型 SHALL NOT 直接修改配置。新命题涉及的领域（例如数学证明、密码学、生物制药中的模型能力）SHALL 先完成数据可得性检查（免费公开出口、历史深度、方法版本、可比组），只有存在可复核读数时才挂命题；没有读数的领域 SHALL 记录为候选，不得以空命题占位。命题提议者的触发池 SHALL 覆盖所有层的未归属观测，包括 L1。

#### Scenario: 新领域没有可复核读数
- **WHEN** 用户希望为"模型在数学证明上的能力"建 L1 命题，但可得性检查没有找到有历史深度的公开评测
- **THEN** 该领域 SHALL 记为候选并写明缺什么，SHALL NOT 写入层命题

#### Scenario: L1 的未归属观测触发提议
- **WHEN** 一批与 L1 模型公司相关、无法归入任何已声明维度的观测达到提议闸门
- **THEN** 命题提议者 SHALL 产出一张供用户审阅的命题卡片
- **AND** 卡片 SHALL NOT 进入主理人上下文或任何定时任务，直到用户批准并写入配置

### Requirement: 文章观测不得把股价变动当作命题证据
由文章抽取的观测，如果证据原文只陈述某标的的股价或市值变动（涨跌幅、创新高、收盘价等），而没有经营、产品、客户、供给或监管事实，SHALL 被排除，不进入任何命题的证据计数。排除 SHALL 由确定性规则在观测写入与读取时执行，被排除的观测 SHALL 留下排除记录。该规则 SHALL NOT 要求重新抽取已抽取过的文章版本。

#### Scenario: 股价句被排除
- **WHEN** 一条观测的证据原文为 "Anthropic soared nearly 16% Monday."
- **THEN** 该观测 SHALL 被排除，不计入 L1 任何命题的证据簇与说话人数，并记录排除原因

#### Scenario: 含经营事实的句子保留
- **WHEN** 证据原文为 "Anthropic shares rose after it disclosed $13.8 billion of remaining performance obligations"
- **THEN** 该观测 SHALL 保留，因为其中含有经营事实
