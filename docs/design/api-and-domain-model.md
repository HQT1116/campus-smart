# API 与领域模型设计

2026-12-21 MCP/学术增量已实现、默认关闭：四独立/api/v1/mcp端点使用原生JSON-RPC，应用HTTP envelope保持；路由v2、metadata v5三形态、academic_result与paper证据已接入，旧v1–v4严格保留。单次票据由网关签发，GET恢复不执行工具。 见 [实施记录](../implementation-mcp.md)、[MCP设计](mcp-tools.md) 和 [学术设计](academic-agent.md)。下文原阶段范围保持历史含义。

2026-12-21模型接口统一为retrieve_memory(MemoryRetrievalArgs)及ReAct memory_retrieve，返回私人MemoryRetrievalResult；Recall决策kind=retrieve。统一五种mode、targets、改写/关键词/时间/范围/角色/limit/return_fields/cursor，结果含items.fields、total_matches或candidate_count、retrieval_id/query_id、分页与完整性标记，交付前按服务端query_id重新SQL核验。MemoryObservation容纳该结果；两类模型请求带current_time/user_timezone，Recall另有剩余额度。memory_activity新增operation=retrieve，公开步骤映射tool/retrieve_memory；安全状态/数量/固定activity_id等可见，无查询条件、正文、记忆/来源ID或游标。HTTP路由与metadata v1–v4不变；新能力表只展示统一检索及来源读取，旧动作保留运行时解析兼容。详见 [统一契约](unified-memory-retrieval.md)，旧 [历史查询契约](three-level-memory.md#66-通用原始对话条件查询2026-12-21-范围修正) 保留兼容说明。

2026-12-20 情景来源原文回查已实现：模型内部只读 read_memory_source 仅接受同消费者同父run已检索情景的 memory_id/offset/limit；SQL核验来源，分页并明确标记超长片段。无新增HTTP接口、表或迁移。memory_activity.operation扩展read_source，SSE/历史/run只恢复数量、状态和安全错误码，不携带原文或来源ID；metadata v1–v4不变。完整契约见 [三级记忆来源回查](three-level-memory.md#64-情景来源原文回查2026-12-18-增量)。

2026-12-17 三级记忆契约已实现，默认关闭：见 [技术方案](three-level-memory.md#8-数据模型与迁移) 和 [实施记录](../implementation-three-level-memory.md)。0007新增会话工作策略/边界及5张记忆表。GET /api/v1/memories（kind/page/page_size）、GET /api/v1/memories/{memory_id}、PATCH /api/v1/memories/preferences/{preference_key}、DELETE /api/v1/memories/{memory_id}已接入服务端身份；更正/删除带UUID Idempotency-Key和expected_version。新增memory_status SSE及消息/run的memory_activity安全字段，保持metadata v1–v4。参数400、越权404、版本/幂等冲突409、依赖失败503。源码和本机库均0007（2026-12-18备份迁移）；其他环境先迁移后启动。

2026-12-17协议总览：metadata v1为旧knowledge，v2为auto单目标，v3为M1，v4为M2a批次/步骤/报告；幂等指纹仍为v2。0005增加ToolCall.task_id，0006增加ToolCall.step_no与AgentStep。0007增加跨会话记忆表与管理API；以下早期阶段“无迁移”只适用于该阶段。

2026-12-17 M2a已实现、默认关闭：Planner分批规划/复评/合并与有界重规划、子Agent统一结构化ReAct、可信结果/证据和跨批绑定；新增metadata v4、批次/步骤SSE与0006审计。旧显式/单目标与M1继续兼容。实际模块、接口投影、验证与限制见 [设计](planner-react-orchestration.md) 和 [实施记录](../implementation-planner-react.md)。代码默认关闭不等于本机未启用：本机数据库已于2026-12-18升级至0007，用户当前配置已开启M2a并反馈简单试用可用；默认值、磁盘配置与验收范围见 [交接](../HANDOFF.md)。三级记忆已实现、默认关闭；源码和本机库均0007，见 [实施记录](../implementation-three-level-memory.md)。

更新日期：2026-12-17（原单目标/路由设计正文保留2026-12-16阶段边界）。本文件汇总当前契约及专业 Agent/auto 增量；历史实施数字见各模块实施记录，开发进度见 [ROADMAP](../ROADMAP.md)。

多 Agent M1 已实现，默认关闭：请求仍为原 auto，独立 intent/route 只读边界不变；metadata v3、规划/任务 SSE、可空 ToolCall.task_id 与 Alembic 0005_tool_task_id 已加入代码。沿用一个父 run/assistant、幂等 v2、服务端身份和独立 HTTP 确认。本机库已为0007；其他环境启动新后端前先核对并应用head。当前开关/验收见交接。完整字段、状态/权限和旧版本兼容见 [技术设计](multi-agent-orchestration.md)，验证见 [实施记录](../implementation-multi-agent.md)。

## 边界

FastAPI 路由只负责协议转换和依赖注入；领域服务负责会话、预约、账单和工具调用规则。响应采用稳定的 `{data, error, request_id}` 结构。

## 核心模型

当前模型为MemoryUserState、MemoryCompaction、MemoryRecord、MemoryOperation、MemoryAccessAudit，以及Conversation、Message、ChatRun、RAG 知识库模型、ToolCall、AgentStep、Venue、BusinessDraft、BusinessPreview、Reservation、Bill、BusinessEvent。User 与通用 AuditEvent 尚未实现。私人资源必须有可校验的用户归属；消息通过会话和运行关联用户。业务 idempotency_key 保存在 BusinessPreview，结果以 preview_id 关联，不在 Reservation/Bill 重复保存；聊天运行用 (conversation_id, client_request_id) 去重。状态由服务端约束，禁止用模型自由文本驱动状态机。

实现状态（2026-12-15）：已落库聊天、RAG、ToolCall（0003），以及阶段 5 的 Venue、BusinessDraft、BusinessPreview、Reservation、Bill、BusinessEvent（0004）。User/正式认证和通用 AuditEvent 留到后续；业务为持久化模拟数据。幂等键保存在 BusinessPreview，与结果及业务审计同事务提交。

阶段 5 接口变更：POST /reservations/preview、/bills/preview 返回 preview_id/kind/fields/status/expires_at/result/simulated；完整业务字段保存为 fields 快照，可选 conversation_id 需归属校验。POST confirm 仅接收 preview_id、confirmed=true（严格布尔值）、idempotency_key，拒绝旧业务字段正文。新增 GET /reservations、GET /business/previews（可按 conversation_id 筛选）、GET /business/previews/{preview_id}、POST /business/previews/{preview_id}/cancel。业务列表最近 100 条；私人资源只返回本人，不存在与越权预览统一 404。见 [业务实施记录](../implementation-business.md)。

聊天前创建会话，随后通过 `POST /chat/stream` 提交当前文本；`GET /chat/runs/{run_id}` 提供断线后的状态快照。同一会话一次只接受一个生成运行，SSE 事件名与 JSON `type` 一致，`done` 仅在回答成功持久化后产生。字段、分页、缓存和异常规则以 [聊天与记忆设计](chat-and-memory.md) 为准。

## 当前聊天与 RAG 契约

2026-12-16 新增独立 POST /api/v1/intent/route：正文 conversation_id/message，返回 IntentRoute（single_agent/multi_agent/clarification、intents、target_agents、独立 scores、reason_code、source、elapsed_ms、context_version、execution_status=not_dispatched）。复用服务端身份，先校验会话归属；默认 INTENT_ENABLED=false。仅作决策，不创建 ChatRun/消息或业务状态，不改现有聊天幂等。完整类型和错误见 [意图路由设计](intent-routing.md)。

聊天请求可选 answer_mode=chat|knowledge|tools|auto，默认 chat。版本 2 幂等指纹包括会话、模式和规范化文本，旧版本仅按旧规则匹配 chat。knowledge 模式的 retrieval_result 在证据元数据持久化后、文本前返回 status、knowledge_base_revision、sources、degraded_steps；done 返回 answer_status 和 cited_source_ids。历史/快照通过消息 metadata 恢复来源，完成状态仍以最终事务提交为前提。tools 模式使用六项静态查询/预览工具，确认不注册为模型工具。

新增 `GET /api/v1/knowledge/chunks/{chunk_id}`，鉴权后读取公共库中仍启用文档的已发布/退役片段；其他情况统一 404，不返回本机路径。无证据为 completed 的资料不足答复，技术失败为 failed/error。详细字段见 [RAG 设计](rag.md)。

2026-12-15 3C：retrieval_result 可附 needs_clarification:boolean；degraded_steps 枚举为 rewrite_unavailable、bm25_unavailable、dense_unavailable、rerank_unavailable。非空降级列表写入消息 metadata 并由历史/快照恢复。需要澄清时 status=no_evidence，保存 completed/insufficient_evidence 的追问，无事实生成。其余来源字段、端点与数据库结构不变。

## 专业 Agent 与 auto 接口（已实现）

专业 Agent 与单意图 auto 的完整契约见 [新设计](specialist-agents-and-auto-chat.md)。已扩展 ChatRequest.answer_mode 为 chat|knowledge|tools|auto，默认仍 chat；不新建聊天端点。ChatService 在一次幂等运行内接受请求后分类，再通过静态注册表执行单目标。澄清只保存提示；多意图在新开关关闭时提示拆分，开启后按PLANNER_LOOP_ENABLED选择M1或M2a。独立 intent/route 仍只读。

已新增 routing_result/agent_start SSE，auto done 带 execution 摘要，error 通过结构化错误与快照恢复终态。该单目标阶段 auto metadata schema_version=2（routing/execution/knowledge/preview_ids），旧 knowledge v1 保留；不增加表、列、迁移或指纹版本，现有 payload_hash_version=2 继续包含请求模式。源码与测试已覆盖上述单目标契约；M1/v3与M2a/v4另见开头总览，当前本机配置与进程边界见交接；验证见 [实施记录](../implementation-specialist-agents-auto.md)。

## 通用错误约定

2026-12-15 阶段 4：聊天 answer_mode 增加 tools；AGENT_ENABLED 关闭时接受运行前返回 AGENT_NOT_CONFIGURED。新增 Alembic 0003_tool_calls 和 ToolCall 模型；tool_start/tool_result 携带 tool_call_id/tool_name/status/elapsed_ms/error_code/message。历史和快照的消息增加 tool_calls（无记录为空数组），按会话和用户归属读取。GET /bills 去掉身份/创建时间字段，返回标准化本人账单；availability 增加真实 ISO 日期校验。详见 [Agent 设计](agent-orchestration.md)。

错误包含 code、message、request_id，可在 details 中返回恢复所需运行信息。当前 API 参数错误为 400，非开发环境无正式身份为 401，资源不存在或不属于本人为 404，冲突为 409，依赖不可用/模型超时为 503；没有统一“超时必定 504”的实现。私人会话、消息、运行和业务预览对“无权访问”与“不存在”统一返回 404。流开始后使用 SSE error 表达异常，不再修改 HTTP 状态。/health 仅返回存活状态。

2026-12-21画像增量：PATCH偏好key采用1–64字符snake_case开放类别，保留内置值域并拒绝敏感类别名称；memory_activity.operation新增profile。0008新增memory_profile_jobs及两处profile_job_id关联，无新HTTP路由。本人权限、版本/幂等和错误结构保留，见 [画像设计](profile-memory-cadence.md)。
