# 专业 Agent 与单意图自动聊天设计

2026-12-21 MCP/学术增量已实现、默认关闭：第五个academic_agent已实现，工具仅search_papers/get_paper，首版检索/摘要阅读/摘要比较；四Server经应用内网关调用。四answer_mode保持，学术由auto进入；新路由v2/metadata v5独立读取，旧v1–v4严格保持。 见 [实施记录](../implementation-mcp.md)、[MCP设计](mcp-tools.md) 和 [学术设计](academic-agent.md)。下文原阶段范围保持历史含义。

2026-12-20现状：M2a与三级记忆均已实现，代码默认关闭。Planner分批规划/复评/合并、子Agent结构化ReAct、可信结果与跨批绑定见 [设计](planner-react-orchestration.md) 和 [实施记录](../implementation-planner-react.md)。本机数据库已于2026-12-18备份迁移至0007；跨会话情景/可选偏好、主动搜索及命中后原文回查见 [三级记忆设计](three-level-memory.md)。私人记忆不作公共证据、业务参数绑定或确认。磁盘配置、启动阻塞与真实验证范围以 [交接](../HANDOFF.md) 为准。

更新日期：2026-12-17（原单目标/路由设计正文保留2026-12-16阶段边界）。状态：**四专业 Agent 与单意图 auto 已实现**。用户在设计确认后要求实现代码；实现、验证和限制见 [实施记录](../implementation-specialist-agents-auto.md)。本单目标阶段由用户选定多意图提示拆分；后续 M1 的启用行为见下文增量。实施步骤见 [开发计划](../superpowers/plans/2026-12-16-specialist-agents-auto.md)。

当前源码提供 chat/knowledge/tools/auto 四种模式和独立只读路由。用户当前配置已开启M2a并反馈简单试用可用；本文主要描述单目标阶段，当前状态/验收见交接。

后续 [多 Agent 技术设计](multi-agent-orchestration.md) 与 [计划](../superpowers/plans/2026-12-16-multi-agent-orchestration.md) 对应 M1 已实现，见 [实施记录](../implementation-multi-agent.md)。开启新开关后执行 Planner、独立并行、部分失败和 metadata v3；已提取共用 AgentExecutor 与只读记忆快照，保留结果/来源/工具校验。本文以下保留单目标基线契约，涉及“多意图拆分”“不新增迁移/0004”仅适用于该历史阶段及新开关关闭路径；当前代码head为0006_agent_steps；M2a跨批依赖已实现且默认关闭，M2b同批复杂DAG仍后置。

## 1. 目标、取舍与范围

把现有普通聊天、RAG、受控业务工具包装为四个具有统一接口和明确权限的专业 Agent，由聊天服务在一次运行中完成“接受请求 → 分类 → 单目标执行 → 持久化回答 → SSE 完成”。专业 Agent 是应用内能力边界，不要求独立进程、独立模型或新增框架。

方案比较：

| 方案 | 特点 | 结论 |
| --- | --- | --- |
| 服务端注册表 + 单目标执行器 | 复用现有能力；权限、幂等和 SSE 有统一归属；一次运行可单独验收 | 本阶段采用 |
| 前端先调独立路由，再按结果提交聊天 | 两次请求之间上下文可能变化；客户端需协调重复分类和模式；路由结果不能作为授权 | 保留独立调试接口，聊天不采用此链路 |
| 同时引入任务规划及多 Agent 图执行 | 需额外约定任务拆分、依赖、部分失败和汇总，扩大本阶段范围 | 下一阶段另行设计 |

本阶段交付：

- general_agent、knowledge_agent、venue_agent、billing_agent 及静态注册表。
- 类型化执行上下文、Agent 事件和结果；服务端工具子集限制。
- POST /api/v1/chat/stream 新增可选 answer_mode=auto；后端完成分类和执行。
- 路由澄清、多意图拆分提示、失败与中断处理；消息历史/运行快照恢复。
- 工作台新增“自动”模式，显示所选能力与执行状态，复用资料来源、工具状态和预览确认卡片。

不包含：多 Agent 执行、任务规划/并行/汇总、自动补偿、动态 Agent/Skill、MCP、LangGraph、跨会话记忆、正式认证和正式质量测评。单个业务 Agent 内的现有受控工具循环继续复用。

## 2. 现有代码与职责调整

