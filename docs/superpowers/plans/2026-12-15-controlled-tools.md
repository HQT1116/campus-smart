# 阶段 4 受控查询工具实施计划

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

> 历史执行计划，阶段 4 已完成，阶段 5/6 及真实在线功能验收也已补齐。正文中的旧认证失败和“下一阶段 5”不代表当前待办，见 [ROADMAP](../../ROADMAP.md) 和 [HANDOFF](../../HANDOFF.md)。

> For agentic workers: use superpowers:executing-plans inline, task by task. 用户已授权本轮直接实施；保留当前工作区前序 RAG 变更，无提交或分支发布。

Goal: 在校园服务模式完成模型查询工具、权限、审计、执行预算和前端状态闭环。

Architecture: 固定 ToolExecutor 网关调用 BusinessQueryService；AgentService 负责有界模型决策和最终回答。ToolRepository 保存安全审计，聊天历史/快照恢复 ToolActivity。

Tech Stack: 现有 Python/FastAPI、Pydantic、SQLAlchemy/Alembic、OpenAI 兼容 SDK、Vue/TypeScript，无新增运行依赖。

Spec: docs/design/agent-orchestration.md。

## 全局约束

- 先更新设计，新增行为先失败测试再实现；不开放 Agent 写操作。
- 仅使用服务端身份，私人查询带归属检查；不得记录密钥、完整提示词、原始参数或私人结果。
- 最大 3 次决策、4 次调用、5 秒单调用、30 秒总执行，均有配置上限；不自动重试。
- 保留现有未提交的 3B/3C，正式测评后置；不部署、不提交。

## Task 1: 查询服务、Schema 与审计网关

Files: 新增 backend/app/adapters/business.py、services/business.py、schemas/tools.py、models/tools.py、repositories/tools.py、services/tools.py、migrations/versions/0003_tool_calls.py；修改 migrations/env.py、api/demo.py、core/config.py。测试 backend/tests/test_tools.py、test_migrations.py。

Interfaces: ToolContext(user_id,conversation_id,run_id)；ToolRequest(id,name,arguments)；ToolExecutor.execute(context,request,emit) 返回 JSON 结果；ToolRepository.start/finish/list_for_runs/recover。结果不包含 user_id；ToolActivity 为安全展示类型。

- [x] 写网关正常/非法参数/越权/依赖失败/超时/取消测试，并验证缺失实现失败。
- [x] 实现三工具固定 Schema、共享服务层与 demo 数据适配器，审计先提交后执行，失败不泄漏内容。
- [x] 验证针对测试通过；扩展现有迁移测试验证 tool_calls 和升降级。

## Task 2: 模型与有界执行、聊天接入

Files: 新增 services/agent.py；修改 adapters/llm.py、services/chat.py、services/memory.py、repositories/chat.py、api/chat.py、main.py；测试 test_tool_model.py、test_agent.py、test_tools_chat.py。

Interfaces: model.decide_tools(messages,definitions) 返回 ToolDecision(calls)；AgentService.stream(user,ids,messages,emit) 产出既有 ModelChunk；最终回答复用 model.stream。

- [x] HTTP 替身先验证函数协议、截断/重复 ID/JSON 错误；运行并确认失败。
- [x] 实现适配器、循环/上下文/总时间预算；测试最后一步、批次调用次数和取消。
- [x] 增加 tools 模式/开关，保存和恢复审计；集成测试验证 SSE、本人账单、非法调用和运行隔离。

## Task 3: 前端状态与完整验证

Files: 新增 frontend/src/components/ToolCalls.vue；修改 services/api.ts、stores/chat.ts、views/WorkbenchView.vue；新增 frontend/tests/tools.test.ts；更新 .env.example、PRD、设计、ROADMAP、README、docs/implementation-tools.md。

Interfaces: ChatMessage.tool_calls: ToolActivity[]；工具事件有 tool_call_id/tool_name/status/elapsed_ms/error_code/message；模式新增 tools。

- [x] 写前端状态/安全事件校验/错误与历史恢复测试，运行确认失败。
- [x] 实现选择器、类型校验和按调用 ID 更新状态，前端可见模拟服务和只读查询说明。
- [x] 执行针对回归、全量后端、前端测试/构建、数据库迁移验证和独立功能冒烟；认证失败单独记录。
- [x] 更新实际验证结果、已知限制和下一阶段（5），检查 diff/生成物/密钥忽略规则。

完成记录（2026-12-15）：243 passed/3 skipped；前端 15 passed，构建通过；独立三工具冒烟通过，本机 MySQL 0003 迁移通过。在线供应商因既有认证问题单列待验收，无提交或发布。
