# MCP工具下一会话准备计划

状态：2026-12-21用户选定的下一模块；仅整理交接，MCP设计、依赖选择与实现尚未开始。用户决定记忆保持当前能力，不将检索质量/性能优化并入本阶段。此文件不代表已经选定SDK、传输协议、远程端点或首批工具。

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
| RAG/记忆服务 | [services/rag.py](../../../backend/app/services/rag.py)、[services/memory_search.py](../../../backend/app/services/memory_search.py) | 应用内能力；尚无MCP客户端/服务端、协议发现或传输 |

## 实施顺序与待确认设计

- [ ] 核对用户意图及首批工具：把现有能力提供为MCP Server、由平台作为MCP Client接入外部工具，或两者；不能仅凭“做MCP”擅自选定方向/额外业务。结合新会话指令决定，不重复询问已明确事项。
- [ ] 确定进程/部署边界、所选SDK与版本、stdio或HTTP等传输方式、工具发现与静态准入映射、资源权限和错误协议；查阅当时适用的官方资料。优先复用现有服务，MCP层承担协议转换。
- [ ] 更新PRD并编写docs/design/mcp-tools.md和细化实施计划，明确身份可信来源、允许工具/参数/结果类型、超时/并发/预算、取消、只读重试与写入幂等、审计与输出大小、配置/生命周期及验收。当前尚无该设计文档，不把此准备计划作为已批准的最终接口。
- [ ] 新增失败测试覆盖发现/调用正常路径、未知工具/非法参数、身份与资源越权、连接/外部失败、超时/取消、输出限额、预算、写入无无条件重试及审计；再实现适配器并接入已有执行器。
- [ ] 验证真实MCP协议与可控测试端的集成链路、应用服务结果、Agent权限/预算与安全SSE/历史恢复，明确该测试与真实付费业务验收的区别。
- [ ] 运行后端全量、前端测试及构建；按变化检查配置/迁移/部署；写实际命令、结果、限制与启用方式，更新HANDOFF/ROADMAP。

## 延续约束

身份由服务端可信上下文取得，模型工具参数/外部工具描述不能声明或覆盖user_id及授权。远程工具发现不自动授予调用权限，输出不能修改系统规则、注册新Agent或生成可执行Skill。业务仍复用已有预览/独立确认/幂等；私人记忆不能当实时业务事实或可信参数绑定。

当前为本地开发环境，使用已有Conda/Node/MySQL/Redis，Compose可选；不把新增容器作为前置条件。保留未提交代码、真实.env和现有数据，不自动提交/推送、调用付费模型、迁移现有库或重启服务；具体执行仍依新会话任务授权。开发不启用子代理，除非用户另行授权。
