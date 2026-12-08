# L1 命题草案（2026-12-08，用户当日"按草案确认"）

L1 要回答三件事（用户 12-08 认可）：
1. 基座模型这一层整体是在扩张还是见顶；
2. Anthropic、OpenAI、Google 三家谁在相对走强；
3. 这门生意的单位经济在改善还是恶化。

下表是命题与三问的对应关系。"现有"的命题保留，"改"和"新"的待确认。

| # | 命题 | 回答 | 状态 |
|---|---|---|---|
| ① | AI 生产化与应用扩散 | 问 1 | 现有，不改 |
| ② | 前沿模型公司商业化 | 问 1 | **改**：加公司披露序列、加合同积压维度 |
| ③ | 原始能力前沿 | 问 1 | 现有，不改 |
| ④ | 前沿模型公司的相对竞争力 | 问 2 | **新**，截面（relative）命题 |
| ⑤ | 模型层单位经济 | 问 3 | **新**，共同命题 |

缺数据的维度一律写进命题、标"暂缺"，观察器在取到数据前不产出读数（缺口不是持平）。

---

## ② 前沿模型公司商业化（改）

**命题**：前沿模型公司正在把持续增长的使用转化为规模化、可持续的收入。

| 维度 | 说明 | 预期发声 | 数据 |
|---|---|---|---|
| `frontier_revenue_scale_trend`（现有） | 收入与年化运行率的趋势。**公司披露、第三方估算、媒体披露分成独立序列**，各自判趋势，不拼接 | ANTHROPIC、OPENAI | Anthropic 公司披露季度收入 11 期（有）；Sacra / TickerTrends（有）；OpenAI 只有第三方 |
| `contracted_demand_backlog`（新） | 已签约、未确认的收入：RPO、12 个月内确认占比 | ANTHROPIC、GOOG | Anthropic RPO 2 期（历史不足，暂不出读数）；**Google Cloud 积压订单：暂缺**（10-Q 有，待采） |
| `routed_token_usage`（现有） | OpenRouter 路由用量，只是路由用量，不是收入 | OPENROUTER | 有 |

**证伪条件**
- 任一家的同口径收入序列出现下修，或连续两期环比下降
- 合同积压连续两期下降，同时收入增速放缓
- 路由用量持续收缩，同时收入口径放缓

**证人**：ANTHROPIC（incumbent，公司披露）、OPENAI（incumbent）、GOOG（competitor，Cloud 积压，暂缺）、OPENROUTER（customer）

---

## ④ 前沿模型公司的相对竞争力（新，relative）

**命题**：Anthropic、OpenAI、Google 三家在企业采用、开发者使用、能力领先和收入增长上的相对位置，以及谁在走强。

- 实体：ANTHROPIC（对应 ANT）、OPENAI（未上市，只作比较对象）、GOOG（Google 的模型业务）
- xAI、DeepSeek 的读数在报告里作为背景出现，不进实体、不排名
- 四个维度都是 `direct: true`（每家的读数只落在自己那一行）

| 维度 | 说明 | 数据 |
|---|---|---|
| `enterprise_paid_adoption_share` | 企业**实际付费**的厂商份额：Ramp 按厂商的付费采用率，以及 token 花费份额。只覆盖 Ramp 网络里的美国企业 | 有（10 月采用率 Anthropic 44.8% / OpenAI 40.6%；11 月 token 花费份额 58.7% / 37.2% / Google 1.4%） |
| `developer_routing_share` | 开发者路由份额：OpenRouter 按厂商的 token 份额、估算花费份额，按 4 周均值看方向。分母会被低价模型放大，两个份额并列看 | 有 |
| `capability_leadership` | 能力领先：各家旗舰在可比评测上领先的项数、仍开着的领先窗口、AA 智能指数里各家最佳模型的名次。评测是代理指标，不是综合智能排名 | 有（前沿评测矩阵、AA、发布登记） |
| `revenue_growth_direction` | 收入增长**方向**，三家口径不同，只比方向、不比数值 | Anthropic：公司披露（有）；OpenAI：第三方估算（有）；Google：**Gemini 纯经营数据暂缺**，先用 Google Cloud 收入增速作代理（暂缺，待采），并标注"代理" |

