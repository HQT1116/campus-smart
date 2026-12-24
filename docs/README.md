# 技术文档入口

**当前MCP入口（2026-12-21）：** [实施记录与启动说明](implementation-mcp.md)、[四领域MCP设计](design/mcp-tools.md)、[学术Agent设计](design/academic-agent.md)、[开发总计划](superpowers/plans/2026-12-21-mcp-tools.md)。A基础业务/B知识库/C学术均已接入，默认关闭；五意图v2、v5历史与前端恢复已实现。真实arXiv/模型质量、浏览器和部署未验。原 [设计核查](mcp-design-review-2026-12-21.md) 仅记录设计时证据。

同日最新画像规则见 [画像聚合设计](design/profile-memory-cadence.md)、[开发计划](superpowers/plans/2026-12-21-profile-memory-cadence.md)：每用户五次成功摘要独立提取，类别开放、可为空、去重与重试。源码head0008，现有库本轮未迁移；运行说明和验证以 [实施记录](implementation-three-level-memory.md) 为准。

2026-12-21记忆按现有范围收尾，质量/规模优化暂缓。原 [MCP准备计划](superpowers/plans/2026-12-21-mcp-tools-next-session.md) 保留历史和代码入口，后续执行以上述新设计/总计划为准；当前实现见开头实施记录。

2026-12-21最新入口为统一retrieve_memory：模型选择语义/关键词/时间/混合/顺序浏览并生成有类型参数，统一返回投影、数量、分页及覆盖提示。Planner和专业Agent初始仅工作记忆，长期内容主动检索；旧搜索及历史查询保留解析兼容。先读 [统一检索设计](design/unified-memory-retrieval.md)、[开发计划](superpowers/plans/2026-12-21-unified-memory-retrieval.md) 与 [实施记录最新节](implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)。MEMORY_RETRIEVAL_*有默认值，召回输出默认768；无新迁移/HTTP接口，未修改真实.env或重启。

**三级记忆已实现，代码默认关闭；已加入Agent主动回查情景来源原文，2026-12-21补充当前会话起点检索。** 15条触发/最早5条归档、允许为空且去重的自动偏好、长期记忆主动检索、管理API/UI和维护命令已加入。见 [技术方案](design/three-level-memory.md)、[计划执行状态](superpowers/plans/2026-12-17-three-level-memory.md)、[回查计划](superpowers/plans/2026-12-18-memory-source-read.md)、[实施记录](implementation-three-level-memory.md) 和 [交接](HANDOFF.md)。当前源码head为0008_profile_memory；已有数据库若仍是0007，须先备份并迁移到head。

2026-12-17 增量：[Planner闭环、结构化通信与子Agent ReAct（M2a）](design/planner-react-orchestration.md) 已实现，默认关闭；新增v4批次/步骤展示和0006迁移。[实施计划](superpowers/plans/2026-12-17-planner-react-orchestration.md) 与 [实施记录](implementation-planner-react.md) 记录验证、启用和限制。M2b继续后置。

更新日期：2026-12-17。新会话先读 [开发交接](HANDOFF.md)，独立意图路由已实现，契约见 [技术设计](design/intent-routing.md)，验证见 [实施记录](implementation-intent-routing.md)。阶段 1–6 主线及真实在线功能验收已有证据；正式质量测评和可选 local-rag Linux 镜像仍单列。

专业 Agent 与单意图自动聊天已实现：[技术设计](design/specialist-agents-and-auto-chat.md)、[实施计划](superpowers/plans/2026-12-16-specialist-agents-auto.md)、[实施记录](implementation-specialist-agents-auto.md)。单意图基线及多 Agent 开关关闭时，多意图提示拆分；开启后按PLANNER_LOOP_ENABLED选择M1或M2a。

多 Agent M1 已实现：核心 Planner 分配独立任务、有界并行、部分失败保留结果、metadata v3 与前端恢复。默认关闭；当前代码迁移head为0008_profile_memory，已有数据库需要先迁移到head。正式验收边界见交接。[技术设计](design/multi-agent-orchestration.md)、[计划](superpowers/plans/2026-12-16-multi-agent-orchestration.md) 与 [实施记录](implementation-multi-agent.md) 已同步；M2a已实现，M2b继续单列。

## 文档职责与阅读顺序

