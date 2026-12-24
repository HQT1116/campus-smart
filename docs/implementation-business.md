# 场馆与账单闭环实施记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

更新日期：2026-12-15。阶段 5 SQL 模拟业务、多轮补全、预览/明确确认、幂等和恢复已完成；阶段 6 默认交付及真实在线功能验收已通过，见 [交付记录](implementation-delivery.md) 和 [在线记录](implementation-online.md)。下一模块为三级记忆，正式质量测评继续后置。

## 使用方式

在已配置的 campus-smart 环境执行迁移并重启后端，前端启动方式沿用 README：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini upgrade head
& 'D:/condaenv/campus-smart/python.exe' -s -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
npm --prefix frontend run dev
```

本机开发 MySQL 已升级到 0004_business，新增六张业务表并初始化 gym-a（东区体育馆）、court-b（网球场 B）。无需新增 .env 配置，沿用 MYSQL_URL。直接表单不依赖模型/Redis；自然语言校园服务仍需 AGENT_ENABLED=true 和有效模型配置。

前端“我的预约”选择场馆、日期和一个时段，先查空闲时间，再生成预览，核对后点“确认模拟预约”。“账单中心”填写类型、金额、截止日期，生成预览后点“确认创建模拟账单”。预览可取消，有效期 10 分钟。已确认记录在刷新/重启后恢复。

聊天选择“校园服务”，例如先说“帮我准备体育馆预约”，补充日期和 18:00–19:00 后生成预览；或“创建场馆费用账单”，继续提供金额和截止日期。Agent 调用 preview 工具保存字段，草稿按 user/conversation/kind 存 SQL，reset=true 开始新业务，确认后清空草稿。用户说“确认”仅引导点击卡片按钮。

## 接口与事务

- POST /reservations/preview：venue_id、date、start_time、end_time，可选 conversation_id。POST /bills/preview：bill_type、amount、due_date，可选 conversation_id。
- 返回 preview_id、kind、conversation_id、status、完整 fields、result、simulated=true、created_at/expires_at（UTC ISO）。修改参数生成新快照，取消同一会话/类型旧待确认预览。预览不占时段、不创建业务结果。
- POST /reservations/confirm 或 /bills/confirm：正文仅 preview_id、confirmed=true、idempotency_key。额外业务/身份字段、缺少确认、false、数字 1 均拒绝。旧内存正文不再兼容。
- GET /reservations、GET /bills 返回本人列表；GET /business/previews 可按 conversation_id 过滤，GET /business/previews/{id} 恢复状态/结果，POST /business/previews/{id}/cancel 取消。列表最近 100 条。

确认按会话（如有关联）→预览→场馆的顺序锁定，锁定读取强制刷新 SQLAlchemy 已加载状态。MySQL 用行锁；SQLite 用 BEGIN IMMEDIATE。重新校验所有者、类型、过期、字段和时段，预约唯一约束保护 venue/date/start_time。结果、预览 confirmed 状态及 business_events 同事务提交，审计失败整体回滚，无写入自动重试。

同 owner/key/preview 重复确认返回同结果；key 换预览/类型返回 IDEMPOTENCY_CONFLICT；已确认预览换 key 返回 PREVIEW_ALREADY_CONFIRMED。唯一约束竞争后只读取已提交结果，不重试写操作。响应中断时先刷新核对；当前页面主动重试复用同预览 key。重载不自动确认，已提交结果从预览恢复。

私人预览不存在或归属不符统一 404；禁止正文 user_id，HTTP 与工具共用服务端身份和业务服务。演示身份沿用既有约定，正式环境拒绝演示身份，公开部署前需正式认证。

## 规则、工具与审计

预约按 Asia/Shanghai 校验日期，不接受过去日期，仅支持 18:00–19:00、19:00–20:00 单时段。账单支持 facility_fee、utilities、other；金额大于零、不超过 100000、最多两位小数，截止日期不得早于当天。SQL 使用 Numeric(12,2) 保存金额。

六个工具为 list_venues、check_availability、list_bills、list_reservations、preview_reservation、preview_bill。confirm_* 不在白名单。输入和预览输出均类型校验，沿用步数/次数/超时/结果字节预算及 SSE 安全状态。模型失败或取消时已保存的草稿/预览可查询恢复，未确认则无预约/账单。

tool_calls 只存字段名/大小/数量；business_events 存 action/kind/preview_id/result_id。业务数据在业务表按所有者保护，日志不记录正文、金额明细、完整提示词或密钥。前端预览只从授权 HTTP 查询取得，不放入工具状态事件。

## 验证记录

新增 test_business_api.py、test_business_tools.py、test_business_chat.py、frontend/tests/business.test.ts，先验证失败后实现。覆盖持久化、过期/取消、重复/并发确认、时段争抢、幂等冲突、权限、数据库失败、审计失败回滚、锁定读取缓存、多轮草稿与重置、工具输出校验、SSE/历史、前端错误/重复点击/切换会话及迟到请求。

最终后端全量 **264 passed, 3 skipped, 7 warnings**（701.81 秒），包含全部类型/缓存边界修复。跳过两项未配置的专用聊天 MySQL/Redis 测试及一项 Windows 符号链接权限测试；警告为一项故意无效的 Embedding 测试数据序列化及六项既有 Chroma legacy config 提示。前端 **20 passed**，TypeScript/生产构建通过（5.77 秒），仅保留既有大 bundle 提示。git diff --check 通过。

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --basetemp .data/test-tmp/business-full-final --tb=short
npm --prefix frontend test
npm --prefix frontend run build
git diff --check
```

真实 Chrome + Vite + FastAPI + Alembic 独立 SQLite：账单预览无结果、按钮确认、可用性查询、预约预览无结果、预约按钮确认、刷新恢复共 6 个场景通过，运行时异常 0。记录/截图在忽略目录 .data/business-smoke/browser-result.json、bill-confirmed.png、reservation-restored.png。模型 HTTP 替身另验证两轮补全→SSE→预览→用户确认→本人查询/历史的真实后端链路。

临时独立 MySQL 库完成升级：并发预约仅一方成功、同预览并发确认只创建一个账单、私人资源隔离、参数改变后旧预览失效，共 4 场景通过（36.75 秒），测试库已清理，记录 .data/business-smoke/mysql-result.json。开发库仅迁移/只读检查，无测试预约和账单。此前专用聊天 MySQL/Redis 自动化环境仍单独验收，本轮业务 MySQL 不能替代 Redis 验收。

## 已知限制

2026-12-15 后续真实在线验收：预约/账单两轮槽位补全、预览、文字不确认、独立 HTTP 确认、重复确认、身份隔离及确认后自然语言查询均通过；最终回复内部标记问题已修复，并在用户充值后的完整在线复验通过。9 组场景及 15 次响应的内容核对见 [在线记录](implementation-online.md)。下段保留本阶段原始验证边界，不表示最新供应商状态。

当前限制：模拟业务未接真实校园系统，未实现实际支付、预约取消/退款或场馆管理。首版两个固定时段、最近 100 条列表；预览取消不等于取消已确认预约。表单业务可独立使用。Agent 决策 token 尚未合并进最终文本 usage，正式测评和性能优化继续后置。阶段 5 当时未调用付费模型，之后已补齐真实在线验收，不能将当时的 MODEL_AUTH_ERROR 当作当前阻塞。

本轮未提交、推送或部署，保留既有 RAG/工具未提交改动。