**Google 的数据，按优先级**（用户 12-08 要求）
1. **纯 Gemini 经营数据（暂缺）**：Gemini 应用月活、每月处理 token 量、Gemini 企业版 / API 客户数。来源是 Alphabet 每季财报新闻稿（8-K 附件 99.1）和电话会，要先核实近四季是否都有可比披露。
2. **与大模型推理相关的云服务（暂缺）**：Google Cloud 收入、营业利润、积压订单，来自 10-Q 分部数据。
3. **对现有业务的赋能（暂缺，定性）**：AI Overviews / AI Mode 用户数与变现、搜索收入增速、Pixel 等硬件上的 Gemini 功能。电话会以定性表述为主，作为证据行记录，不量化。

**证伪条件**（什么情况下排名要翻转，或不给结论）
- 某家在两个及以上维度同时连续两期下滑（份额下降、领先窗口关闭）→ 它的相对位置下调
- 企业口径（Ramp）与开发者口径（OpenRouter）方向相反时，不在采用维度上给出领先结论，两者并列
- 能力领先来自单一评测，或来自自报结果 → 不算领先

**证人**：RAMP_AI_INDEX（customer）、OPENROUTER（customer）、FRONTIER_BENCHMARKS（regulator）、ANTHROPIC（incumbent，自报）、OPENAI（competitor，第三方口径）、GOOG（competitor）

---

## ⑤ 模型层单位经济（新，common）

**命题**：基座模型的单位经济在改善：同等能力的服务成本下降得比售价快，算力投入转化为收入的效率在提高。

| 维度 | 说明 | 数据 |
|---|---|---|
| `flagship_price_trend` | 各家旗舰模型的 API 售价（输入 / 输出，同代可比）走势。降价本身不是坏事，要和成本对照看 | OpenRouter 日度价格（有，11-27 起，历史不足 60 天前不出读数） |
| `cost_per_capability` | 达到同等能力的成本：AA 单任务成本、跑完一次智能指数的成本 | AA（有，11-27 起，同上） |
| `compute_input_cost` | 算力投入成本：H100、B200 等 GPU 周度挂牌租价 | 有（2025-12 起） |
| `lab_margin_proxy` | 毛利代理（营业成本 ÷ 收入）、算力费用率（算力费用 ÷ 收入）。是代理，不是公司披露的毛利 | Anthropic 季度 10 期（有）；**OpenAI 暂缺**（只有零星报道，未采）；**Google 暂缺**（Gemini 不单独披露，Cloud 营业利润率作代理，待采） |
| `commitment_coverage` | 算力承诺付款与合同积压的覆盖关系（RPO ÷ 承诺付款） | Anthropic 1 期（历史不足，暂不出读数） |

**证伪条件**
- 毛利代理连续两季下降，同时算力费用率上升
- 旗舰售价降幅连续两期快于单位能力成本降幅（降价在吃毛利）
- GPU 租价上涨，同时旗舰售价下降（成本与售价的剪刀差在收窄）

**证人**：ANTHROPIC（incumbent，公司披露）、OPENROUTER（customer，售价）、ARTIFICIAL_ANALYSIS（regulator，单任务成本）、GPU_RENTAL_INDEX（supplier，租价）。证人实体名是暂定的，实施时与观察器的说话人对齐。

---

## 实施时要一起做的（不改命题文字）

- 观察器：④⑤ 的每个维度各接一个确定性读数器，把 Ramp、OpenRouter 的按厂商份额、评测领先、披露比率转成逐家观测；② 接公司披露序列（即 5.1）。
- L1 的层内排名改由 ④ 的证据读数给出，不用财务截面（用户 12-08 决定）。调仓提示里 L1 的排名来源随之改变。
- 删掉 `ai_hardware.yaml` 里"有意不声明单位经济、留存"的注释（⑤ 正式声明了单位经济）。
- 采集侧（另立任务）：Alphabet 财报新闻稿里的 Gemini 指标（先核实可得性）、10-Q 的 Google Cloud 分部与积压订单。
- 重跑后出独立的 L1 层分析报告。
