# Agent 编排设计

更新日期：2026-12-15。阶段 4 代码/全量回归和本地功能冒烟通过，真实供应商 function calling 待验收；复杂 Orchestrator、MCP、多 Agent 编排留到后续。

阶段 5 增量：SQLBusinessAdapter 替代运行时内存数据；白名单新增 list_reservations、preview_reservation、preview_bill。预览工具接受部分参数，SQL 草稿按 user/conversation/kind 合并，返回受 Pydantic 约束的 needs_clarification/missing_fields 或不可变的 pending_confirmation 预览。reset=true 开始新草稿；修改参数取消旧待确认预览。确认工具不注册，confirm_reservation/confirm_bill 一律 TOOL_NOT_ALLOWED；用户核对前端完整快照后点击按钮，通过独立 HTTP 确认。SSE 仍只承载安全状态，业务预览正文通过有权限的 GET /business/previews 恢复。预算、审计、无自动重试约束不变。完整契约见 [业务设计](venue-and-billing-tools.md)。

## 阶段 4 范围与协议

聊天增加 answer_mode=tools（校园服务），保留 chat、knowledge。AGENT_ENABLED 默认 false；关闭时在接受运行前返回 AGENT_NOT_CONFIGURED。幂等指纹沿用已包含 answer_mode 的版本 2。

阶段 4 首批开放 list_venues、check_availability、list_bills；阶段 5 按上文增加查询/预览，确认保留在用户 HTTP 操作边界。工具定义从固定注册表和 Pydantic Schema 生成，不接受动态工具、任意 URL、代码或用户身份参数。

独立模型适配器 decide_tools 使用 OpenAI 兼容 function calling，非流式完整校验后才执行。模型可连续查询或决定开始回答；最终回答使用既有文本 SSE。缺失场馆/日期时追问，不编造查询结果。工具返回模拟数据，回答必须说明模拟属性；禁止声称已预约或创建账单。历史、摘要和工具正文都是不可信数据。

## 执行边界

- 默认最多 3 次决策（含最后一次决定回答）、总计 4 次工具调用，按模型返回顺序串行执行。批次超过剩余预算时整个批次不执行；达到最后一步仍提出调用时停止并返回 AGENT_STEP_LIMIT。模型响应包含重复调用 ID、非法 JSON、未知结构或截断时返回 MODEL_TOOL_RESPONSE_INVALID。无自动重试。
- 单工具默认 5 秒，Agent 从决策到最终流式回答共 30 秒，仍受聊天总超时和 run 租约约束；超时分别为 TOOL_TIMEOUT、AGENT_TIMEOUT。取消立即传播，不能继续下一个调用。
- 每个调用使用服务端 user/conversation/run 上下文，执行前检查会话归属、运行活动状态和租约。list_bills 在服务层先按当前用户过滤，输出无其他用户数据；Schema 禁止 user_id 等额外字段。非法/写入工具名返回 TOOL_NOT_ALLOWED。
- 参数严格校验（空参数对象、场馆编号、ISO 日期）；结果也经 Pydantic 校验，有界序列化。每轮计入完整消息、函数 Schema、调用参数和结果的保守 UTF-8 预算，超限返回 AGENT_CONTEXT_LIMIT，结果过大返回 TOOL_RESULT_LIMIT，不静默截掉证据。
- 模型和业务适配器均可替换；查询放在 BusinessQueryService，HTTP 与 Agent 共用。阶段 5 使用 BusinessWorkflowService/BusinessRepository 管理预览和确认事务，旧内存确认正文已禁用。

## 审计与恢复

通过 Alembic 0003_tool_calls 新增 tool_calls。审计在实际调用前提交 running 记录，写入失败则不执行；调用结束后提交 succeeded/failed/blocked/interrupted、耗时、错误代码/类型及结果数量摘要。只保存白名单字段名、参数字节数和结果数量；不保存原始问题、完整参数、提示词、私人账单正文、模型思考或密钥。未知工具名统一保存 unregistered。tool_call_id 由服务端生成，模型调用 ID 仅用于当前模型协议。

SSE tool_start 返回 tool_call_id、tool_name、status=running；tool_result 返回相同 ID/name、终态、elapsed_ms、可选 error_code、固定安全 message。不向客户端广播账单结果正文或工具参数。每个事件仍含既有 request_id/run_id/conversation_id/event_seq。工具失败先发 tool_result，再以 error 结束本轮。

历史和运行快照的 assistant_message 新增 tool_calls 数组（无记录时为空），来自数据库审计，沿用会话/运行资源权限。崩溃时 running 记录由既有恢复循环在 run 结束或租约过期后转 interrupted，不重放工具或模型。前端显示调用名称、运行/成功/失败/中断、耗时及安全错误信息。

## 验证

失败测试先覆盖：真实服务层用户过滤、严格参数、非法工具/写工具、所有权、失败审计、取消、超时；模型协议 JSON/截断/重复 ID；循环与调用预算；完整 API→模型 HTTP 替身→只读工具→SSE→SQL 历史/恢复；前端状态及错误恢复。完成后运行后端全量、前端测试、构建以及 SQLite 升降级与 MySQL 离线 DDL。在线供应商认证问题另列，不用替身结果宣称在线模型可用。正式质量测评继续后置。
