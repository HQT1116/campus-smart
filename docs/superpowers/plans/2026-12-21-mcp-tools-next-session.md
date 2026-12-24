# MCP工具下一会话准备计划

**接续状态（2026-12-21）：本准备阶段已完成，当前执行入口改为 [开发总计划](2026-12-21-mcp-tools.md)。** 用户已明确四领域Server、应用内网关与academic_agent，学术首版检索/摘要阅读/对比；[MCP设计](../../design/mcp-tools.md)和[学术设计](../../design/academic-agent.md)已整理。下方保留准备时的代码入口和清单，不把旧“待确认”当成仍需询问的事项；当前应用实现与SDK锁定已完成，实际验证和启动见 [实施记录](../../implementation-mcp.md)；下方准备清单保留历史含义。

## 新会话先读

按顺序阅读 [AGENTS.md](../../../AGENTS.md)、[HANDOFF](../../HANDOFF.md)、[ROADMAP](../../ROADMAP.md)、[工具循环](../../design/agent-orchestration.md)、[业务契约](../../design/venue-and-billing-tools.md)、[Planner/ReAct](../../design/planner-react-orchestration.md)。涉及记忆再读 [统一检索](../../design/unified-memory-retrieval.md) 和 [收尾核查](../../audit-memory-handoff-2026-12-21.md)。

先确认现有工作区/未提交及暂存改动，不重建项目、不重新实现已有六项业务工具或三级记忆。同日画像增量已将源码head改为0008_profile_memory，本机库最后核实为0007且本轮未升级；先读 [画像设计](../../design/profile-memory-cadence.md) 和实施记录，加载新代码前核对目标库并备份迁移。MCP是否另需迁移由方案决定，不能stamp或改旧迁移。

## 现有可复用入口

| 关注点 | 代码 | 当前事实 |
| --- | --- | --- |
| 六项静态工具/执行边界 | [services/tools.py](../../../backend/app/services/tools.py)、[schemas/tools.py](../../../backend/app/schemas/tools.py) | list_venues、check_availability、list_bills、list_reservations、preview_reservation、preview_bill；没有confirm模型工具 |
| 角色和任务白名单 | [schemas/agent.py](../../../backend/app/schemas/agent.py)、[schemas/agent_runtime.py](../../../backend/app/schemas/agent_runtime.py) | Agent子集及PURPOSES约束，Planner无业务执行权 |
| 执行与预算 | [services/agent.py](../../../backend/app/services/agent.py)、[services/react_runtime.py](../../../backend/app/services/react_runtime.py)、[services/run_budget.py](../../../backend/app/services/run_budget.py) | 原有循环、父run动作/模型/超时、最后finish、取消与部分成功 |
| 业务服务与确认 | [services/workflow.py](../../../backend/app/services/workflow.py)、[adapters/business.py](../../../backend/app/adapters/business.py)、[api/demo.py](../../../backend/app/api/demo.py) | 领域逻辑已有；写入先预览、独立HTTP明确确认和幂等，MCP不能绕过 |
| 审计/展示 | [repositories/tools.py](../../../backend/app/repositories/tools.py)、[repositories/agent_steps.py](../../../backend/app/repositories/agent_steps.py)、[schemas/planner_public.py](../../../backend/app/schemas/planner_public.py) | 状态/耗时/安全摘要；保持SSE与GET恢复，不能泄漏私人正文 |
| 装配与生命周期 | [main.py](../../../backend/app/main.py)、[core/config.py](../../../backend/app/core/config.py) | 现有依赖注入、启动关闭与Settings |
| RAG/记忆服务 | [services/rag.py](../../../backend/app/services/rag.py)、[services/memory_search.py](../../../backend/app/services/memory_search.py) | 该表是准备阶段快照；后续已接入 knowledge/academic MCP Server、官方 Client 与 ToolGateway，当前状态见实施记录 |

## 原准备清单与当前接续

以下前两项方向/协议已由本轮设计明确，SDK精确版本锁定留在A1兼容检查；第三项文档已完成。后续代码与验收以新A/B/C子计划复选框为准。

- [x] 核对用户意图及首批工具：四领域Server供平台Client调用，首批九工具；独立学术Agent做摘要范围。
- [x] 明确四独立领域入口/进程、Streamable HTTP、官方SDK方向、静态准入、资源权限和错误协议；SDK版本兼容检查已在后续 A1 完成并锁定。
- [x] 更新PRD、MCP/学术设计及三份子计划，明确传输、身份、Schema、权限/缓存/预算/审计、预览恢复和版本兼容。文档完成不等于功能实现。
- [x] 已新增失败测试覆盖发现/调用正常路径、未知工具/非法参数、身份与资源越权、连接/外部失败、超时/取消、输出限额、预算、写入无无条件重试及审计；适配器已实现并接入已有执行器。
- [x] 已验证可控 TCP/Redis 回环、MCP 协议、应用服务结果、Agent 权限/预算与安全 SSE/历史恢复；真实供应商和浏览器验收仍单列。
- [x] 已运行后端全量、前端测试及构建，并更新实施记录、HANDOFF/ROADMAP；当前最终数字以总计划和实施记录为准。

## 延续约束

身份由服务端可信上下文取得，模型工具参数/外部工具描述不能声明或覆盖user_id及授权。远程工具发现不自动授予调用权限，输出不能修改系统规则、注册新Agent或生成可执行Skill。业务仍复用已有预览/独立确认/幂等；私人记忆不能当实时业务事实或可信参数绑定。

当前为本地开发环境，使用已有Conda/Node/MySQL/Redis，Compose可选；不把新增容器作为前置条件。保留未提交代码、真实.env和现有数据，不自动提交/推送、调用付费模型、迁移现有库或重启服务；具体执行仍依新会话任务授权。开发不启用子代理，除非用户另行授权。
