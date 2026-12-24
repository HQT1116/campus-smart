# Agent 编排设计

2026-12-21 MCP/学术增量已实现、默认关闭：四领域Server、应用内ToolGateway、九项静态工具已实现；网关做Agent/purpose准入、预算/期限/审计，Server最终授权。预览准确关联SQL审计并继续用户独立HTTP确认；私人记忆保持本地能力。 见 [实施记录](../implementation-mcp.md)、[MCP设计](mcp-tools.md) 和 [学术设计](academic-agent.md)。下文原阶段范围保持历史含义。

2026-12-17 M2a已实现、默认关闭：Planner分批规划/复评/合并与有界重规划、子Agent统一结构化ReAct、可信结果/证据和跨批绑定；新增metadata v4、批次/步骤SSE与0006审计。旧显式/单目标与M1继续兼容。实际模块、接口投影、验证与限制见 [设计](planner-react-orchestration.md) 和 [实施记录](../implementation-planner-react.md)。三级记忆已实现，本机数据库已迁移至0007；设计与运行状态见 [三级记忆设计](three-level-memory.md)、[实施记录](../implementation-three-level-memory.md) 和 [交接](../HANDOFF.md)。

2026-12-16 多 Agent M1 已实现，默认关闭：核心 Planner 分配独立任务、服务端有界并行、共享工具额度、task_id 审计、部分失败和确定性汇总。见 [多 Agent 技术设计](multi-agent-orchestration.md)、[实施计划](../superpowers/plans/2026-12-16-multi-agent-orchestration.md) 和 [实施记录](../implementation-multi-agent.md)。本文继续描述共用受控工具循环；Planner 不注册为工具执行者，保留专业白名单、权限、审计和次数/超时约束。

2026-12-16 已实现 [专业 Agent 与单意图自动聊天设计](specialist-agents-and-auto-chat.md) 及 [开发计划](../superpowers/plans/2026-12-16-specialist-agents-auto.md)，见 [实施记录](../implementation-specialist-agents-auto.md)。四个专业封装复用现有能力，venue/billing 分别强制工具子集，显式 tools 保留六工具。auto 多意图在 MULTI_AGENT_ENABLED=false 时提示拆分。静态注册表与单目标执行器已接入，本文以下描述共用的受控工具循环；多 Agent M1 已在后续实现。

更新日期：2026-12-15。真实供应商查询/预览 function calling、最终回答、确认后查询已通过在线验收；内部标记泄漏修复已通过离线回归及充值后的完整在线复验，见 [在线记录](../implementation-online.md)。M1 记录见开头；复杂依赖 Orchestrator 与 MCP 继续后置。

阶段 5 增量：SQLBusinessAdapter 替代运行时内存数据；白名单新增 list_reservations、preview_reservation、preview_bill。预览工具接受部分参数，SQL 草稿按 user/conversation/kind 合并，返回受 Pydantic 约束的 needs_clarification/missing_fields 或不可变的 pending_confirmation 预览。reset=true 开始新草稿；修改参数取消旧待确认预览。确认工具不注册，confirm_reservation/confirm_bill 一律 TOOL_NOT_ALLOWED；用户核对前端完整快照后点击按钮，通过独立 HTTP 确认。SSE 仍只承载安全状态，业务预览正文通过有权限的 GET /business/previews 恢复。预算、审计、无自动重试约束不变。完整契约见 [业务设计](venue-and-billing-tools.md)。

## 阶段 4 范围与协议

聊天增加 answer_mode=tools（校园服务），保留 chat、knowledge。AGENT_ENABLED 默认 false；关闭时在接受运行前返回 AGENT_NOT_CONFIGURED。幂等指纹沿用已包含 answer_mode 的版本 2。

阶段 4 首批开放 list_venues、check_availability、list_bills；阶段 5 按上文增加查询/预览，确认保留在用户 HTTP 操作边界。工具定义从固定注册表和 Pydantic Schema 生成，不接受动态工具、任意 URL、代码或用户身份参数。

独立模型适配器 decide_tools 使用 OpenAI 兼容 function calling，非流式完整校验后才执行。模型可连续查询/保存预览或决定回答，最终回答使用既有文本 SSE。缺字段时追问，不编造查询结果。必须说明模拟属性；只有当前成功的 list_reservations/list_bills 结果才能支持已确认预约/已创建账单的陈述，pending_confirmation 预览不能作为成功依据。历史、摘要和工具正文都是不可信数据。

2026-12-15 在线验收补充：供应商曾在最终文本中输出内部 `<｜DSML｜` 工具标记。最终生成提示明确要求只输出面向用户的自然语言，不能再次请求工具；流式出口跨增量识别该标记，发现后以既有 MODEL_TOOL_RESPONSE_INVALID 结束，不展示或执行标记。保留已成功的工具审计和业务预览，未确认不写入。不得将这类非空输出判为成功；验收同时检查回答内容。

