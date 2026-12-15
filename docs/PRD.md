# 校园智能服务平台 PRD

## 产品目标

为学生提供统一的智能客服入口，支持校园资料问答、场馆查询与模拟预约、账单查询与模拟创建。后端使用 FastAPI，前端使用 Vue 3；Agent 负责理解请求，RAG 提供有来源的校园资料答案，业务工具负责受控的模拟操作。

## MVP 范围

首版完成演示用户的对话、RAG 问答、多轮记忆、场馆可用性查询和模拟预约、账单查询和模拟创建。写操作必须先预览，再由用户明确确认；会话、消息、工具调用和业务结果可追踪。真实统一认证、真实校园系统、真实 arXiv、独立 MCP、多 Agent Orchestrator 和高并发优化放到后续阶段。

## 实现状态

截至 2026-12-15：

- 阶段 5：已实现 SQL 模拟业务、多轮草稿、不可变预览、按钮确认、取消/过期、幂等写入、时段冲突保护及结果恢复；真实浏览器、专用 MySQL/Redis 已通过。2026-12-15 真实模型多轮预览、文字不确认、独立确认、幂等隔离及结果自然语言查询通过，最终回复标记泄漏已修复并复验，见 [在线记录](implementation-online.md) 与 [业务记录](implementation-business.md)。

- 已完成：聊天与记忆模块，包括会话/消息/运行持久化、SSE 流式问答、Redis 近期上下文缓存、滚动摘要和断线恢复。实施记录见 [implementation-chat.md](implementation-chat.md)。
- 阶段 6 主线：默认镜像构建、RAG/Embedding/Agent 配置与数据卷、空卷迁移及全栈运行、nginx SSE、业务确认和重建恢复验收通过；专用真实 MySQL/Redis 两项自动化通过。可选 PDF/本地重排镜像和另一台实体机器验收单列；真实在线增量见 [在线记录](implementation-online.md)，交付边界见 [交付记录](implementation-delivery.md) 与 [运行手册](deployment.md)。
- 阶段 4：已接入受控查询、权限、Schema、审计、预算和前端恢复；真实供应商查询/预览 function calling 及最终回复修复后的在线复验通过，确认由独立用户 HTTP 操作授权，见 [工具记录](implementation-tools.md) 和 [在线记录](implementation-online.md)。
- RAG：3A/3B/3C 已实现与回归；真实文本/扫描 PDF、本地重排已有记录，2026-12-15 真实在线改写、混合检索/重排引用回答、重启后的实时检索无降级通过。正式质量测评与优化后置，见 [RAG 记录](implementation-rag.md) 与 [在线记录](implementation-online.md)。
- 未开始：arXiv 检索、复杂多 Agent 编排和真实统一认证。

下一模块（用户于 2026-12-15 指定）：意图识别与自动路由，先完成路由，专业 Agent 和多 Agent 执行后续实现。2026-12-16 已形成 [路由设计草案](design/intent-routing.md)，建议先提供独立决策接口：单意图返回一个目标 Agent，多意图返回多个目标 Agent，意图不确定时返回澄清；不执行 Agent 或业务操作。独立接口或聊天 auto 接入范围、意图目录及分类方案待用户审阅。当前仍由客户端显式提交 answer_mode=chat|knowledge|tools；尚无自动意图接口、auto 模式或独立路由器。三路融合权重不沿用原始设想作为现行契约。见 [开发交接](HANDOFF.md)。

## 核心场景

1. 用户询问体育馆预约规则，系统从知识库检索并返回答案和来源。
2. 用户请求预约场馆，系统追问缺失的场馆、时间等槽位，生成预览，确认后创建预约。
3. 用户请求创建账单，系统展示金额和截止时间预览，确认后生成幂等的模拟账单。

## 功能需求

- 会话：创建、列出、读取会话和消息；Redis 保存近期上下文，MySQL 保存完整消息。
- RAG：支持 Markdown/TXT/PDF 导入、哈希去重、版本标记、结构切片、可配置查询改写、Dense/BM25 召回、RRF、重排及相邻片段；答案引用可追踪来源，证据不足时说明资料不足。
- 场馆：场馆列表、时间段可用性、预约预览和确认；缺少槽位时追问；确认使用幂等键。
- 账单：账单查询、创建预览和确认；校验金额、类型和截止时间，并记录审计。
- 意图路由（设计中）：识别一个或多个明确意图，生成受类型约束的单 Agent、多 Agent 或澄清决策。路由不授予工具和写权限，不把多意图等同于歧义；先实现路由，专业 Agent、任务拆分和结果聚合后续实现。候选 API/目录/算法见 [设计草案](design/intent-routing.md)，尚不能作为现有接口调用。

## API v1

阶段 5：preview 返回持久化 preview_id 和完整 fields；confirm 正文改为 preview_id/confirmed=true/idempotency_key，拒绝历史直接写入正文。新增本人预约、业务预览查询/取消。Agent 仅查询与预览，不注册确认工具。

