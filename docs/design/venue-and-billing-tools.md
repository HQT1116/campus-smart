# 场馆与账单工具设计

2026-12-21 MCP/学术增量已实现、默认关闭：venue四工具和billing两工具已通过独立MCP Server提供；复用原领域/工作流服务。平台网关管准入/预算/审计，Server最终校验归属；预览同事务关联准确tool_call_id，丢响应读SQL，confirm仍仅用户独立HTTP。 见 [实施记录](../implementation-mcp.md)、[MCP设计](mcp-tools.md) 和 [学术设计](academic-agent.md)。下文原阶段范围保持历史含义。

2026-12-20现状：M2a与三级记忆均已实现，代码默认关闭。Planner分批规划/复评/合并、子Agent结构化ReAct、可信结果与跨批绑定见 [设计](planner-react-orchestration.md) 和 [实施记录](../implementation-planner-react.md)。本机数据库已于2026-12-18备份迁移至0007；跨会话情景/可选偏好、主动搜索及命中后原文回查见 [三级记忆设计](three-level-memory.md)。私人记忆不作公共证据、业务参数绑定或确认。磁盘配置、启动阻塞与真实验证范围以 [交接](../HANDOFF.md) 为准。

2026-12-16 多 Agent M1 已实现，默认关闭：每类业务 Agent 最多一个任务，避免同一 (conversation_id, kind) 草稿混写；场馆与账单可独立并行。工具审计含服务端 task_id，预览校验匹配任务；回答失败后仍按成功审计恢复已保存预览。Planner/聊天不能确认预览，每份由用户分别确认并使用独立幂等键。M1引入0005，本机库现为0006；M2a还按持久化状态恢复预览，不能重放prepare；见 [技术设计](multi-agent-orchestration.md) 和 [实施记录](../implementation-multi-agent.md)。

## 阶段 5 实施契约（2026-12-15）

业务改为 SQL 持久化的模拟服务，使用 Alembic 0004_business 建表并初始化 gym-a/court-b 两个场馆。预约仅支持 18:00–19:00、19:00–20:00 两个单独时段；日期按 Asia/Shanghai 校验，禁止过去日期。账单类型为 facility_fee、utilities、other，金额大于零、不超过 100000 元且最多两位小数，截止日期不得早于当天。服务层处理校验和状态转换，数据库适配器/仓储处理存取与锁。

Agent 增加 list_reservations、preview_reservation、preview_bill。两个 preview 工具允许部分字段，按服务端 user/conversation/kind 保存草稿并返回 missing_fields；reset=true 清空旧槽位。参数齐全才创建不可修改的预览快照，状态 pending_confirmation、有效期 10 分钟。预览不占用场馆、不创建预约或账单。预览参数改变必须生成新快照并取消同一草稿旧的待确认预览。对话历史仅辅助理解，精确槽位由 SQL 草稿保存；确认成功后清空对应草稿。

**确认授权来自用户点击前端确认按钮**。confirm_reservation/confirm_bill 不提供给模型，模型输出、“确认”文字、历史消息或工具参数都不能授权写入。前端展示服务端预览的全部业务字段，再 POST /reservations/confirm 或 /bills/confirm，正文仅包含 preview_id、confirmed=true、idempotency_key；旧的直接提交业务参数接口返回参数错误。确认可独立于模型使用，模型认证失败不阻塞表单业务流程。

确认在一个事务内验证所有者、类型、状态、有效期和幂等键，重新检查场馆时段并创建结果及业务审计。关联会话时先锁会话，再锁预览和场馆，与草稿更新保持锁顺序；预约另有唯一时段约束，并发抢占仅一方成功。相同 owner/key/preview 重复确认返回同一结果；同 key 换预览或类型返回 IDEMPOTENCY_CONFLICT，同一预览换 key 返回 PREVIEW_ALREADY_CONFIRMED。事务失败回滚预览、结果及审计，不自动重试写操作。

新增 GET /reservations、GET /business/previews（可按 conversation_id 过滤）、GET /business/previews/{preview_id}、POST /business/previews/{preview_id}/cancel。预览/结果只返回本人数据，不返回 user_id。私人预览不属于用户时统一 404。列表最多返回最近 100 条；前端显式刷新，不自动重放确认。预览重读可恢复 confirmed/result，响应丢失后由用户主动重试相同幂等键或刷新核对。

直接 HTTP preview 要求完整业务字段，可选 conversation_id；Agent 部分参数补全仅在有归属校验且活动的聊天运行内执行。工具审计继续只保存字段名/大小/数量；新增 business_events 在同一业务事务保存 action/kind/preview_id/result_id，不保存私人正文。前端在校园服务对话后显示待确认预览，并提供我的预约、账单中心的表单、查询、取消和结果展示。

工具分为查询和写入。查询可有限超时/重试；写入必须经过 preview/confirm、权限检查、业务校验和幂等键，不得无条件重试。

Agent 工具提供 list_venues、check_availability、list_reservations、list_bills、preview_reservation、preview_bill；确认仅由用户 HTTP 操作触发。工具记录名称、参数摘要、耗时、状态和错误类型；业务事件与确认结果同事务提交。

首版数据为模拟存储，接口和服务层不依赖前端页面，后续可替换为真实校园系统适配器。

阶段 4 历史：首批三个只读工具使用内存模拟。阶段 5 已按本文首节替换为持久化服务，查询输出不带 user_id/created_at，重启保留数据。历史见 [工具实施记录](../implementation-tools.md)。

2026-12-08 的内存 HTTP 接口现已替换；旧直接提交业务参数的 confirm 正文返回 VALIDATION_ERROR，必须先创建持久化预览。
