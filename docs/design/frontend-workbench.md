# 前端工作台设计

2026-12-21 MCP/学术增量已实现、默认关闭：论文来源卡、五意图路由v2及metadata v5三形态解析已接入；保留四answer_mode，学术经auto进入。显示实际版本/作者/日期/短摘录和摘要依据，断流后只GET恢复。59项前端测试与生产构建通过，浏览器端到端未验。 见 [实施记录](../implementation-mcp.md)、[MCP设计](mcp-tools.md) 和 [学术设计](academic-agent.md)。下文原阶段范围保持历史含义。

2026-12-21统一检索活动operation=retrieve已接入，显示“检索记忆”；兼容query_history的“查询对话记录”和read_source的“查看历史原文”。解码拒绝关键词/时间等过滤条件、原文、来源ID、评分、游标等额外字段。流式事件、历史与运行快照共用投影并按activity_id去重，恢复仅GET，不重放检索。Agent主动生成工具参数，无新增确认弹窗；用户仍可从长期记忆详情进入本人来源会话。见 [统一检索契约](unified-memory-retrieval.md)。

2026-12-17 三级记忆界面已实现：折叠MemoryPanel支持列表、详情、来源对话、偏好更正、删除和API错误。自动偏好无确认弹窗，允许为空；memory_status与memory_activity恢复安全活动，默认不展开正文。删除长期记录不等于删除聊天历史。见 [技术方案](three-level-memory.md#9-管理-api活动与前端) 和 [实施记录](../implementation-three-level-memory.md)。

2026-12-17 M2a已实现、默认关闭：Planner分批规划/复评/合并与有界重规划、子Agent统一结构化ReAct、可信结果/证据和跨批绑定；新增metadata v4、批次/步骤SSE与0006审计。旧显式/单目标与M1继续兼容。实际模块、接口投影、验证与限制见 [设计](planner-react-orchestration.md) 和 [实施记录](../implementation-planner-react.md)。代码默认关闭不等于本机未启用：本机数据库已于2026-12-18升级至0007，用户当前配置已开启M2a并反馈简单试用可用；默认值、磁盘配置与验收范围见 [交接](../HANDOFF.md)。三级记忆已实现、默认关闭；源码和本机库均0007，见 [实施记录](../implementation-three-level-memory.md)。

2026-12-16 多 Agent M1 已实现：一次 auto 请求，按规划/任务 SSE 与 metadata v3 展示任务状态、部分成功及安全错误，按 task_id 分组来源和工具。子文本完整校验后发布任务结果，父正文按计划顺序汇总；刷新/断流通过 GET 恢复，不重发 POST。真实预览经授权 API 恢复并分别确认。组件编译渲染与状态/确认交互测试通过，本轮未运行浏览器端到端。见 [技术设计](multi-agent-orchestration.md) 与 [实施记录](../implementation-multi-agent.md)。

2026-12-16 已实现增量：新增可选“自动”模式，初始仍 chat。支持 routing_result/agent_start，区分旧 KnowledgeMetadata 和 auto metadata v2，恢复能力/执行状态、嵌套来源与预览引用；M1 开关关闭时 auto 多意图显示拆分提示，状态未执行。业务 Agent 产生的预览仍从当前会话授权 API 读取并独立确认，聊天失败后也可恢复已保存预览。详细时序、事件校验与验收见 [专业 Agent 与自动聊天设计](specialist-agents-and-auto-chat.md)，实现顺序见 [计划](../superpowers/plans/2026-12-16-specialist-agents-auto.md)。实现与测试见 [实施记录](../implementation-specialist-agents-auto.md)；本轮未重新运行浏览器验收。

2026-12-15 请求失败处理：JSON API 的空响应、截断 JSON 或无效响应结构统一转为 ApiError，不向页面暴露浏览器解析异常或原始响应正文。非成功 HTTP 响应缺少合法 JSON 错误时显示服务不可用提示；成功 HTTP 响应缺少 data/error 结构时报告响应无效，不当作空数据成功。合法后端错误继续保留 code/message/details。聊天和业务共用此处理，不自动重放 POST。

2026-12-15 阶段 5：导航“我的预约”“账单中心”接入 BusinessPanel 表单/查询/预览/确认/取消/结果列表。校园服务聊天结束或恢复后读取当前会话预览，展示完整场馆/日期/时段或账单类型/金额/截止日期，确认只发送 preview_id/confirmed/idempotency_key。重复点击合并在途请求，主动重试复用同一预览 key；刷新只 GET。前端校验预览字段、显示 API 错误，切换会话清除旧卡片并拒绝迟到结果。业务表单可独立于模型使用。确认卡片替代早期弹窗设计。

2026-12-15 阶段 4：增加“校园服务”模式和模拟查询说明，支持场馆/空闲时间/本人账单。ToolCalls 显示名称、运行/成功/失败/拦截/中断、耗时和安全错误文本；不展示完整参数或私人结果正文。Pinia 按 tool_call_id 关联开始与结果，拒绝状态不合法或无对应调用的结果。历史和快照从 tool_calls 恢复，不重发查询或生成请求。

2026-12-15 3C：校验 retrieval_result 可选 needs_clarification 布尔值及固定 degraded_steps 枚举；非空降级列表保存到消息 metadata，历史/快照恢复。澄清以正常助手追问显示；不展示原始改写问题、模型分数或内部耗时。

2026-12-08：RAG 3A 增加“普通对话 / 校园资料”选择，发送时固定本轮模式。`retrieval_result` 展示候选证据，done 后以 cited_source_ids 标记实际引用；历史与运行快照恢复消息 metadata。来源卡片按需读取片段正文并显示错误，正文纯文本渲染，来源链接仅允许无凭据的 http/https。流未完成的来源显示待确认，停止或切换会话继续使用既有恢复规则。

Vue 3 工作台包含会话列表、聊天区、工具状态卡片、来源引用、业务确认卡片及预约/账单区域。当前只有 /workbench 工作台路由，预约/账单是同一页面内的 BusinessPanel 分区，没有独立 URL；会话 ID 同步到 ?conversation= 并以 localStorage 恢复。Pinia 保存会话与业务状态，API 客户端统一处理 SSE、错误和演示用户上下文。2026-12-16 已实现独立意图路由 API，当前页面不调用该接口；工作台可选择 auto，由聊天服务内部分类，单目标执行专业Agent，多目标按开关进入M1/M2a或拆分，前端不预先调用独立路由接口。

历史状态（2026-12-08）：当时只有会话列表、聊天区、模式选择和来源引用。工具状态卡片及业务页面已在阶段 4/5 补齐，以本文最新增量为准。

聊天区按 SSE 事件增量更新；预约/账单 preview 以可核对卡片展示，只有用户点击确认才调用 confirm。聊天前创建会话并保存 conversation_id，每次发送携带 client_request_id。accepted 绑定后端消息与运行 ID，done 表示回答已持久化；断线后查询运行快照与历史，不自动重新发送生成请求。具体事件与恢复规则以 [聊天与记忆设计](chat-and-memory.md) 为准。

2026-12-21画像增量：面板显示每五次摘要自动总结偏好，开放类别显示其key并可编辑/删除；安全活动profile显示“整理用户画像”。空画像可正常完成，不弹提取确认，详见 [画像设计](profile-memory-cadence.md)。