| 文档 | 用途 | 使用规则 |
| --- | --- | --- |
| [AGENTS.md](../AGENTS.md) | 项目开发和安全边界 | 与用户当前指令一起约束开发；不从旧计划推断额外授权 |
| [HANDOFF.md](HANDOFF.md) | 跨会话继续开发的入口 | 先确认用户选择、代码入口、验证边界及工作区状态 |
| [ROADMAP.md](ROADMAP.md) | 当前进度、下一模块、待办 | 当前状态看这里；历史测试数字不替代最新验证 |
| [PRD.md](PRD.md) | 产品范围、功能/API 摘要与验收目标 | 目标与实测结果分开，接口变更先同步设计 |
| [design/](design/) | 现行模块契约与实现约束 | 开发前读所属模块；时间更早的增量注明历史边界 |
| [implementation-online.md](implementation-online.md) | 2026-12-15真实在线历史证据 | 9 组、15 次响应及事实核对；没有正式质量评分 |
| [implementation-delivery.md](implementation-delivery.md) | Docker 交付与依赖测试证据 | 默认镜像已验收，可选 local-rag 镜像未验收 |
| 其他 implementation-*.md | 各阶段做过的工作、命令、失败及修复 | 正文中的“本轮”属于该历史阶段，当前状态看开头与 ROADMAP |
| [deployment.md](deployment.md)、[README](../README.md)、[troubleshooting.md](troubleshooting.md) | 启动、维护与故障定位 | 源码开发和容器路径分开；/health 只表示存活 |
| [documentation-audit.md](documentation-audit.md) | 本次文档一致性检查 | 记录修正、对照依据和仍保留的边界 |
| [superpowers/plans/](superpowers/plans/) | 实施计划、进度复选框与历史审查原稿 | 先读计划状态；auto 计划已执行，部署验证边界见实施记录，历史计划不能替代当前 ROADMAP |
| [智能客服.md](../智能客服.md) | 原始设想和讲解素材 | 不作为实现清单；M1/M2a和记忆已实现；MCP/学术已实现、默认关闭，M2b后置 |

发现实现与现行契约冲突时，应核对代码、Schema、迁移和实际验收证据并修正文档；不能仅因为旧文档或旧任务计划写过就修改已验证的业务边界。一个文档后段的历史失败不推翻开头引用的后续复验。

## 按模块查阅

- 聊天/记忆：[设计](design/chat-and-memory.md)、[历史实施](implementation-chat.md)；[三级记忆技术方案](design/three-level-memory.md)、[计划](superpowers/plans/2026-12-17-three-level-memory.md) 与 [实施记录](implementation-three-level-memory.md) 对应已实现的跨会话情景与可选偏好。
- 意图识别与自动路由：[设计](design/intent-routing.md)、[实施记录](implementation-intent-routing.md)；独立路由保持只读，专业 Agent/auto 已实现，多 Agent M1 已实现，默认关闭。
- 专业 Agent 与单意图自动聊天：[设计](design/specialist-agents-and-auto-chat.md)、[实施计划](superpowers/plans/2026-12-16-specialist-agents-auto.md)、[实施记录](implementation-specialist-agents-auto.md)；auto/四专业 Agent 已实现，多 Agent M1 已实现，默认关闭。
- 多 Agent 规划与编排：[技术设计](design/multi-agent-orchestration.md)、[M1 开发计划](superpowers/plans/2026-12-16-multi-agent-orchestration.md)、[实施记录](implementation-multi-agent.md)；M1代码与自动化完成，默认关闭；[M2a闭环设计](design/planner-react-orchestration.md)/[新计划](superpowers/plans/2026-12-17-planner-react-orchestration.md)代码已实现、默认关闭，验证见实施记录。
- RAG：[设计](design/rag.md)、[实施与运行](implementation-rag.md)、[在线证据](implementation-online.md)。
- 受控 Agent：[设计](design/agent-orchestration.md)、[阶段 4 历史](implementation-tools.md)。
- MCP与学术：[MCP设计](design/mcp-tools.md)、[学术设计](design/academic-agent.md)、[实施总计划](superpowers/plans/2026-12-21-mcp-tools.md)；四Server与第五Agent已实现、默认关闭，验证和启动见 [实施记录](implementation-mcp.md)。
- 预约/账单：[设计](design/venue-and-billing-tools.md)、[实施](implementation-business.md)。
- API/模型：[总览](design/api-and-domain-model.md)；前端：[工作台设计](design/frontend-workbench.md)。
- 交付：[设计](design/delivery.md)、[交付脚本](../scripts/delivery/README.md)、[在线脚本](../scripts/online/README.md)。

## 可交付与本机资产

demo/knowledge 的两份虚构资料、scripts/ 和文档可随工作区/仓库交接；.env、模型权重、MySQL/Redis 数据、.data 内资料/旧评测脚本/原始验收产物不提交。新克隆缺少 .data 不代表代码缺失，也不能因此把本地资产视为已分发。实施记录保存足以理解结论的摘要；跨机器重现按文档准备依赖和运行对应脚本。