| 当前入口 | 可复用内容 | 本阶段调整 |
| --- | --- | --- |
| services/intent.py | 已有四类分类、上下文预算、超时及确定性路由 | 原协议保留，由 auto 直接调用服务；不经应用内部 HTTP |
| services/chat.py | 接受运行、SSE 队列、文本检查点、完成事务、取消和恢复 | 仍拥有运行生命周期；将普通生成/RAG 细节提取到专业 Agent，避免在 _produce 增加业务分支 |
| services/memory.py | 服务端记忆、完整轮次、不同模式提示和预算 | 由 Agent 按能力使用，auto 入口只做通用输入检查，目标确定后做对应预算检查 |
| services/agent.py | 有界工具决策、最终文本保护、零自动重试 | 增加服务端不可变工具策略与结构化终态；显式 tools 保留六工具策略 |
| services/tools.py | 固定工具、参数校验、SQL 审计、业务工作流 | definitions 与 execute 都执行同一策略，不能只减少给模型看的工具列表 |
| repositories/chat.py | 归属、运行租约、幂等 v2、metadata 存储 | 接受 auto 时初始化 metadata，增加带租约的执行前检查，持久化完整状态 |
| frontend/services/api.ts、stores/chat.ts | SSE 校验、运行 ID 绑定、快照恢复、会话切换隔离 | 增加 auto 类型与路由/执行状态，区分旧资料 metadata 与新 auto metadata |

已新增 schemas/agent.py、services/agents/ 下的专业封装，以及 services/dispatch.py。main.py 负责装配，API 路由只校验请求和调用服务。无需新增第三方依赖。

## 3. Agent 目录与权限

| Agent | 复用链路 / effective_mode | 工具白名单 | 回答约束 |
| --- | --- | --- | --- |
| general_agent | 普通聊天 / chat | 空 | 不声称已查询私人数据或完成业务操作；校园制度问题交由分类选择 knowledge |
| knowledge_agent | RAG / knowledge | 空 | 校园事实仅基于本次证据，校验引用；资料不足可正常完成，依赖失败保持错误 |
| venue_agent | 受控工具 / tools | list_venues、check_availability、list_reservations、preview_reservation | 只处理场馆；缺槽位追问，预览不代表预约成功 |
| billing_agent | 受控工具 / tools | list_bills、preview_bill | 只处理本人账单；缺槽位追问，预览不代表账单已创建 |

显式 tools 模式继续使用现有六项工具，不能为了新增专业 Agent 缩减原有手动能力。四个专业 Agent 不相互调用，不能修改注册表、工具策略或切换身份。

工具策略为服务端创建的不可变 ToolPolicy，包含 allowed_tools 与专用 system_prompt。ToolExecutor.definitions(policy) 只返回该集合；execute(context, request, emit, *, policy) 在审计开始后、业务访问前再次检查集合。合法注册但超出当前策略的工具同样以 TOOL_NOT_ALLOWED 拦截，记录 blocked；不能调用任何业务适配器或工作流。未知工具名仍安全记录为 unregistered。

身份只来自服务端用户上下文，ToolContext 保留 user_id/conversation_id/run_id。Agent ID 与策略绑定于注册表，不接受请求体、分类模型或工具参数提供 allowed_tools、system_prompt 或 user_id。confirm_reservation/confirm_bill 永远不注册。

## 4. 内部类型与执行协议

以下为应用内协议，使用 Pydantic 约束数据，不直接暴露完整上下文给客户端。

```python
class SpecialistAgent(Protocol):
    agent_id: AgentId
    def stream(self, context: AgentContext) -> AsyncIterator[AgentEvent]: ...

class AgentRegistry:
    def get(self, agent_id: AgentId) -> SpecialistAgent: ...

class SingleAgentDispatcher:
    def stream(self, context: AgentContext, route: IntentRoute) -> AsyncIterator[AgentEvent]: ...
```

AgentContext 为冻结类型：user_id、conversation_id、run_id、user_message_id、assistant_message_id、message、deadline（本进程 monotonic 截止时间）。依赖由构造函数注入；上下文不携带客户端历史、可变注册表或任意服务。deadline 不持久化。

AgentEvent 为以 kind 区分的严格联合：

| kind | payload | 用途 |
| --- | --- | --- |
| text_delta | content：非空字符串 | 增量正文；模型空块不发文本事件 |
| retrieval_result | 既有有界来源、revision、degraded_steps、needs_clarification | knowledge 独有；在正文前发送 |
| tool_start / tool_result | 既有安全 ToolActivity | 复用 SQL 工具审计，不含参数和私人结果正文 |
| completed | result：AgentResult | 恰好一次，且为最后一个事件；不代表 SQL 已提交 |

