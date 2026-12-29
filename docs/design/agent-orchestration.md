# 自动分派、专业 Agent 与受控工具循环

工作台固定发送 `answer_mode=auto`，不再显示模式选择。服务端在一个 ChatRun 内完成意图识别和执行；旧 `chat/knowledge/tools` 保留接口兼容。独立 `/intent/route` 仍只决策。分派用 `AgentRegistry` 和 `SingleAgentDispatcher`，多意图由 [Planner 编排](planner-react-orchestration.md) 处理。

能力目录增加可选 `academic_agent`，仅开放 `search_papers/get_paper`，见 [学术模块](academic-agent.md)。启用学术时统一写 metadata v5；下文 metadata v2 是学术关闭时的单目标形态。长期记忆读取仍为平台内部能力。

## 3. Agent 目录与权限

| Agent | 复用链路 / effective_mode | 工具白名单 | 回答约束 |
| --- | --- | --- | --- |
| general_agent | 普通聊天 / chat | 空 | 不声称已查询私人数据或完成业务操作；校园制度问题交由分类选择 knowledge |
| knowledge_agent | RAG / knowledge | knowledge_search、knowledge_read（MCP） | 校园事实仅基于本次证据，校验引用；资料不足可正常完成，依赖失败保持错误 |
| venue_agent | 受控工具 / tools | list_venues、check_availability、list_reservations、preview_reservation | 只处理场馆；缺槽位追问，预览不代表预约成功 |
| billing_agent | 受控工具 / tools | list_bills、preview_bill | 只处理本人账单；缺槽位追问，预览不代表账单已创建 |

显式 tools 模式继续使用现有六项工具，不能为了新增专业 Agent 缩减原有手动能力。专业 Agent 不相互调用，不能修改注册表、工具策略或切换身份。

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

结果与事件按能力交叉校验：general 只允许 answered、无来源/预览/工具；knowledge 只允许 answered/insufficient_evidence/needs_clarification、无业务工具/预览；MCP 允许知识查询/补读的安全工具事件；业务只允许 answered/needs_clarification/pending_confirmation、无检索事件或引用。每个 Agent 的已审计工具事件还必须符合其固定策略，不能由事件载荷扩大权限。所有模型/工具输出按数据处理，不作为新系统规则。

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
    else 澄清或未启用编排的普通多意图
        Chat-->>UI: message_delta，固定追问或拆分提示
    end
    Chat->>SQL: 正文、metadata、运行终态同事务提交
    Chat-->>UI: done
