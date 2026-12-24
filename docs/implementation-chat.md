# 聊天模块实施记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

依据：[聊天与记忆设计](design/chat-and-memory.md)。2026-12-07 完成核心实现；截至 2026-12-15，专用 MySQL/Redis 测试、真实在线聊天/RAG/工具及业务功能联调已通过，分别见 [交付记录](implementation-delivery.md) 与 [在线记录](implementation-online.md)。本轮在线验收未触发长对话摘要，摘要保留离线测试边界。日常运行使用本地 Conda/Node、本机 MySQL 与已有 Redis。

> 文档边界：以下各节记录 2026-12-07 的历史交付，不是整个首版的当前范围。其后 RAG 3A/3B/3C、受控工具、SQL 业务及交付主线已完成；当前进度见 [ROADMAP](ROADMAP.md)，下一模块为三级记忆，见 [HANDOFF](HANDOFF.md)。

## 交付范围

当时聊天阶段交付通用问答、MySQL 历史、Redis 近期缓存与 MySQL 会话滚动摘要；未实现跨会话情景记忆和用户画像，不能称为完整三级记忆。RAG 与工具由后续阶段补齐。

- 通用模型流式问答（SSE）
- 会话、消息、运行的持久化，MySQL 为事实来源
- Redis 近期上下文缓存，可丢失、可由 MySQL 重建
- 滚动摘要，只改变模型上下文，不删除原文
- 前端会话列表、流式展示、停止生成、断线恢复

## 完成情况

- [x] 配置、数据模型、Alembic 与会话仓储
- [x] 模型/Redis 适配器、上下文预算与摘要
- [x] 聊天服务、SSE、运行恢复与 API 测试
- [x] 前端会话、流式状态、恢复与交互测试
- [x] 配置说明、代码审阅与最终验证

## 代码位置

后端：

- `backend/app/core/config.py`：环境配置、输入预算和约束校验
- `backend/app/core/errors.py`：统一错误封装和 `request_id` 上下文
- `backend/app/models/chat.py`：`Conversation`、`ChatRun`、`Message`
- `backend/app/adapters/database.py`：异步 SQLAlchemy 引擎与会话
- `backend/app/repositories/chat.py`：会话/消息/运行仓储、行锁、幂等、租约与恢复
- `backend/app/adapters/llm.py`：OpenAI 兼容流式与摘要适配器
- `backend/app/adapters/memory.py`：Redis 上下文缓存与版本 CAS
- `backend/app/adapters/tokens.py`：可注入计数接口，默认 UTF-8 字节保守估算
- `backend/app/services/memory.py`：上下文预算、完整轮次裁剪、滚动摘要
- `backend/app/services/chat.py`：接收请求、生成事件、检查点、取消与收尾
- `backend/app/api/chat.py`：`/conversations`、`/conversations/{id}/messages`、`/chat/stream`、`/chat/runs/{id}`
- `backend/app/api/health.py`：公开的 `/api/v1/health`，不依赖身份上下文，供容器健康检查使用
- `backend/migrations/versions/0001_chat_memory.py`：聊天与记忆表迁移

前端：

- `frontend/src/services/sse.ts`：增量 UTF-8 解码与 SSE 分帧
- `frontend/src/services/api.ts`：接口封装与事件类型校验
- `frontend/src/stores/chat.ts`：会话状态、流式追加、停止、恢复
- `frontend/src/views/WorkbenchView.vue`：聊天工作台

## 关键行为

- MySQL 是事实来源；Redis 只是可重建的近期上下文缓存。
- 首次发消息前显式创建会话；每次发送携带 `client_request_id`。
- 同一会话同一时刻只接受一个运行，冲突返回 `CONVERSATION_BUSY`；相同 `client_request_id` 幂等处理。
- SSE 事件名与 JSON `type` 一致；`done` 只在最终数据库提交后发送。
- 连接中断时保存已生成的部分文本并标记中断；失败或中断的轮次不进入后续模型上下文。
- 断线后前端查询运行快照和历史，不自动重放 POST。
- 应用启动不自动建表，必须执行 Alembic 迁移。

## 验证命令与结果

2026-12-07，在本机离线环境执行：

```powershell
& "D:\condaenv\campus-smart\python.exe" -s -m pytest backend\tests -q
```

结果：`59 passed, 2 skipped`。跳过的两项是需要 `TEST_MYSQL_URL`、`TEST_REDIS_URL` 的真实外部集成用例。本轮新增 24 个后端回归用例（含参数化场景）。

```powershell
cd frontend
npm test
npm run build
```

结果：前端 `7 passed`；生产构建成功（仅有 chunk 体积提示）。

后端测试使用独立 SQLite 和可注入的模型/缓存替身，不连接用户的 MySQL、Redis 或付费模型。

## 2026-12-07 当时限制与后续（历史）

- 本轮未连接真实 MySQL、Redis 和模型；启动不执行迁移、不自动建表，迁移需单独运行。
- token 使用保守估算，模型专用 tokenizer 与聚合监控留待后续。
- 未实现 RAG、arXiv 检索、Agent 工具调用、复杂多 Agent 编排和跨会话长期记忆。
- 前端 `X-Demo-User-Id` 仅开发环境可用，正式环境需要统一认证。
- 真实联调：在 `.env` 填写配置、执行 `alembic upgrade head`，再按 README 启动。

## 2026-12-07 设计一致性修正

- 更新过时状态和 Redis 运行位置，明确首版计数和观测边界。
- 近期完整轮次优先于摘要；摘要放不下时整体省略。
- 模型暂停时仍定时保存检查点，退出时取消读取并关闭流。
- 成功后刷新最新缓存，命中原子续期；缓存失败不改变回答成功状态。
- 最终写入错误统一 RESULT_PERSIST_FAILED，模型错误脱敏分类且不自动重试。
- 回归覆盖上述行为及权限、依赖失败与日志正文保护；完整验证结果见设计文档第 12 节。
