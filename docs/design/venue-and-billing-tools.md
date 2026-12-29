# 场馆与账单模拟业务

领域服务 BusinessQueryService/BusinessWorkflowService，仓储 BusinessRepository，SQLBusinessAdapter 适配数据。HTTP 表单可脱离模型使用；自然语言业务还需 AGENT_ENABLED。MCP 场馆四工具和账单两工具复用同一服务，不复制另一套业务状态。

## 业务规则与事务

业务改为 SQL 持久化的模拟服务，使用 Alembic 0004_business 建表并初始化 gym-a/court-b 两个场馆。预约仅支持 18:00–19:00、19:00–20:00 两个单独时段；日期按 Asia/Shanghai 校验，禁止过去日期。账单类型为 facility_fee、utilities、other，金额大于零、不超过 100000 元且最多两位小数，截止日期不得早于当天。服务层处理校验和状态转换，数据库适配器/仓储处理存取与锁。

Agent 增加 list_reservations、preview_reservation、preview_bill。两个 preview 工具允许部分字段，按服务端 user/conversation/kind 保存草稿并返回 missing_fields；reset=true 清空旧槽位。参数齐全才创建不可修改的预览快照，状态 pending_confirmation、有效期 10 分钟。预览不占用场馆、不创建预约或账单。预览参数改变必须生成新快照并取消同一草稿旧的待确认预览。对话历史仅辅助理解，精确槽位由 SQL 草稿保存；确认成功后清空对应草稿。

**确认授权来自用户点击前端确认按钮**。confirm_reservation/confirm_bill 不提供给模型，模型输出、“确认”文字、历史消息或工具参数都不能授权写入。前端展示服务端预览的全部业务字段，再 POST /reservations/confirm 或 /bills/confirm，正文仅包含 preview_id、confirmed=true、idempotency_key；旧的直接提交业务参数接口返回参数错误。确认可独立于模型使用，模型认证失败不阻塞表单业务流程。

确认在一个事务内验证所有者、类型、状态、有效期和幂等键，重新检查场馆时段并创建结果及业务审计。关联会话时先锁会话，再锁预览和场馆，与草稿更新保持锁顺序；预约另有唯一时段约束，并发抢占仅一方成功。相同 owner/key/preview 重复确认返回同一结果；同 key 换预览或类型返回 IDEMPOTENCY_CONFLICT，同一预览换 key 返回 PREVIEW_ALREADY_CONFIRMED。事务失败回滚预览、结果及审计，不自动重试写操作。

新增 GET /reservations、GET /business/previews（可按 conversation_id 过滤）、GET /business/previews/{preview_id}、POST /business/previews/{preview_id}/cancel。预览/结果只返回本人数据，不返回 user_id。私人预览不属于用户时统一 404。列表最多返回最近 100 条；前端显式刷新，不自动重放确认。预览重读可恢复 confirmed/result，响应丢失后由用户主动重试相同幂等键或刷新核对。

直接 HTTP preview 要求完整业务字段，可选 conversation_id；Agent 部分参数补全仅在有归属校验且活动的聊天运行内执行。工具审计继续只保存字段名/大小/数量；新增 business_events 在同一业务事务保存 action/kind/preview_id/result_id，不保存私人正文。前端在校园服务对话后显示待确认预览，并提供我的预约、账单中心的表单、查询、取消和结果展示。

工具分为查询和写入。查询可有限超时/重试；写入必须经过 preview/confirm、权限检查、业务校验和幂等键，不得无条件重试。

Agent 工具提供 list_venues、check_availability、list_reservations、list_bills、preview_reservation、preview_bill；确认仅由用户 HTTP 操作触发。工具记录名称、参数摘要、耗时、状态和错误类型；业务事件与确认结果同事务提交。

首版数据为模拟存储，接口和服务层不依赖前端页面，后续可替换为真实校园系统适配器。


## 草稿、预览、结果的区别

BusinessDraft 用于多轮槽位，按服务端 user/conversation/kind 隔离；BusinessPreview 是完整不可变快照；Reservation/Bill 是确认后结果。预览不是时段锁，也不是结果，取消预览不能取消已确认预约。当前没有真实支付、缴费核销、预约取消/退款和场馆管理。

Agent 部分槽位输入只允许有授权且活动的聊天运行；HTTP preview 要求完整字段，可选 conversation_id 也要归属校验。参数改变取消旧待确认快照，不能在前端改卡片后沿用旧 preview_id。M2a 子任务缺槽位直接产生澄清报告，不用 preview 写入来试探参数；每父 run 同类预览最多一次，失败不返还额度。

确认锁顺序为会话（若有关联）→预览→场馆，MySQL 行锁并强制刷新已加载状态；SQLite 测试用 BEGIN IMMEDIATE。预约的 venue/date/start_time 唯一约束处理抢占；业务结果、预览 confirmed 和 business_events 同事务提交，审计失败全部回滚。竞争后可读已提交结果，不重新执行写入。

## HTTP 与前端

预约 preview 输入 venue_id/date/start_time/end_time；账单 preview 输入 bill_type/amount/due_date。金额 HTTP 单位为元，数据库 Numeric(12,2)；运行时可信账单输出 amount_cents 是整数分，不能混用。confirm 仅 preview_id/confirmed=true/idempotency_key；false、数字1、旧字段正文及 user_id 均拒绝。

预览响应有 preview_id/kind/conversation_id/status/fields/result/simulated/created_at/expires_at。前端 BusinessPanel 展示全字段，双击合并在途请求；同预览主动重试复用原 key。刷新/聊天结束/断流恢复都只 GET；不要自动重发预览或确认。切换会话清旧卡并拒迟到结果。

本人资源不存在或越权统一404；列表最多100条。查询可有限恢复，写入只在明确授权和幂等保障下进行。模型/记忆/历史说“确认”不授权；没有 confirm_* 模型工具。

## 验证

test_business_api/tools/chat 与前端 business 测试覆盖日期金额、缺槽/重置、过期取消、重复及并发确认、时段竞争、身份隔离、审计失败回滚、响应丢失和刷新恢复。真实 MySQL 与浏览器验证属于有日期的历史记录，不能从当前静态文档推定运行环境已升级，见 [验证记录](../implementation.md)。
