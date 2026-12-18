# Spec Delta

## ADDED Requirements

### Requirement: 事件成分校验与临时复审路由支持多激活行业
信息简报的事件成分评级契约与常驻进程的 `material_development` 扫描器 SHALL 动态读取 `config/pead.yaml` `sector_review.sectors` 中启用的全部行业配置，聚合所有合法层键与成员/证人集合，SHALL NOT 硬编码单一行业 `"ai_hardware"`。

当一条重要性达到“重大”及以上、且新颖度为“首发”或“升级”的层/跨层事件成分（或产业链成员的重大本公司成分）触发临时复审时，路由器 SHALL 按每个受影响层键精确反查其所属行业 `S`，向 Dispatcher 提交携带 `sector = S` 的 `layer-review` 任务，并在本节拍该行业存在层复审触发时紧接一次针对行业 `S` 的临时 `sector-review`（单次最多下调一档）。指向某行业的事件成分 SHALL NOT 触发另一无关行业的层复审或行业配置。

#### Scenario: 安全层重大事件只触发 cybersecurity 复审而不波及 ai_hardware
- **WHEN** 信息简报评出一条涉及 `C2_runtime_kernel` 的首发重大负面事件成分
- **THEN** `material_development` 路由器 SHALL 触发 `C2_runtime_kernel` 的 `layer-review`（`sector="cybersecurity"`）并在完成后接一次 `cybersecurity` 的 `sector-review`
- **AND** SHALL NOT 触发 `ai_hardware` 的任何层复审或行业配置

#### Scenario: 跨链主体重大安全产品事件正确路由至安全金丝雀层
- **WHEN** `ANT` 的信息简报评出一条关于发布企业级自动漏洞修复正式版的跨层重大成分，点名影响 `C4_vuln_appsec`
- **THEN** 发布契约 SHALL 承认 `C4_vuln_appsec` 为已注册合法层键并放行该成分
- **AND** 路由器 SHALL 按去重键唤醒 `C4_vuln_appsec` 临时层复审与 `cybersecurity` 临时行业配置
