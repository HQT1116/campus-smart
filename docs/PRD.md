# 校园智能服务平台 PRD

## 产品目标

为学生提供统一的智能客服入口，支持校园资料问答、场馆查询与模拟预约、账单查询与模拟创建。后端使用 FastAPI，前端使用 Vue 3；Agent 负责理解请求，RAG 提供有来源的校园资料答案，业务工具负责受控的模拟操作。

## MVP 范围

首版完成演示用户的对话、RAG 问答、多轮记忆、场馆可用性查询和模拟预约、账单查询和模拟创建。写操作必须先预览，再由用户明确确认；会话、消息、工具调用和业务结果可追踪。真实统一认证、真实校园系统、真实 arXiv、独立 MCP、多 Agent Orchestrator 和高并发优化放到后续阶段。

## 实现状态

截至 2026-12-15：

- 阶段 5：已实现 SQL 模拟业务、多轮草稿、不可变预览、按钮确认、取消/过期、幂等写入、时段冲突保护及结果恢复；本地接口、迁移、模型替身 SSE 和真实浏览器流程已有验证。在线模型与专用真实依赖验收单列，见 [业务实施记录](implementation-business.md)。

- 已完成：聊天与记忆模块，包括会话/消息/运行持久化、SSE 流式问答、Redis 近期上下文缓存、滚动摘要和断线恢复。实施记录见 [implementation-chat.md](implementation-chat.md)。
- 部分完成：`backend/Dockerfile`、`frontend/Dockerfile` 与 `docker-compose.yml` 已提供，可启动 MySQL/Redis/前后端；但镜像构建与全栈运行待验收，且 compose 尚未注入 `EMBEDDING_*`/`RAG_*` 配置、未挂载 Chroma 数据卷，容器内 RAG 尚不可用，说明见 [deployment.md](deployment.md)。
- 阶段 4：已接入受控查询、权限、Schema、审计、预算和前端恢复；阶段 5 切换为 SQL 模拟服务并增加查询/预览工具，确认由用户按钮授权。真实供应商 function calling 待认证恢复后验收，见 [工具实施记录](implementation-tools.md)。
- RAG：3A 经用户确认可用，3B PDF/MinerU、物理页码和失败恢复已验证；3C 改写、BM25/RRF、重排和邻块已接入并通过回归与真实本地模型冒烟。在线改写因现有 LLM 的 MODEL_AUTH_ERROR 待复验；正式质量测评与优化后置，专用 MySQL/Redis 自动化测试仍单列验收。见 [implementation-rag.md](implementation-rag.md)。
- 未开始：arXiv 检索、复杂多 Agent 编排和真实统一认证。

## 核心场景

1. 用户询问体育馆预约规则，系统从知识库检索并返回答案和来源。
2. 用户请求预约场馆，系统追问缺失的场馆、时间等槽位，生成预览，确认后创建预约。
3. 用户请求创建账单，系统展示金额和截止时间预览，确认后生成幂等的模拟账单。

## 功能需求

- 会话：创建、列出、读取会话和消息；Redis 保存近期上下文，MySQL 保存完整消息。
- RAG：支持 Markdown/PDF 导入、哈希去重、版本标记、基础切片、Chroma 向量检索和来源引用；证据不足时拒答。
- 场馆：场馆列表、时间段可用性、预约预览和确认；缺少槽位时追问；确认使用幂等键。
- 账单：账单查询、创建预览和确认；校验金额、类型和截止时间，并记录审计。

## API v1

阶段 5：preview 返回持久化 preview_id 和完整 fields；confirm 正文改为 preview_id/confirmed=true/idempotency_key，拒绝历史直接写入正文。新增本人预约、业务预览查询/取消。Agent 仅查询与预览，不注册确认工具。

2026-12-15 阶段 4 开发增量：新增 answer_mode=tools（校园服务），固定只读工具 list_venues/check_availability/list_bills；使用服务端身份和有界执行。SSE tool_start/tool_result 携带安全调用状态，assistant_message.tool_calls 从 SQL 审计恢复。通过 Alembic 新增 tool_calls 表；预约/账单写工具在阶段 5，详见 [Agent 编排设计](design/agent-orchestration.md)。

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

SSE 事件包括 `accepted`、`message_delta`、`tool_start`、`tool_result`、`error` 和 `done`，事件名与 JSON `type` 一致。聊天前显式创建会话，每次逻辑发送携带 `client_request_id`；同一会话一次只接受一个运行。断线后查询运行快照和历史，本阶段不自动重放生成。接口、状态及记忆规则详见 [聊天与记忆设计](design/chat-and-memory.md)。写接口必须由后端取得用户身份。

## 数据与非功能要求

- MySQL 使用本机已安装的服务，保存用户、会话、消息、聊天运行、会话摘要、预约、账单、工具调用和审计。
- Redis 使用虚拟机中已可用的服务，通过环境变量配置其可达地址；聊天阶段缓存近期上下文，后续支持限流及任务状态。Redis 缓存可由 MySQL 重建。Docker Compose 是可选替代方式。
- Chroma 保存知识库 chunk、Embedding 和来源元数据；开发阶段使用本地持久化目录。
- 私人资源进行 user_id 级权限检查；写操作幂等、可审计。
- 普通问答目标 P95 小于 8 秒（受模型服务影响），工具错误返回结构化信息。

## 验收标准

RAG 答案含来源；多轮预约保留槽位；未确认不产生写入；重复确认不会重复创建；用户不能访问其他用户数据；测试覆盖正常、校验、权限、超时和重复写入。

## 后续规划

核心闭环稳定后再增加三路意图融合、Orchestrator、MCP、真实 arXiv、统一认证、异步任务和独立 Chroma 服务。