AgentResult 为严格类型：agent_id、answer_status、model（可空）、usage（可空）、cited_source_ids（默认空）、preview_ids（默认空，最多 4 个）。answer_status 为 answered / insufficient_evidence / needs_clarification / pending_confirmation。完整正文由 ChatService 累积，不在终态复制；来源来自 retrieval_result，必须与最终引用一致。preview_ids 仅包含本轮成功 preview_* 结果产生的引用，不包含完整 fields；实际预览状态仍通过授权业务 API 读取。

结果与事件按能力交叉校验：general 只允许 answered、无来源/预览/工具；knowledge 只允许 answered/insufficient_evidence/needs_clarification、无工具/预览；业务只允许 answered/needs_clarification/pending_confirmation、无检索事件或引用。每个 Agent 的已审计工具事件还必须符合其固定策略，不能由事件载荷扩大权限。所有模型/工具输出按数据处理，不作为新系统规则。

普通回答至少有非空正文；模型必须以 stop 完整结束，length/缺失终止/内部工具标记均按现有错误规则失败。模型块中的 model/usage 汇入终态，usage 仅保留有效非负整数 prompt_tokens/completion_tokens/total_tokens，忽略 SDK 嵌套明细和 null；仅表示本次最终回答流的供应商用量，不冒充分类、摘要和工具决策的总计费数据。

knowledge 无证据时由服务端产生固定正文，返回 insufficient_evidence；检索要求补充信息时为 needs_clarification，均不调用回答模型。有证据时校验 [S1] 等引用非空且全部属于本轮来源，再返回 answered。

业务 Agent 从本轮成功 preview_* 的结构化结果确定 needs_clarification 或 pending_confirmation；同类草稿发生修改时以最后有效预览为准，不从自然语言猜测业务状态。只进行查询或没有预览工具结果时默认 answered；未调用工具时的自然语言追问也按 answered 保存，不增加模型自由状态字段。预览引用须属于当前用户和会话，失败调用不得提供引用。执行器还查 SQL：本轮成功 preview_* 审计的 result_summary.preview_id 与结果一致，预览类型正确、未过期且仍 pending_confirmation。伪造事件不能绕过检查，审计只增加安全 ID。needs_clarification 只来自路由、检索或工具的结构化结果，不能因此伪造预览。

SingleAgentDispatcher 检查事件序列、目标/引用/预览，ChatService 负责输出字节上限与持久化。BusinessAgent 通过有界队列桥接 AgentService.stream，复用同一次工具循环，未增加另一套 stream_events API。已发 completed 后继续出事件、无终态、未知 kind 或非法 payload 返回 AGENT_RESPONSE_INVALID；未知/未注册目标返回 AGENT_TARGET_NOT_AVAILABLE；适配器未预期异常映射为 AGENT_UNAVAILABLE，不泄漏异常正文。已有模型/RAG/工具 AppError 保持其安全 code。

## 5. auto 运行时序

```mermaid
sequenceDiagram
    participant UI as 工作台
    participant Chat as ChatService
    participant SQL as ChatRepository
    participant Route as IntentRoutingService
    participant Agent as 单目标执行器与专业Agent
    UI->>Chat: POST chat/stream，answer_mode=auto
    Chat->>SQL: 校验归属、幂等与并发，创建一次运行
    Chat-->>UI: accepted
    Chat->>SQL: start，校验活动运行及租约
    Chat->>Route: 对当前文本分类一次
    Route-->>Chat: IntentRoute
    Chat->>SQL: 保存路由与执行状态
    Chat-->>UI: routing_result
    alt 单意图
        Chat->>SQL: 执行前再次校验运行活动与租约
        Chat->>Agent: 使用服务端上下文和固定策略
        Chat-->>UI: agent_start
        Agent-->>Chat: 资料/工具状态、文本、类型化终态
        Chat-->>UI: retrieval_result / tool_* / message_delta
    else 澄清或多意图
        Chat-->>UI: message_delta，固定追问或拆分提示
    end
    Chat->>SQL: 正文、metadata、运行终态同事务提交
    Chat-->>UI: done
```

关键规则：

