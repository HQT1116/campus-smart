# API 与领域模型设计

更新日期：2026-12-15。本文件汇总当前契约；历史实施数字见各模块实施记录，开发进度见 [ROADMAP](../ROADMAP.md)。

## 边界

FastAPI 路由只负责协议转换和依赖注入；领域服务负责会话、预约、账单和工具调用规则。响应采用稳定的 `{data, error, request_id}` 结构。

## 核心模型

当前模型为 Conversation、Message、ChatRun、RAG 知识库模型、ToolCall、Venue、BusinessDraft、BusinessPreview、Reservation、Bill、BusinessEvent。User 与通用 AuditEvent 尚未实现。私人资源必须有可校验的用户归属；消息通过会话和运行关联用户。业务 idempotency_key 保存在 BusinessPreview，结果以 preview_id 关联，不在 Reservation/Bill 重复保存；聊天运行用 (conversation_id, client_request_id) 去重。状态由服务端约束，禁止用模型自由文本驱动状态机。

实现状态（2026-12-15）：已落库聊天、RAG、ToolCall（0003），以及阶段 5 的 Venue、BusinessDraft、BusinessPreview、Reservation、Bill、BusinessEvent（0004）。User/正式认证和通用 AuditEvent 留到后续；业务为持久化模拟数据。幂等键保存在 BusinessPreview，与结果及业务审计同事务提交。

阶段 5 接口变更：POST /reservations/preview、/bills/preview 返回 preview_id/kind/fields/status/expires_at/result/simulated；完整业务字段保存为 fields 快照，可选 conversation_id 需归属校验。POST confirm 仅接收 preview_id、confirmed=true（严格布尔值）、idempotency_key，拒绝旧业务字段正文。新增 GET /reservations、GET /business/previews（可按 conversation_id 筛选）、GET /business/previews/{preview_id}、POST /business/previews/{preview_id}/cancel。业务列表最近 100 条；私人资源只返回本人，不存在与越权预览统一 404。见 [业务实施记录](../implementation-business.md)。

聊天前创建会话，随后通过 `POST /chat/stream` 提交当前文本；`GET /chat/runs/{run_id}` 提供断线后的状态快照。同一会话一次只接受一个生成运行，SSE 事件名与 JSON `type` 一致，`done` 仅在回答成功持久化后产生。字段、分页、缓存和异常规则以 [聊天与记忆设计](chat-and-memory.md) 为准。

## 当前聊天与 RAG 契约

聊天请求可选 answer_mode=chat|knowledge|tools，默认 chat；auto 尚未实现。版本 2 幂等指纹包括会话、模式和规范化文本，旧版本仅按旧规则匹配 chat。knowledge 模式的 retrieval_result 在证据元数据持久化后、文本前返回 status、knowledge_base_revision、sources、degraded_steps；done 返回 answer_status 和 cited_source_ids。历史/快照通过消息 metadata 恢复来源，完成状态仍以最终事务提交为前提。tools 模式使用六项静态查询/预览工具，确认不注册为模型工具。

新增 `GET /api/v1/knowledge/chunks/{chunk_id}`，鉴权后读取公共库中仍启用文档的已发布/退役片段；其他情况统一 404，不返回本机路径。无证据为 completed 的资料不足答复，技术失败为 failed/error。详细字段见 [RAG 设计](rag.md)。

2026-12-15 3C：retrieval_result 可附 needs_clarification:boolean；degraded_steps 枚举为 rewrite_unavailable、bm25_unavailable、dense_unavailable、rerank_unavailable。非空降级列表写入消息 metadata 并由历史/快照恢复。需要澄清时 status=no_evidence，保存 completed/insufficient_evidence 的追问，无事实生成。其余来源字段、端点与数据库结构不变。

## 通用错误约定

2026-12-15 阶段 4：聊天 answer_mode 增加 tools；AGENT_ENABLED 关闭时接受运行前返回 AGENT_NOT_CONFIGURED。新增 Alembic 0003_tool_calls 和 ToolCall 模型；tool_start/tool_result 携带 tool_call_id/tool_name/status/elapsed_ms/error_code/message。历史和快照的消息增加 tool_calls（无记录为空数组），按会话和用户归属读取。GET /bills 去掉身份/创建时间字段，返回标准化本人账单；availability 增加真实 ISO 日期校验。详见 [Agent 设计](agent-orchestration.md)。

错误包含 code、message、request_id，可在 details 中返回恢复所需运行信息。当前 API 参数错误为 400，非开发环境无正式身份为 401，资源不存在或不属于本人为 404，冲突为 409，依赖不可用/模型超时为 503；没有统一“超时必定 504”的实现。私人会话、消息、运行和业务预览对“无权访问”与“不存在”统一返回 404。流开始后使用 SSE error 表达异常，不再修改 HTTP 状态。/health 仅返回存活状态。
