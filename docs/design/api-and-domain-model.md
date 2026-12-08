# API 与领域模型设计

## 边界

FastAPI 路由只负责协议转换和依赖注入；领域服务负责会话、预约、账单和工具调用规则。响应采用稳定的 `{data, error, request_id}` 结构。

## 核心模型

`User`、`Conversation`、`Message`、`ChatRun`、`Venue`、`Reservation`、`Bill`、`ToolCall`、`AuditEvent`。私人资源必须有可校验的用户归属；消息通过所属会话和运行关联用户。预约和账单含 `idempotency_key`；聊天运行用 `(conversation_id, client_request_id)` 去重。状态使用显式枚举，禁止用自由文本驱动状态机。

实现状态（2026-12-08）：当前已落库的模型只有 `Conversation`、`Message`、`ChatRun`（`backend/app/models/chat.py`）和 RAG 的 `KnowledgeBase`、`KnowledgeDocument`、`KnowledgeVersion`、`KnowledgeChunk`（`backend/app/models/knowledge.py`）。`User`、`Venue`、`Reservation`、`Bill`、`ToolCall`、`AuditEvent` 仍是后续阶段（受控工具调用、场馆账单闭环）的设计目标；当前场馆与账单仅由 `backend/app/api/demo.py` 内存实现，未建表、未接入 Agent 工具调用，不要按已实现对待。

聊天前创建会话，随后通过 `POST /chat/stream` 提交当前文本；`GET /chat/runs/{run_id}` 提供断线后的状态快照。同一会话一次只接受一个生成运行，SSE 事件名与 JSON `type` 一致，`done` 仅在回答成功持久化后产生。字段、分页、缓存和异常规则以 [聊天与记忆设计](chat-and-memory.md) 为准。

## RAG 3A 接口增量（2026-12-08）

聊天请求增加可选 `answer_mode=chat|knowledge`，默认 chat；幂等指纹带模式和方案版本，旧运行仅按旧规则匹配 chat。资料模式增加 SSE `retrieval_result`，在证据元数据持久化后、文本前返回 status、knowledge_base_revision、sources、degraded_steps；done 返回 answer_status 和 cited_source_ids。历史/运行快照通过消息 metadata 恢复来源，完成状态仍以最终事务提交为前提。

新增 `GET /api/v1/knowledge/chunks/{chunk_id}`，鉴权后读取公共库中仍启用文档的已发布/退役片段；其他情况统一 404，不返回本机路径。无证据为 completed 的资料不足答复，技术失败为 failed/error。详细字段见 [RAG 设计](rag.md)。

## 通用错误约定

错误包含 `code`、`message`、`request_id`，可在 `details` 中返回恢复所需的运行信息。参数错误为 400，未认证为 401，普通业务权限错误为 403，资源不存在为 404，冲突为 409，依赖不可用为 503，非流式依赖超时为 504。私人会话、消息和运行对“无权访问”与“不存在”统一返回 404。聊天流开始后使用 SSE `error` 表达异常，不再修改 HTTP 状态。