1. 前端只提交一次 chat/stream，不预先请求 intent/route。auto 必须启用 INTENT_ENABLED 且配置聊天模型；不要求未选中的 RAG/业务能力全部可用。模型/路由开关等静态前置错误在接受运行前返回 JSON；资源归属在任何模型或缓存访问前检查。
2. 分类必须在运行创建成功、start 之后进行。已有相同 client_request_id 的请求返回已有运行信息；忙碌会话返回冲突，不分类、不执行 Agent。
3. 直接复用 IntentRoutingService.route；该服务本身仍只读。新建的当前用户/助手消息属于未完成运行，不会被当成 completed 分类历史。
4. 分类仅一次；显式 chat/knowledge/tools 不经过分类。路由完成后先保存摘要，再发 routing_result；前端收到它只表示分类完成。
5. 单意图先检查目标依赖、输入预算与运行租约，再将执行状态存为 running、发 agent_start 并开始执行。目标不存在、服务未启用或预算不足时失败，不改派其它 Agent。
6. clarification 使用路由的固定 clarification_question，保存 completed/needs_clarification，execution.status=skipped；不调用专业 Agent、工具或回答模型。
7. multi_agent 使用固定提示“这个问题包含多个事项。当前自动模式一次处理一个事项，请拆分后分别发送。”，保存 completed/needs_split，execution.status=skipped；保留真实多意图标签，不改成分类歧义，也不先执行列表第一项。
8. 只有最终正文与 metadata 成功提交后发送 done。失败、断开、租约过期继续复用现有生命周期；同一运行不恢复生成、不重新分类、不重放工具。

路由 context_version 是分类时诊断快照。后续 MemoryService 在同一次活动运行内生成摘要可能增加版本，不据此重复分类或误判越权；执行权限依然由会话归属、active_run_id、运行状态和 SQL 租约决定。

## 6. HTTP、幂等与持久化

POST /api/v1/chat/stream 接受：

```json
{
  "conversation_id": "<已有会话 UUID>",
  "client_request_id": "<一次逻辑发送的 UUID>",
  "message": "查一下我的待缴账单",
  "answer_mode": "auto"
}
```

answer_mode 扩展为 chat|knowledge|tools|auto，省略时仍为 chat。前端初始选择也保留 chat，“自动”为新增可选项。本阶段不增加客户端 target_agents、scores、history 或身份字段。

独立 POST /intent/route 保持原协议与 execution_status=not_dispatched，即使聊天已能执行 Agent，该接口仍没有执行副作用。不能把独立决策提交给聊天来跳过服务端分类。

现有 payload_hash_version=2 已包含 conversation_id + 请求 answer_mode + 规范化文本，可直接区分 auto 与显式模式；**不升级指纹版本，不将分类结果或模型版本加入指纹**。同 key 同文本同模式返回 CHAT_REQUEST_RUNNING/FINISHED；模式或文本不同为 IDEMPOTENCY_CONFLICT。v1 仍仅兼容 chat。独立显式重试使用新 key，前端不自动重放 POST。

本阶段不新增表或列、不增加迁移，Alembic head 继续为 0004_business。路由/执行摘要放入已有助手消息 metadata；接受 auto 时与消息创建同事务初始化新结构。显式 knowledge 保留 schema_version=1 的旧 metadata；auto 使用严格 schema_version=2：

```json
{
  "schema_version": 2,
  "answer_mode": "auto",
  "answer_status": "pending",
  "routing": {
    "schema_version": 1,
    "route_type": "single_agent",
    "intents": ["billing"],
    "target_agents": ["billing_agent"],
    "reason_code": "single_intent",
    "source": "llm",
    "elapsed_ms": 680,
    "context_version": 3
  },
  "execution": {
    "agent_id": "billing_agent",
    "effective_mode": "tools",
    "status": "running",
    "elapsed_ms": null,
    "error_code": null
  },
  "knowledge": null,
  "preview_ids": []
}
```