## 执行边界

- 默认最多 3 次决策（含最后一次决定回答）、总计 4 次工具调用，按模型返回顺序串行执行。批次超过剩余预算时整个批次不执行；达到最后一步仍提出调用时停止并返回 AGENT_STEP_LIMIT。模型响应包含重复调用 ID、非法 JSON、未知结构或截断时返回 MODEL_TOOL_RESPONSE_INVALID。无自动重试。
- 单工具默认 5 秒，Agent 从决策到最终流式回答共 30 秒，仍受聊天总超时和 run 租约约束；超时分别为 TOOL_TIMEOUT、AGENT_TIMEOUT。取消立即传播，不能继续下一个调用。
- 每个调用使用服务端 user/conversation/run 上下文，执行前检查会话归属、运行活动状态和租约。私人列表使用当前用户过滤，输出无其他用户数据；Schema 禁止 user_id 等额外字段。未注册工具、confirm_reservation/confirm_bill 等结果写入工具一律 TOOL_NOT_ALLOWED；白名单 preview_* 可以保存 SQL 草稿/预览，但不能创建预约/账单结果。
- 参数严格校验（空参数对象、场馆编号、ISO 日期）；结果也经 Pydantic 校验，有界序列化。每轮计入完整消息、函数 Schema、调用参数和结果的保守 UTF-8 预算，结果过大返回 TOOL_RESULT_LIMIT，不静默截掉证据。
- 2026-12-20 上下文预算修正：工作记忆的纯文本估算不代表工具请求已经满足预算。显式 tools、单目标专业 Agent 与 M1 在每次决策、追加调用参数和最终回答前，按实际完整 JSON 再组装；超限时先从最旧工作历史裁剪，再移除可选召回背景，以便最终回答保留刚回查的历史原文。新记忆按单条、旧记忆按完整问答对处理。工具决策仍不接收私人召回背景；初始系统规则、本轮问题、任务边界、本轮所有调用及对应结果、最终回答安全指令必须完整保留，必需部分仍超限才返回 AGENT_CONTEXT_LIMIT。只裁剪本次请求副本，不改变 SQL 原文、冻结快照、Redis 工作区或压缩游标，不替代达到15条后压缩最早5条的规则。来源回查的内部动作、权限和配额见 [三级记忆设计](three-level-memory.md#64-情景来源原文回查2026-12-18-增量)。
- 主动召回的私人背景不进入工具决策请求，也不占该次决策预算；最终回答先重新校验召回权限/版本，再计入完整预算。放不下的召回块整体省略，不截断 JSON 或工具证据。已执行预览不因容量错误重新执行。
- 模型和业务适配器均可替换；查询放在 BusinessQueryService，HTTP 与 Agent 共用。阶段 5 使用 BusinessWorkflowService/BusinessRepository 管理预览和确认事务，旧内存确认正文已禁用。

## 审计与恢复

通过 Alembic 0003_tool_calls 新增 tool_calls。审计在实际调用前提交 running 记录，写入失败则不执行；调用结束后提交 succeeded/failed/blocked/interrupted、耗时、错误代码/类型及结果数量摘要。只保存白名单字段名、参数字节数和结果数量；不保存原始问题、完整参数、提示词、私人账单正文、模型思考或密钥。未知工具名统一保存 unregistered。tool_call_id 由服务端生成，模型调用 ID 仅用于当前模型协议。

SSE tool_start 返回 tool_call_id、tool_name、status=running；tool_result 返回相同 ID/name、终态、elapsed_ms、可选 error_code、固定安全 message。不向客户端广播账单结果正文或工具参数。每个事件仍含既有 request_id/run_id/conversation_id/event_seq。工具失败先发 tool_result，再以 error 结束本轮。

历史和运行快照的 assistant_message 新增 tool_calls 数组（无记录时为空），来自数据库审计，沿用会话/运行资源权限。崩溃时 running 记录由既有恢复循环在 run 结束或租约过期后转 interrupted，不重放工具或模型。前端显示调用名称、运行/成功/失败/中断、耗时及安全错误信息。

## 验证

阶段 4 失败测试先覆盖：真实服务层用户过滤、严格参数、非法工具/写工具、所有权、失败审计、取消、超时；模型协议 JSON/截断/重复 ID；循环与调用预算；完整 API→模型 HTTP 替身→只读工具→SSE→SQL 历史/恢复；前端状态及错误恢复。阶段 5 增加草稿/预览和独立确认边界，回归命令及结果见各阶段实施记录。后端全量、前端测试、构建以及 SQLite 升降级与 MySQL 离线 DDL 已有验证。真实供应商曾有认证阻塞，充值后的在线功能复验已通过；替身结果与在线结果分别记录。正式质量测评继续后置。
