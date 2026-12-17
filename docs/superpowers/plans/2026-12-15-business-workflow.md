# 场馆与账单闭环 Implementation Plan

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

> 历史执行计划，阶段 5 已完成；阶段 6 默认交付与真实在线功能验收均已有证据。下面执行指令和“下一阶段 6”属于当时上下文，不重新触发任务。当前下一模块见 [HANDOFF](../../HANDOFF.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 完成模拟业务持久化、多轮补全、不可变预览、用户确认、幂等写入及结果展示。

**Architecture:** BusinessWorkflowService 与 BusinessRepository 共用 SQL 事务；查询通过可替换适配器供 HTTP 与 Agent 共用。模型仅查询及准备预览，确认只由用户界面显式发起。预览/结果/审计事务一致，数据库锁及唯一约束保护并发。

**Tech Stack:** FastAPI、Pydantic、SQLAlchemy async、Alembic、MySQL/SQLite、Vue 3、Pinia、TypeScript。

**Spec:** docs/design/venue-and-billing-tools.md，阶段 5 实施契约。

## Global Constraints

- 所有接口使用 /api/v1、snake_case、稳定错误信封，身份使用 user_context。
- 写操作必须先预览、再由用户明确确认，并使用幂等键；不得无条件重试。
- 数据库结构只通过 Alembic 迁移修改。
- 保留既有未提交 RAG/工具实现；本轮原目录顺序执行，无提交、部署或子 Agent。
- 正式质量测评继续后置；真实供应商认证单独记录。

## Task 1：持久化业务与确认事务

**Files:** models/business.py、repositories/business.py、schemas/business.py、services/workflow.py、adapters/business.py、migrations/versions/0004_business.py、tests/test_business_api.py。

**Interfaces:** prepare(user, kind, fields, conversation_id=None, context=None, reset=False) -> preview 或 missing_fields；confirm(user, kind, ConfirmRequest) -> 结果；cancel/get/list_previews 按用户过滤。

- [x] 写失败测试并运行：预览无结果、确认成功、跨连接重读、重复 key、key 冲突、过期/取消/他人预览、抢占冲突、非法日期/金额、外部数据库失败。
- [x] 实现模型、0004 迁移、SQL 适配器和事务服务。确认使用锁/唯一约束，结果与 business_events 同事务提交。
- [x] 迁移升级/回退、MySQL 离线 DDL 通过；增加审计失败整体回滚及锁定读取刷新回归。

## Task 2：HTTP 与 Agent 多轮预览

**Files:** api/demo.py、main.py、services/tools.py、services/agent.py、schemas/tools.py、tests/test_app.py、tests/test_business_api.py、tests/test_business_tools.py。

**Interfaces:** POST preview 完整参数；POST confirm 仅 preview_id/confirmed=true/idempotency_key；GET business/previews、reservations；preview 工具接受可选槽位并返回 missing_fields。

- [x] 先写失败测试：旧确认正文被拒、他人 404、缺字段追问、跨轮草稿保留、确认工具被拦截、SSE 审计恢复。
- [x] 注册三个新工具，提示强调按钮确认；接通统一 SQL 服务和路由，预览输出也严格类型校验。
- [x] HTTP/工具/Agent 回归、两轮真实后端 SSE 链路通过，断言确认前后实际业务数据。

## Task 3：前端预览确认与业务中心

**Files:** services/business.ts、stores/business.ts、components/BusinessPanel.vue、views/WorkbenchView.vue、components/ToolCalls.vue、tests/business.test.ts。

**Interfaces:** store.load/preview/confirm/cancel；预览确认前无 POST confirm；同预览重试复用 key；错误可见；加载不重放写入。

- [x] 先写失败测试：预览和确认分离、重复点击只发一个请求、失败/主动重试、恢复只查询、切换会话拒绝迟到响应。
- [x] 实现完整字段展示、表单、查询、预览取消和结果；聊天结束读取预览。
- [x] 前端 20 passed，TypeScript 与生产构建通过；Chrome 实际业务操作通过。

## Task 4：完整验证与进度更新

**Files:** docs/PRD.md、docs/ROADMAP.md、docs/design/*、docs/implementation-business.md、README.md。

- [x] 最终后端全量 264 passed, 3 skipped（701.81 秒），目录 .data/test-tmp/business-full-final；前端 20 passed、构建和 git diff --check 通过。
- [x] 独立迁移 SQLite/Chrome 验证完整业务和刷新读取；开发 MySQL 仅迁移及只读检查。另建随机独立 *_test MySQL 库验证并发/幂等/权限/预览失效，完成后清理临时库。
- [x] 已更新 PRD/ROADMAP/设计/README，implementation-business.md 记录运行方式、命令、结果、限制与下一阶段 6；未做正式测评、提交、推送或部署。