当前契约：answer_mode 为 chat|knowledge|tools，默认 chat。工具白名单共六项：list_venues、check_availability、list_bills、list_reservations、preview_reservation、preview_bill。模型能查询及保存草稿/预览，业务结果只能由独立 HTTP 明确确认创建；没有 confirm_* 模型工具。SSE tool_start/tool_result 携带安全状态，历史/快照从 SQL 审计恢复。详见 [Agent 编排设计](design/agent-orchestration.md)。

以下 3A/3B/3C 开发增量按历史阶段记录，出现的“后续/待完成”仅指当时；当前实现状态以上文及 ROADMAP 为准。

2026-12-15 RAG 3C：增加有界多轮改写、BM25/RRF、Cross-Encoder 重排和同版本邻块扩展。保留单路配置；增强依赖失败按规则降级并通过现有 retrieval_result 的 degraded_steps 表达。需澄清时不生成校园事实，SSE 可附 needs_clarification。正式质量测评与门槛校准后置。

2026-12-08 RAG 3A 开发增量：聊天增加 answer_mode=chat|knowledge，默认 chat；新增 retrieval_result SSE 与持久化来源，done 增加回答状态及已引用来源。新增 GET `/knowledge/chunks/{chunk_id}` 读取启用公共资料的指定版本片段。资料由维护者本地导入，3A 支持 Markdown/纯文本，PDF 和混合检索分别后续验收；具体状态以实施记录为准。

2026-12-14 RAG 3B 开发增量：维护 CLI 增加 PDF，复用现有物理页码来源字段和 API，无新增端点或数据库结构变更。文本/扫描 PDF 通过真实 MinerU 解析与功能冒烟；混合检索、重排仍待 3C。

所有接口前缀为 `/api/v1`，JSON 使用 snake_case。开发环境使用固定演示用户上下文。错误响应包含 `code`、`message`、`request_id`。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 健康检查 |
| GET/POST | `/conversations` | 列出/创建会话 |
| GET | `/conversations/{conversation_id}/messages` | 查看消息 |
| POST | `/chat/stream` | SSE 聊天 |
| GET | `/chat/runs/{run_id}` | 查询生成状态并恢复已保存回答 |
| GET | `/knowledge/chunks/{chunk_id}` | 读取启用公共资料的指定版本片段 |
| GET | `/venues` | 场馆列表 |
| POST | `/venues/{venue_id}/availability` | 查询空闲时间 |
| POST | `/reservations/preview` | 预约预览 |
| POST | `/reservations/confirm` | 确认预约 |
| GET | `/reservations` | 查看我的模拟预约 |
| GET | `/business/previews` | 读取本人预览，可按会话过滤 |
| GET | `/business/previews/{preview_id}` | 恢复预览和已确认结果 |
| POST | `/business/previews/{preview_id}/cancel` | 取消待确认预览 |
| GET | `/bills` | 查看我的账单 |
| POST | `/bills/preview` | 账单预览 |
| POST | `/bills/confirm` | 确认创建账单 |

SSE 事件包括 `accepted`、`retrieval_result`（knowledge 模式）、`message_delta`、`tool_start`、`tool_result`、`error` 和 `done`，事件名与 JSON `type` 一致。聊天前显式创建会话，每次逻辑发送携带 `client_request_id`；同一会话一次只接受一个运行。断线后查询运行快照和历史，不自动重放生成。接口、状态及记忆规则详见 [聊天与记忆设计](design/chat-and-memory.md)。写接口必须由后端取得用户身份。

## 数据与非功能要求

- MySQL 使用本机已安装的服务，保存会话、消息、聊天运行、会话摘要、知识库文档/版本/片段、业务草稿/预览/结果和审计。当前保存演示 user_id 归属，没有 User 表或正式认证。
- Redis 复用已有可达实例，通过 REDIS_URL 配置；当前工作区使用已有 Docker Redis。仅缓存近期 completed 消息和摘要，可从 MySQL 重建；限流、异步任务状态尚未实现。整套 Docker Compose 是可选替代方式。
- Chroma 保存可重建的知识库向量索引及过滤元数据，片段事实正文和发布状态以 MySQL 为准；不保存私人聊天长期记忆。开发阶段使用本地持久化目录。
- 私人资源进行 user_id 级权限检查；写操作幂等、可审计。
- 普通问答目标 P95 小于 8 秒（受模型服务影响），目前未做统计验收；功能小样本耗时不能视为 P95 达标。工具错误返回结构化信息。

## 验收标准

RAG 答案含来源；多轮预约保留槽位；未确认不产生写入；重复确认不会重复创建；用户不能访问其他用户数据；测试覆盖正常、校验、权限、超时和重复写入。

## 后续规划

优先开发意图识别与自动路由；自动模式的接口和三路融合方案先设计后实现。Orchestrator、MCP、真实 arXiv、统一认证、异步任务和独立 Chroma 服务仍是后续候选，不因出现在原始设想中就视为已经排期。正式认证必须先于公开部署，正式质量测评与优化继续后置。
