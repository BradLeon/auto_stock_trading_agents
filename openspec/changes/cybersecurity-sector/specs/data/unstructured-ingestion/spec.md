# Spec Delta

## ADDED Requirements

### Requirement: 多行业策展知识库准入与一线安全研究信源采集
非结构化数据平台 SHALL 支持按行业加载并校验人工策展知识库笔记（同时覆盖 `ai_hardware` 与 `cybersecurity` 各层引用的 `config/knowledge/*.md`），产品健康检查 SHALL 针对当次任务请求的行业单独核验其层知识笔记发布状态，某行业知识库变更或缺失 SHALL NOT 误报为另一行业健康异常。

数据平台 SHALL 接入经实测免鉴权可达的一线网络安全与基座模型公开信源（包括 Cloudflare Security RSS、Google Project Zero Feed、CISA Cybersecurity Advisories XML、KrebsOnSecurity RSS 与 OpenAI News RSS），所有文章统一经非结构化质量门（URL 规范化、正文最小字符数、重复内容哈希与实体字面跨度验证）准入 `shared_documents`。需要鉴权的可选定量源（如 Cloudflare Radar API）在缺少环境变量凭证时 SHALL 显式记录 `unauthorized` 状态，SHALL NOT 伪造零值或中断其他任务。

#### Scenario: 按请求行业独立校验知识笔记健康度
- **WHEN** Dispatcher 启动 `cybersecurity` 的 `layer-review`
- **THEN** 健康门禁 SHALL 校验 `cybersecurity.yaml` 各层声明的安全知识笔记已全部准入发布

#### Scenario: 可选鉴权源缺凭证时显式记录 unauthorized
- **WHEN** 运行环境中未配置 `CLOUDFLARE_API_TOKEN`
- **THEN** 该可选源状态 SHALL 报告 `unauthorized`，且 `cybersecurity` 的其余免鉴权信源与评审流程正常运行

### Requirement: 产业链证据抽取按实体归属行业隔离封闭概念菜单
`chain_evidence_daily` 与文章证据观察器对已准入财报或文章执行链证据抽取时，SHALL 按目标实体所属行业（作为层成员或命题证人所在的行业）构造该行业专属的封闭 `concept_menu`，并在持久化观测主键与查询过滤中包含 `sector` 维度：
1. 仅归属 `cybersecurity` 的实体（如 `NET, CRWD, PANW, OKTA, TENB`）SHALL 只使用 `cybersecurity` 概念菜单抽取，不向模型暴露任何半导体概念；
2. 仅归属 `ai_hardware` 的实体 SHALL 只使用 `ai_hardware` 概念菜单抽取，既有提示词与判读缓存键保持不变；
3. 同时在两个行业担任角色或跨界证人的实体（如 `ANT, MSFT, GOOG`），其底层文档只采集准入一次，两个行业的观测行按 `sector` 隔离存储、互不覆盖。

#### Scenario: 安全公司财报抽取不串入半导体概念
- **WHEN** 证据观察器处理 `CRWD` 最新已确认的 10-Q / 电话会纪要
- **THEN** 构造给抽取模型的 `concept_menu` SHALL 只包含 `cybersecurity.yaml` 中声明它是应发声证人的概念，不含任何 `ai_hardware` 概念

#### Scenario: 跨链证人观测按行业隔离不互覆盖
- **WHEN** 同一篇 `MSFT` 季报分别产出云资本开支观测（`ai_hardware`）与安全捆绑竞争观测（`cybersecurity`）
- **THEN** 两批观测 SHALL 按各自 `sector` 独立持久化与去重，重跑任一行业抽取 SHALL NOT 覆盖或删除另一行业的观测
