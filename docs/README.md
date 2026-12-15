# 技术文档入口

更新日期：2026-12-16。新会话先读 [开发交接](HANDOFF.md)，当前模块为用户选定的意图识别与自动路由，已形成待审阅的 [技术草案](design/intent-routing.md)。阶段 1–6 主线及真实在线功能验收已有证据；正式质量测评和可选 local-rag Linux 镜像仍单列。

## 文档职责与阅读顺序

| 文档 | 用途 | 使用规则 |
| --- | --- | --- |
| [AGENTS.md](../AGENTS.md) | 项目开发和安全边界 | 与用户当前指令一起约束开发；不从旧计划推断额外授权 |
| [HANDOFF.md](HANDOFF.md) | 跨会话继续开发的入口 | 先确认用户选择、代码入口、验证边界及工作区状态 |
| [ROADMAP.md](ROADMAP.md) | 当前进度、下一模块、待办 | 当前状态看这里；历史测试数字不替代最新验证 |
| [PRD.md](PRD.md) | 产品范围、功能/API 摘要与验收目标 | 目标与实测结果分开，接口变更先同步设计 |
| [design/](design/) | 现行模块契约与实现约束 | 开发前读所属模块；时间更早的增量注明历史边界 |
| [implementation-online.md](implementation-online.md) | 最新真实在线功能证据 | 9 组、15 次响应及事实核对；没有正式质量评分 |
| [implementation-delivery.md](implementation-delivery.md) | Docker 交付与依赖测试证据 | 默认镜像已验收，可选 local-rag 镜像未验收 |
| 其他 implementation-*.md | 各阶段做过的工作、命令、失败及修复 | 正文中的“本轮”属于该历史阶段，当前状态看开头与 ROADMAP |
| [deployment.md](deployment.md)、[README](../README.md)、[troubleshooting.md](troubleshooting.md) | 启动、维护与故障定位 | 源码开发和容器路径分开；/health 只表示存活 |
| [documentation-audit.md](documentation-audit.md) | 本次文档一致性检查 | 记录修正、对照依据和仍保留的边界 |
| [superpowers/plans/](superpowers/plans/) | 已执行的任务计划与审查原稿 | 历史资产，不能照旧“下一阶段”重做已完成模块 |
| [智能客服.md](../智能客服.md) | 原始设想和讲解素材 | 不作为实现清单；多 Agent/MCP/画像等尚未实现 |

发现实现与现行契约冲突时，应核对代码、Schema、迁移和实际验收证据并修正文档；不能仅因为旧文档或旧任务计划写过就修改已验证的业务边界。一个文档后段的历史失败不推翻开头引用的后续复验。

## 按模块查阅

- 聊天/记忆：[设计](design/chat-and-memory.md)、[历史实施](implementation-chat.md)。
- 意图识别与自动路由：[技术设计草案](design/intent-routing.md)，待审阅，本轮先做路由，专业 Agent 与多 Agent 执行后续实现。
- RAG：[设计](design/rag.md)、[实施与运行](implementation-rag.md)、[在线证据](implementation-online.md)。
- 受控 Agent：[设计](design/agent-orchestration.md)、[阶段 4 历史](implementation-tools.md)。
- 预约/账单：[设计](design/venue-and-billing-tools.md)、[实施](implementation-business.md)。
- API/模型：[总览](design/api-and-domain-model.md)；前端：[工作台设计](design/frontend-workbench.md)。
- 交付：[设计](design/delivery.md)、[交付脚本](../scripts/delivery/README.md)、[在线脚本](../scripts/online/README.md)。

## 可交付与本机资产

demo/knowledge 的两份虚构资料、scripts/ 和文档可随工作区/仓库交接；.env、模型权重、MySQL/Redis 数据、.data 内资料/旧评测脚本/原始验收产物不提交。新克隆缺少 .data 不代表代码缺失，也不能因此把本地资产视为已分发。实施记录保存足以理解结论的摘要；跨机器重现按文档准备依赖和运行对应脚本。