- routing 为 RoutingSummary，分类前为 null；仅保留上例八个字段，遵循既有意图/目标映射约束，不保存分数、完整提示、自由推理或分类原始响应。
- execution 为 ExecutionSummary：agent_id/effective_mode 成对匹配或均为 null，status 仅 pending/running/completed/failed/interrupted/skipped。初始为 null/null/pending；单意图选择后填入目标；只有进入 Agent 前发 agent_start。elapsed_ms 在运行时可空，终态为非负整数，error_code 仅失败/中断可有值。
- skipped 只用于澄清/多意图；agent_id/effective_mode 均 null，表示未执行。分类失败时 routing=null、execution=failed；选中目标依赖失败时保留目标并标 failed，不发送 agent_start。
- execution.elapsed_ms 从实际进入 Agent 前开始计时，不包含分类耗时；skipped 或尚未进入 Agent 的失败为 0。运行总耗时与分类耗时另按既有日志/路由字段记录，不将三者混用。进程内失败/取消保留实际 Agent 耗时；进程崩溃后的租约恢复缺少单调时钟起点，保留最后已测值（无值为 0），不使用包含分类的整轮耗时冒充。
- answer_status 为 pending/answered/insufficient_evidence/needs_clarification/needs_split/pending_confirmation。failed/interrupted 消息的该字段仅代表此前阶段，不据它判断成功；消息/run status 才是运行终态。
- knowledge 为旧 KnowledgeMetadata（schema_version=1、answer_mode=knowledge）或 null；仅 knowledge_agent 可填入，保留来源、实际引用、revision、degraded_steps，不把路由字段混入 RAG 来源结构。RAG 的 needs_clarification 在嵌套旧结构中映射 insufficient_evidence，auto 顶层仍可明确表达 needs_clarification。
- preview_ids 为本次成功预览的安全引用，最多 4 项；没有时空数组。业务 fields 和结果仍由业务 API 恢复，不进入路由/工具日志。

每次保存传入完整、已校验的新 metadata 对象，禁止用旧 RAG 分支整体覆盖路由摘要。save_metadata、checkpoint、finish 和失败清理都必须保留该结构；最后的 execution/answer_status/引用与正文在 finish 同一事务提交。

history/snapshot 继续返回 assistant_message.metadata，不增加顶层快照字段。没有 metadata、旧 RAG v1、新 auto v2 都必须可读。不能读取到损坏 metadata 后默认为成功。异常终态清理和过期恢复同步更新 auto execution 为 failed/interrupted，已有工具 running 审计按现有恢复流程转 interrupted；恢复只查库，不生成新请求。

## 7. SSE 扩展

保留现有公共字段 type/request_id/run_id/conversation_id/event_seq，事件名与 type 一致、seq 单调递增。新增：

| 事件 | 字段 | 时机 |
| --- | --- | --- |
| routing_result | routing：RoutingSummary | 路由摘要成功保存后，auto 每次运行最多一次 |
| agent_start | execution：ExecutionSummary，status=running | 单目标执行前，最多一次；不能用于 skipped |

done 在 auto 下新增 execution、answer_status、preview_ids；knowledge_agent 的现有 answer_status/cited_source_ids 和 retrieval_result 同时用于构造嵌套 knowledge。对于检索澄清，done 顶层使用 auto 的 needs_clarification，嵌套 knowledge 映射规则按第 6 节。显式 knowledge 的 done 继续只允许 answered/insufficient_evidence，保持兼容。

error 保留 code/message/retryable；如果失败状态已可靠落库，可附 execution（failed/interrupted）。终态保存状态待确认时不编造失败落库结果，使用 RESULT_PERSIST_FAILED，前端 GET snapshot。客户端取消通常无法收到终态 SSE，由快照恢复。

典型序列：

- general：accepted → routing_result → agent_start → message_delta* → done。
- knowledge：accepted → routing_result → agent_start → retrieval_result → message_delta* → done。
- 业务：accepted → routing_result → agent_start → tool_start/tool_result* → message_delta* → done。
- 路由澄清/多意图：accepted → routing_result → message_delta → done，无 agent_start 和工具事件。
- 分类失败：accepted → error；目标依赖失败：accepted → routing_result → error；Agent 失败：已发 agent_start，随后 error，无 done。

工具审计沿用 tool_calls，专业 Agent 状态不伪装为工具调用。本阶段不增加 agent_result 事件或独立 AgentRun 表。

## 8. 多轮、预览与业务确认

每轮 auto 重新依据当前文本和有限 completed 上下文分类，不固定上次 Agent；明确换题优先于历史。已明确预约但缺日期仍属于 venue，由 Agent 追问；“明天”“18 点到 19 点”结合已完成的追问分类，精确业务槽位继续由 SQL BusinessDraft 合并。无法确定关联时澄清，不能仅因存在草稿强行路由。