```

关键规则：

1. 前端只提交一次 chat/stream，不预先请求 intent/route。auto 必须启用 INTENT_ENABLED 且配置聊天模型；不要求未选中的 RAG/业务能力全部可用。模型/路由开关等静态前置错误在接受运行前返回 JSON；资源归属在任何模型或缓存访问前检查。
2. 分类必须在运行创建成功、start 之后进行。已有相同 client_request_id 的请求返回已有运行信息；忙碌会话返回冲突，不分类、不执行 Agent。
3. 直接复用 IntentRoutingService.route；该服务本身仍只读。新建的当前用户/助手消息属于未完成运行，不会被当成 completed 分类历史。
4. auto 分类仅一次；LLM、语义模板、关键词模板三路并行执行，按可用分支融合。显式 chat/knowledge/tools 不经过分类。路由完成后先保存摘要，再发 routing_result；前端收到它只表示分类完成。
5. 单意图先检查目标依赖、输入预算与运行租约，再将执行状态存为 running、发 agent_start 并开始执行。目标不存在、服务未启用或预算不足时失败，不改派其它 Agent。
6. clarification 使用路由的固定 clarification_question，保存 completed/needs_clarification，execution.status=skipped；不调用专业 Agent、工具或回答模型。
7. 普通 multi_agent 在开关关闭时使用固定提示“这个问题包含多个事项。当前自动模式一次处理一个事项，请拆分后分别发送。”，保存 completed/needs_split，execution.status=skipped；保留真实多意图标签，不改成分类歧义，也不先执行列表第一项。三路意图分支全部失败时，route.source=fallback，直接交给多 Agent 编排，不被该开关改成拆分提示。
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

answer_mode 仍接受 chat|knowledge|tools|auto 以兼容旧客户端。工作台显式发送 auto；省略字段的旧客户端仍按 chat 处理。前端不展示模式选择，也不增加 target_agents、scores、history 或身份字段。

独立 POST /intent/route 保持原协议与 execution_status=not_dispatched，即使聊天已能执行 Agent，该接口仍没有执行副作用。不能把独立决策提交给聊天来跳过服务端分类。

现有 payload_hash_version=2 已包含 conversation_id + 请求 answer_mode + 规范化文本，可直接区分 auto 与显式模式；**不升级指纹版本，不将分类结果或模型版本加入指纹**。同 key 同文本同模式返回 CHAT_REQUEST_RUNNING/FINISHED；模式或文本不同为 IDEMPOTENCY_CONFLICT。v1 仍仅兼容 chat。独立显式重试使用新 key，前端不自动重放 POST。

单目标分派沿用聊天表；当前迁移链见 [API 与模型](api-and-domain-model.md)。路由/执行摘要放入已有助手消息 metadata；接受 auto 时与消息创建同事务初始化新结构。显式 knowledge 保留 schema_version=1 的旧 metadata；auto 使用严格 schema_version=2：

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

工具审计沿用 tool_calls，专业 Agent 状态不伪装为工具调用。单目标路径不增加 agent_result 事件或独立 AgentRun 表。

## 8. 多轮、预览与业务确认

每轮 auto 重新依据当前文本和有限 completed 上下文分类，不固定上次 Agent；明确换题优先于历史。已明确预约但缺日期仍属于 venue，由 Agent 追问；“明天”“18 点到 19 点”结合已完成的追问分类，精确业务槽位继续由 SQL BusinessDraft 合并。无法确定关联时澄清，不能仅因存在草稿强行路由。

“确认”“好的”不属于简单问候规则；若结合上下文进入业务 Agent，只能引导核对预览并点击按钮。独立 HTTP confirmed=true + preview_id + idempotency_key 仍是唯一确认路径。自动模式不会消耗文字确认来创建结果。

专业业务 Agent 对“确认”“确认预约”“确认创建账单”和英文 confirm 等严格整句确认短语直接返回按钮操作提示，不调用模型或工具，不重新生成预览；其它表达继续受工具白名单与独立确认边界约束。

场馆和账单草稿按现有 user/conversation/kind 隔离；切换领域不复制另一领域槽位。新业务与修改继续使用已有 reset 和取消旧预览规则。前端恢复/聊天结束时通过当前会话 GET /business/previews 读取最新状态；即使流失败但预览已创建，也可恢复卡片，不重放 preview_*。

需要如实区分状态写入：独立路由仍完全只读；auto 会保存聊天与运行，业务 Agent 还可能保存草稿/预览。最终 Reservation/Bill 只在独立确认后创建。失败不承诺撤销已经成功保存的预览。

## 9. 配置、预算与错误

复用现有 INTENT_*、AGENT_*、RAG_* 与聊天配置；不新增 AUTO_ENABLED 或四套模型配置。auto 依赖 INTENT_ENABLED=true；业务目标依赖 AGENT_ENABLED=true；知识目标依赖已装配的 RAG。general 不因 RAG/Agent 关闭而失败。配置样例/可选 Compose 与运行说明需要标注组合关系，用户 .env 不自动修改。

保留默认预算：分类三路并行、总上限5秒，工具 Agent 最多 3 次决策、4 次工具调用、总计 30 秒，单工具 5 秒；RAG 12 秒；聊天总超时默认120秒，租约由RUN_LEASE_SECONDS配置、默认150秒且至少大于总超时 10 秒。所有子阶段使用父阶段剩余时间与自身上限的较小值，不在切换阶段时重置聊天总时钟。工具读取采用统一的有限恢复策略：参数/绑定/结果容量错误作为结构化失败观测交回 Agent，由 Agent 重新生成参数；限流、超时和临时依赖错误在当前 deadline 内按指数退避重试，耗尽后再交回 Agent；相同只读请求仍受运行级尝试上限约束。预览和其他写操作不自动重放，写入失败也以安全结构化观测交给 Agent。Agent 必须在后续步骤中根据失败观测改参、换查询或向用户说明具体错误；达到步数、工具次数或总超时后，保存结构化失败原因，不伪造成功。

输入检查分层：接受前校验 8000 字符、单条输入预算和基础聊天预算；分类检查完整提示预算；目标执行前检查对应系统规则、历史、资料/工具 Schema 及结果预算。不得按 general 提示验证后就跳过业务完整预算。

| 情况 | 行为 |
| --- | --- |
| 参数非法、额外目标/身份字段 | 接受前 400 VALIDATION_ERROR |
| 越权/不存在的会话或运行 | 统一 404，不调用模型、缓存或工具 |
| auto 路由关闭 / 聊天模型未配置 | 接受前 503 INTENT_NOT_CONFIGURED / LLM_NOT_CONFIGURED |
| 分类分支失败/超时 | 使用完成分支融合；全部不可用交多 Agent。上下文/权限/存储故障仍为结构化错误 |
| 目标 RAG / 业务未启用 | SSE error RAG_NOT_CONFIGURED / AGENT_NOT_CONFIGURED，保留路由摘要 |
| 非单目标误入执行器 | AGENT_DISPATCH_INVALID，不调用 Agent |
| 注册表目标缺失 | AGENT_TARGET_NOT_AVAILABLE，不默认通用回答 |
| Agent 事件/结果非法 | AGENT_RESPONSE_INVALID；状态 failed，保留已审计工具与有效预览 |
| Agent 未预期异常 | AGENT_UNAVAILABLE，安全消息，不附异常正文 |
| Agent/工具超时、调用/上下文上限 | 沿用 AGENT_TIMEOUT / TOOL_TIMEOUT / AGENT_STEP_LIMIT / AGENT_TOOL_LIMIT / AGENT_CONTEXT_LIMIT |
| 聊天总超时 / 断开 / 租约过期 | 沿用 MODEL_TIMEOUT / CLIENT_DISCONNECTED / RUN_EXPIRED，取消下游，不继续下一步 |
| 终态落库失败或提交状态不明确 | RESULT_PERSIST_FAILED，查询 SQL；已 completed 时恢复 done，禁止重跑 |

新增 Agent 内部错误直接用于执行器时为安全 AppError；聊天接受后通过 SSE 表达，不再改 HTTP 状态。日志只保留 request/run/conversation ID、固定 Agent/意图 ID、阶段状态、耗时、已有安全用量和错误类型；不新增原始问题、业务正文、完整提示或模型思考。

## 执行边界

- 默认最多 3 次决策（含最后一次决定回答）、总计 4 次工具调用，按模型返回顺序串行执行。批次超过剩余预算时整个批次不执行；达到最后一步仍提出调用时停止并返回 AGENT_STEP_LIMIT。模型响应包含重复调用 ID、非法 JSON、未知结构或截断时返回 MODEL_TOOL_RESPONSE_INVALID。工具读取失败先由服务端在单次调用 deadline 内执行有限指数退避尝试（仍受父级只读尝试账本限制），耗尽后把安全错误对象写入下一次模型工具消息；模型可改参数、换查询或说明错误。参数/权限/资源错误不盲目重试，预览等写操作不自动重放。
- 单工具默认 5 秒，Agent 从决策到最终流式回答共 30 秒，仍受聊天总超时和 run 租约约束；超时分别为 TOOL_TIMEOUT、AGENT_TIMEOUT。取消立即传播，不能继续下一个调用。参数、绑定和结果容量错误作为结构化失败观测交给 Agent；临时读取故障在 deadline 内指数退避，预览/确认等写操作不重放，写入失败仍交给 Agent 解释。
- 每个调用使用服务端 user/conversation/run 上下文，执行前检查会话归属、运行活动状态和租约。私人列表使用当前用户过滤，输出无其他用户数据；Schema 禁止 user_id 等额外字段。未注册工具、confirm_reservation/confirm_bill 等结果写入工具一律 TOOL_NOT_ALLOWED；白名单 preview_* 可以保存 SQL 草稿/预览，但不能创建预约/账单结果。
- 参数严格校验（空参数对象、场馆编号、ISO 日期）；结果也经 Pydantic 校验，有界序列化。每轮计入完整消息、函数 Schema、调用参数和结果的保守 UTF-8 预算，结果过大返回 TOOL_RESULT_LIMIT，不静默截掉证据。
- 2026-12-20 上下文预算修正：工作记忆的纯文本估算不代表工具请求已经满足预算。显式 tools、单目标专业 Agent 与 M1 在每次决策、追加调用参数和最终回答前，按实际完整 JSON 再组装；超限时先从最旧工作历史裁剪，再移除可选召回背景，以便最终回答保留刚回查的历史原文。新记忆按单条、旧记忆按完整问答对处理。工具决策仍不接收私人召回背景；初始系统规则、本轮问题、任务边界、本轮所有调用及对应结果、最终回答安全指令必须完整保留，必需部分仍超限才返回 AGENT_CONTEXT_LIMIT。只裁剪本次请求副本，不改变 SQL 原文、冻结快照、Redis 工作区或压缩游标，不替代达到15条后压缩最早5条的规则。来源回查的内部动作、权限和配额见 [三级记忆设计](three-level-memory.md#情景命中后的来源原文读取)。
- 主动召回的私人背景不进入工具决策请求，也不占该次决策预算；最终回答先重新校验召回权限/版本，再计入完整预算。放不下的召回块整体省略，不截断 JSON 或工具证据。已执行预览不因容量错误重新执行。
- 模型和业务适配器均可替换；查询放在 BusinessQueryService，HTTP 与 Agent 共用。阶段 5 使用 BusinessWorkflowService/BusinessRepository 管理预览和确认事务，旧内存确认正文已禁用。

## 审计与恢复

通过 Alembic 0003_tool_calls 新增 tool_calls。审计在实际调用前提交 running 记录，写入失败则不执行；调用结束后提交 succeeded/failed/blocked/interrupted、耗时、错误代码/类型及结果数量摘要。只保存白名单字段名、参数字节数和结果数量；不保存原始问题、完整参数、提示词、私人账单正文、模型思考或密钥。未知工具名统一保存 unregistered。tool_call_id 由服务端生成，模型调用 ID 仅用于当前模型协议。

SSE tool_start 返回 tool_call_id、tool_name、status=running；tool_result 返回相同 ID/name、终态、elapsed_ms、可选 error_code、固定安全 message。不向客户端广播账单结果正文或工具参数。每个事件仍含既有 request_id/run_id/conversation_id/event_seq。工具失败先发 tool_result，再向 Agent 交付结构化失败观测；Agent 可在剩余步骤内改参、查询或解释原因，未恢复的终端失败才以 error 结束。

历史和运行快照的 assistant_message 新增 tool_calls 数组（无记录时为空），来自数据库审计，沿用会话/运行资源权限。崩溃时 running 记录由既有恢复循环在 run 结束或租约过期后转 interrupted，不重放工具或模型。前端显示调用名称、运行/成功/失败/中断、耗时及安全错误信息。

## 统一错误恢复

策略集中在 `services/tool_recovery.py`、`model_recovery.py`、`planner_recovery.py`，上游 SDK 不自行重试。读工具逻辑调用默认最多 3 次尝试，退避 `0.5 × 2^(attempt-1)` 秒；存在父 RunBudgetState 时，相同规范化请求物理执行累计最多 2 次，成功请求不再执行，改任务/步骤不能清零。连接发现与等待也占当前 deadline。共享知识补读的本地读取最多尝试 2 次。

| 失败类别 | 执行策略 | Agent 后续行为 |
| --- | --- | --- |
| 参数、绑定、资源不存在、结果容量 | 不盲目重复同参数 | 接收 code/message/recoverability/attempts，生成合法请求或缩小范围 |
| 限流、超时、暂时依赖不可用、列入瞬态白名单的响应校验错误 | 在 deadline 和父尝试账本内指数退避 | 耗尽后接收失败观测，换查询或说明原因 |
| 身份、权限、运行失效、审计/存储不可信 | 停止相关执行，不扩大权限 | 返回安全错误，保留已提交结果 |
| preview 等写操作 | 不自动重放 | 先读既有状态，不能将无响应当作未写入 |

只有代码白名单中的错误才自动重试，不能把所有 4xx/5xx 视作同类故障。safe_error 截断安全消息并保留尝试数；未知异常不回显堆栈/供应商正文。修正仍消耗原步数、动作和父模型额度，取消直接传播。

文本生成只在首个可见增量前对网络、限流、超时、上游暂时不可用额外尝试一次，退避带抖动；输出后保留部分文本，不重新生成。Planner 首次规划与复评共享每父运行一次恢复机会，见编排文档；并非所有结构化模型调用都有自动重试。

## 验证入口

主要回归：test_auto_chat、test_auto_integration、test_specialist_answers、test_tool_recovery、test_model_recovery、test_tools、test_business_tools 及前端 auto/business 测试。覆盖白名单、无证据和技术失败区别、失败观测、读写重放边界、预算取消和 SSE/历史恢复。实际验证统一见 [验证记录](../implementation.md)。
