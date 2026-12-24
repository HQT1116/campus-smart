# 受控工具调用实施记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

后续状态（阶段 5）：运行时已切换 SQLBusinessAdapter，新增 list_reservations/preview_reservation/preview_bill 和独立 HTTP 用户确认。最新说明见 [业务实施记录](implementation-business.md)；本文以下内存与三个工具说明为阶段 4 历史记录。

更新日期：2026-12-15。阶段 4/5 工具已落地，真实供应商查询/预览 function calling 与确认后查询通过；当前共有六个工具，运行时使用 SQLBusinessAdapter，confirm_* 不注册。证据见 [在线记录](implementation-online.md)，设计见 [Agent 编排设计](design/agent-orchestration.md)。下文保留阶段 4 的三个内存只读工具历史，正式质量测评继续后置。

## 本轮功能

前端“问答方式”增加“校园服务”，请求 answer_mode=tools。固定模型决策 → Schema/权限/审计网关 → 只读领域查询 → 结果交回模型 → SSE 回答。普通聊天和校园资料模式保留。三个查询工具为 list_venues、check_availability、list_bills；名单和输入 Schema 从服务端静态注册表生成。无 Agent 写操作。

查询结果标记 simulated=true，来自可替换的 InMemoryBusinessAdapter；HTTP 查询和 Agent 共用 BusinessQueryService。list_bills 从服务端上下文取身份，并在适配器和服务层各自过滤。输出不带 user_id。HTTP GET /bills 现在返回标准化的 bill_id/bill_type/amount/due_date/status，去掉身份和内存 demo 的创建时间字段；无记录时为空数组。模拟业务仍保存在进程内，重启清空，不代表真实校园系统。

默认最多 3 次决策（包含决定回答的一次）、4 次工具调用、5 秒单工具、30 秒 Agent 总耗时。批次超过剩余预算则不执行该批；最后一步仍请求工具时返回 AGENT_STEP_LIMIT。最终文本也受截止时间控制，截止时间检查兼容聊天逐段创建任务消费的方式。取消传播到正在执行的查询，审计清理最多额外 5 秒。没有自动重试。

每步校验完整 JSON 消息、工具定义、调用参数、结果的 UTF-8 大小（沿用保守的输入预算）；结果最多 12000 字节，超过则明确失败。暂不对工具结果摘要裁剪或分页。输出仍通过原有 SSE 检查点、持久化成功后才发 done。

## 审计与 API

Alembic 0003_tool_calls 新建 tool_calls，关联用户、会话和 run。开始前提交审计；结束保存状态、耗时、错误类型/代码和结果数量。不保存原始参数、完整问题、提示词、私人账单结果或模型推理。参数摘要只保存白名单字段名和字节数，未知工具统一记录 unregistered。若开始审计失败，工具不会执行。

tool_start/tool_result 共用 tool_call_id/tool_name/status/elapsed_ms/error_code/message（固定安全文本）；继承 request_id/run_id/conversation_id/event_seq。前端按 ID 关联开始与结束，拒绝非法状态、未知工具及无开始记录的结果。历史和运行快照的 assistant_message.tool_calls 从 SQL 审计恢复，不通过重新调用恢复。恢复循环在 run 终止或租约过期后将残留 running 审计转 interrupted。

## 启用

运行迁移命令：

    & 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini upgrade head

本机已执行迁移（0002_rag → 0003_tool_calls）；只新增工具审计表，没有改写已有聊天或资料数据。

在本机 .env 设置：

    AGENT_ENABLED=true
    AGENT_MAX_STEPS=3
    AGENT_MAX_TOOL_CALLS=4
    AGENT_TIMEOUT_SECONDS=30
    TOOL_TIMEOUT_SECONDS=5
    TOOL_RESULT_MAX_BYTES=12000

重启后端，前端选择“校园服务”，可尝试“列出校园场馆”“查询东区体育馆 2026-12-16 的空闲时间”“查询我的账单”。账单为空是正常演示结果；本轮不自动创建样例账单。缺少参数时模型应追问。需使用支持 OpenAI 兼容 function calling 的模型；供应商认证失败或不支持 tools 时返回明确模型错误，不静默切换为普通聊天。

## 验证与限制

2026-12-15 后续真实在线验收：真实 list_venues/check_availability/list_bills/list_reservations 及预约/账单预览决策通过；最终文本内部标记泄漏已修复并完成跨增量失败回归，用户充值后的 9 组在线场景、15 次响应及内容核对通过。见 [在线实施记录](implementation-online.md)。以下替身结果及 MODEL_AUTH_ERROR 是原阶段历史记录。

测试使用真实 SQL/业务服务/权限与审计，模型使用 HTTP 替身，无付费 API 请求。已覆盖正常路径、参数错误、权限错误、外部依赖失败、超时/取消、审计不可用、越界结果、执行预算、协议解析、SSE 及历史恢复。SQLite 升降级和 MySQL 离线 DDL 使用既有迁移测试；真实 MySQL 本机迁移单独验证。

复查补充两个先失败后修复的边界：聊天跨任务消费流式回答时总截止时间仍有效；历史/快照读取审计复用同一 SQL 会话，在仅一个连接的池中可完成。外部适配器即使使用已知错误代码，也只能得到固定安全文案，不回显其原始异常信息。

验证命令：

    & 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --basetemp .data/test-tmp/full-tools-reviewed --tb=short
    npm --prefix frontend test
    npm --prefix frontend run build

独立功能冒烟使用 Alembic 迁移后的临时 SQLite、真实业务服务/权限/SQL 审计和模型 HTTP 替身，三个工具各完成 accepted→tool_start→tool_result→message_delta→done；验证快照、历史恢复及其他用户 404。耗时 7.19 秒，9 次替身模型请求，无在线付费调用。脚本和结果位于忽略目录 .data/tools-smoke/run_smoke.py、result.json，不触碰业务 MySQL 或真实账单。MySQL 另完成本机 0003 迁移及表结构只读检查；不把这次结构检查视为专用真实 MySQL/Redis 自动化验收。

本机 .env 已追加上述 6 项配置，原字节前缀和已有密钥/连接保留。配置读取、AGENT_ENABLED=true 和真实 MySQL 表结构检查通过；重启后端生效。

阶段 4 当时最终验证：后端 243 passed、3 skipped、7 warnings，365.58 秒；前端 15 passed，TypeScript 检查及生产构建成功，Vite 5.75 秒。跳过的是专用真实 MySQL/Redis 两项及 Windows 符号链接权限一项；warning 为非法 Embedding 测试的一条序列化提示和 Chroma 六条旧配置提示。前端保留既有大 bundle 提示。git diff --check 通过。当时在线 LLM 在 3C 的认证验证返回 MODEL_AUTH_ERROR，阶段 4 未改变凭据或重试在线调用，因此当时未完成真实供应商工具调用验收；后续充值复验结果见本文开头。最终回答的事实忠实性仍依赖模型提示词约束，功能回归不代替质量测评。usage 沿用最终文本生成计数，暂不合并额外决策调用的 token/费用。公共部署前仍需正式认证。

阶段4当时的下一阶段为5，现已完成，见 [业务记录](implementation-business.md)；阶段6与在线验收、三级记忆及统一检索也已完成。历史记录（2026-12-21）：用户当时选定下一会话推进MCP工具；四领域 MCP 已在后续增量实现，当前范围和限制见 [实施记录](implementation-mcp.md) 与 [开发交接](HANDOFF.md)。