“确认”“好的”不属于简单问候规则；若结合上下文进入业务 Agent，只能引导核对预览并点击按钮。独立 HTTP confirmed=true + preview_id + idempotency_key 仍是唯一确认路径。自动模式不会消耗文字确认来创建结果。

专业业务 Agent 对“确认”“确认预约”“确认创建账单”和英文 confirm 等严格整句确认短语直接返回按钮操作提示，不调用模型或工具，不重新生成预览；其它表达继续受工具白名单与独立确认边界约束。

场馆和账单草稿按现有 user/conversation/kind 隔离；切换领域不复制另一领域槽位。新业务与修改继续使用已有 reset 和取消旧预览规则。前端恢复/聊天结束时通过当前会话 GET /business/previews 读取最新状态；即使流失败但预览已创建，也可恢复卡片，不重放 preview_*。

需要如实区分状态写入：独立路由仍完全只读；auto 会保存聊天与运行，业务 Agent 还可能保存草稿/预览。最终 Reservation/Bill 只在独立确认后创建。失败不承诺撤销已经成功保存的预览。

## 9. 配置、预算与错误

复用现有 INTENT_*、AGENT_*、RAG_* 与聊天配置；不新增 AUTO_ENABLED 或四套模型配置。auto 依赖 INTENT_ENABLED=true；业务目标依赖 AGENT_ENABLED=true；知识目标依赖已装配的 RAG。general 不因 RAG/Agent 关闭而失败。配置样例/可选 Compose 与运行说明需要标注组合关系，用户 .env 不自动修改。

保留默认预算：分类 5 秒/一次请求，工具 Agent 最多 3 次决策、4 次工具调用、总计 30 秒，单工具 5 秒；RAG 12 秒；聊天总超时默认120秒，租约由RUN_LEASE_SECONDS配置、默认150秒（本机当前300/330秒）且至少大于总超时 10 秒。所有子阶段使用父阶段剩余时间与自身上限的较小值，不在切换阶段时重置聊天总时钟。general/knowledge 一次最终回答流，业务在有界决策后最多一次最终回答流，无自动重试。

输入检查分层：接受前校验 8000 字符、单条输入预算和基础聊天预算；分类检查完整提示预算；目标执行前检查对应系统规则、历史、资料/工具 Schema 及结果预算。不得按 general 提示验证后就跳过业务完整预算。

| 情况 | 行为 |
| --- | --- |
| 参数非法、额外目标/身份字段 | 接受前 400 VALIDATION_ERROR |
| 越权/不存在的会话或运行 | 统一 404，不调用模型、缓存或工具 |
| auto 路由关闭 / 聊天模型未配置 | 接受前 503 INTENT_NOT_CONFIGURED / LLM_NOT_CONFIGURED |
| 分类错误、超时、供应商故障 | SSE error，保留 INTENT_* / MODEL_*，不当成澄清成功 |
| 目标 RAG / 业务未启用 | SSE error RAG_NOT_CONFIGURED / AGENT_NOT_CONFIGURED，保留路由摘要 |
| 非单目标误入执行器 | AGENT_DISPATCH_INVALID，不调用 Agent |
| 注册表目标缺失 | AGENT_TARGET_NOT_AVAILABLE，不默认通用回答 |
| Agent 事件/结果非法 | AGENT_RESPONSE_INVALID；状态 failed，保留已审计工具与有效预览 |
| Agent 未预期异常 | AGENT_UNAVAILABLE，安全消息，不附异常正文 |
| Agent/工具超时、调用/上下文上限 | 沿用 AGENT_TIMEOUT / TOOL_TIMEOUT / AGENT_STEP_LIMIT / AGENT_TOOL_LIMIT / AGENT_CONTEXT_LIMIT |
| 聊天总超时 / 断开 / 租约过期 | 沿用 MODEL_TIMEOUT / CLIENT_DISCONNECTED / RUN_EXPIRED，取消下游，不继续下一步 |
| 终态落库失败或提交状态不明确 | RESULT_PERSIST_FAILED，查询 SQL；已 completed 时恢复 done，禁止重跑 |

新增 Agent 内部错误直接用于执行器时为安全 AppError；聊天接受后通过 SSE 表达，不再改 HTTP 状态。日志只保留 request/run/conversation ID、固定 Agent/意图 ID、阶段状态、耗时、已有安全用量和错误类型；不新增原始问题、业务正文、完整提示或模型思考。

## 10. 前端行为

模式选择为“普通对话 / 校园资料 / 校园服务 / 自动”，默认与现有 chat 一致。发送时捕获所选模式，生成中切换选择不改变当前运行。UI 使用“通用助手 / 校园资料 / 场馆服务 / 账单服务”等面向用户名称，不展示模型分数、内部提示或原始 Agent 协议。

路由前显示“正在识别问题”；routing_result 后显示识别能力，agent_start 后显示“处理中”；done/error 更新最终状态。多意图显示多个识别标签及正文拆分提示，执行状态为未执行，不能显示某个 Agent 已开始。澄清、缺槽位、待确认是正常交互，不显示为系统故障。

API 类型将 ChatMetadata 定义为旧 KnowledgeMetadata | AutoMessageMetadata；用 schema_version/answer_mode 判别，不再将任意 metadata 都当成资料来源。retrieval_result 合并到 auto.knowledge，不覆盖 auto.routing/execution；done 的预览/回答状态也按模式校验。

校验 routing_result 的枚举、数量/目标映射，agent_start 的单目标及有效状态，done 与此前 Agent/路由的一致性；重复或顺序非法事件报响应错误，GET snapshot 恢复，不重新 POST。旧显式模式不要求收到新事件。迟到事件、会话切换、停止生成继续按现有 generation/run_id 隔离。

业务卡片的刷新条件从“手动 tools”扩展到 auto 的业务目标/预览引用，以及该会话失败后的状态恢复；不能因为模式选择当前已改为 chat 而忽略已完成 auto 预览。只 GET 恢复卡片，不自动确认。

## 11. 验收与验证边界

先写失败测试再实现。以下行为是本阶段必须项：

| 类别 | 必须覆盖 |
| --- | --- |
| Agent 契约 | 四目标映射；事件/终态非法；缺失或重复终态；正文/模型终止/引用校验；通用无工具 |
| 策略权限 | venue 调 list_bills/preview_bill 被拦截，billing 调场馆工具被拦截；业务依赖零调用，SQL blocked 审计；显式 tools 六工具可用 |
| auto 正常 | 四类各完成一条；knowledge 来源恢复与无证据；业务查询、补槽、预览及确认卡片 |
| 澄清/多意图 | completed/needs_clarification 或 needs_split；零 Agent/工具/回答流；保留真实分类 |
| 失败 | 分类/模型/RAG/业务依赖失败；未注册目标；总超时/取消/租约过期；保存失败与提交后恢复；不默认改派 |
| 幂等/并发 | 同 key 只分类一次/执行一次；auto 与显式同 key 冲突；v1/v2 旧规则；忙碌会话零分类 |
| 状态恢复 | 初始 pending、路由后、工具中断、失败/过期终态；旧 metadata/null 兼容；新 metadata 与正文同事务完成 |
| 身份/写边界 | 身份伪造和资源越权；文字确认不创建结果；独立确认幂等；草稿/预览允许持久化且属于本人 |
| 多轮 | 预约缺槽位→补充→预览；明确换题；模糊指代澄清；不粘连上个 Agent 或跨会话槽位 |
| 前端 | 新事件严格校验；模式捕获；来源/路由合并；错误显示；刷新/停止/切换恢复；业务卡片独立确认 |

验收需运行后端全量、前端测试、TypeScript/生产构建；临时 SQLite/Alembic 与模型 HTTP 替身覆盖端到端链路。小规模真实功能抽样另存独立数据，覆盖四个单意图、多意图跳过、澄清、业务两轮补槽和文字不确认；不在生产/用户业务库生成验收记录，不复用旧路由 7/7 作为本阶段成绩。正式 Accuracy/F1/置信度校准/P95 和多 Agent 验收继续后置。

## 12. 已确认选择与下一阶段

- 用户先确认技术设计和计划，随后明确要求实现代码，本阶段代码已完成。四类目录与既有路由算法不重新设计。
- 用户已明确选择：多意图提示拆分问题，本轮不执行任何 Agent。
- 本设计采用保留默认 chat、新增可选 auto、复用幂等 v2 与现有 JSON metadata、不新增框架或数据库结构的实现方案；这些方案已落地，验证及范围见实施记录。
- 本阶段完成后，再设计多 Agent 的任务边界、独立/依赖任务顺序、结果汇总、部分失败、全局预算和业务预览关联。已有 target_agents 的固定顺序不是执行计划，不能直接循环调用各 Agent 代替该设计。
