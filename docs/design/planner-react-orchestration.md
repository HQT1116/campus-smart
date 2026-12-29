# 多 Agent 编排：M1 与 Planner/ReAct 闭环

当前支持两条多目标路径，开关默认关闭。`MULTI_AGENT_ENABLED=true` 启用普通多意图编排；`PLANNER_LOOP_ENABLED=true` 选择 M2a，否则使用 M1。三路分类全不可用的 `source=fallback` 直接进入多 Agent 路径，仍受权限和预算限制。一个请求只有一个父 ChatRun 和最终助手消息。

| 路径 | 规划方式 | 任务和依赖 | 汇总 |
| --- | --- | --- | --- |
| M1 | 一次严格 Planner 决策 | 最多 4 个独立任务，默认并发 2；条件/依赖请求提示拆分 | 服务端按计划顺序确定性汇总 |
| M2a | 首次规划→批次执行→复评，可有界重规划 | 最多 3 批、8 任务、每批 4、默认并发 2，仅跨批可信绑定 | Planner 结构化合并，失败时固定渲染已提交结果 |

M2b 同批任意 DAG、同域多笔预览和动态能力发现尚未实现。启用学术后新增第五目标，M1 仍最多 4 任务，五目标请求提示拆分；M2a 可跨批覆盖五目标。metadata v3/v4 为原四域协议，v5 扩展由 [学术设计](academic-agent.md) 定义，不能直接放宽旧版本。

## M1 独立并行协议

### M1-3 Planner 输入、输出与校验

#### M1-3.1 输入与信任边界

PlannerRequest 包含原始 message（沿用 8000 字符入参上限）、路由的 intents/target_agents、有限会话摘要与完整近期轮次、服务端 Asia/Shanghai 当前时间、当前已启用的固定能力描述和首版约束。记忆来自第 6 节的同一个 PreparedMemory；不复制完整私人工具结果、凭据或任意历史。输入总预算默认 6000 个保守估算 token，超限返回 PLANNER_CONTEXT_LIMIT，不静默裁掉当前问题。

历史、用户文本和检索内容均为数据，不能覆盖系统规划规则。适配器复用现有 LLM 配置但保持独立协议，便于替换供应商；只请求一次有界 JSON，无 function tools，不要求或保存思维链。实际模型是否支持服务端结构化输出不能替代本地校验。

#### M1-3.2 原始输出协议（schema_version=1）

固定字段：schema_version、decision、reason_code、tasks；额外字段拒绝。decision 为 execute / needs_clarification / needs_split。reason_code 与 decision 配对：execute 仅 independent_tasks；needs_clarification 仅 ambiguous_scope；needs_split 为 dependency_required / conditional_request / same_domain_conflict / unsupported_scope。面向用户的提示由服务端按代码生成，不直接展示模型理由。

execute 的 tasks 有 2–4 项，每项字段如下。非 execute 的 tasks 必须为空。

| 字段 | 类型/边界 | 含义 |
| --- | --- | --- |
| intent | 已启用的 IntentId 之一 | 必须与 agent_id 静态映射一致 |
| agent_id | 已启用的 AgentId 之一 | 必须在本次路由目标集合内 |
| request_excerpt | 1–1000 字符 | 当前原文中的连续原样片段，含该任务必要条件；服务端检查 substring |
| objective | 1–1000 字符 | 只描述该任务，保留限定条件与否定，不替用户补业务参数 |
| depends_on | 空数组 | M1 必须为空，非空是无效协议；依赖请求应整体返回 needs_split |

完整字段由对应Pydantic Schema定义；服务端按下述不变量验证。

示例原文为“查一下体育馆今晚是否有空位，并列出我的未缴账单”。是否需要追问由专业 Agent 和业务 Schema 判定，Planner 不把“今晚”编成固定时段。

#### M1-3.3 服务端完整校验

1. JSON 字节上限 16 KiB；拒绝重复键、非有限数、非完整 JSON、截断、Markdown 包裹、额外字段、类型强转、超长字符串和未知枚举。严格 Pydantic 模型校验成功才进入领域校验。
2. execute 必须覆盖本次路由的全部目标，集合相等、每个目标恰好一次；不允许丢掉账单任务、加入新目标或重复同一业务 Agent。intent/agent 必须匹配；顺序按计划数组固定。
3. 不接受模型提供 task_id、用户/资源归属、工具名/Schema、执行代码、URL、deadline、预算或确认指令字段。服务端生成 t1…t4，仅在父 run 内唯一，持久化主键语义为 (run_id, task_id)。
4. request_excerpt 必须是原问题的原样片段；objective 仅为任务说明。子 Agent 同时收到原问题与该片段，系统规则要求原文约束优先；业务工具仍独立校验槽位与权限。子串校验只能验证来源，不能证明语义拆分正确，需靠功能样例验收，不宣称杜绝模型误分。
5. “如果没有欠费再预约”“按查询到的费用生成账单”等条件/依赖必须整体拒绝并提示拆分；M1 不删除依赖边后并行执行。不确定任务是否独立则返回 needs_clarification。原文含显式条件而输出 execute 的负面样例必须验收；模型遗漏仍属已知语义风险。
6. 对需要两笔不同预约或两笔不同账单的跨域请求返回 same_domain_conflict。当前草稿按 (conversation_id, kind) 合并，多个同类写预览可能互相取消；M1 不改变这个业务模型。查询和一个同类预览可在单任务原有工具循环内顺序完成，不承诺批量预览。

有效的 needs_clarification/needs_split 是正常结束，零子 Agent、零业务工具、零回答模型；Planner 本身已调用一次。解析/Schema/覆盖关系失败是 PLANNER_INVALID_PLAN，父 run failed，不伪装成用户歧义，不重试或回退通用 Agent。供应商故障分别为 PLANNER_TIMEOUT / PLANNER_UNAVAILABLE，保留安全错误。若配置最大任务数小于本次目标数，在调用 Planner 前按 unsupported_scope 提示拆分。

固定提示建议如下，保存在服务端而非由 Planner 自由生成：ambiguous_scope 为“请分别说明每个事项要查询的内容或要预览的操作，我再为你处理。”；dependency_required / conditional_request 为“这些事项需要前一步的结果或条件判断。当前请先发送前一步问题，再根据结果发送后续事项。”；same_domain_conflict 为“同类的多笔预约或账单预览需要分别处理，请每次发送一笔，并核对对应预览。”；unsupported_scope 为“这次需要处理的事项超出当前范围，请拆分后分别发送。”。提示不声称任何事项已执行。

### M1-4 子任务协议、状态和结果语义

TaskSpec 在通过校验后冻结，包含 task_id、ordinal（从 1 开始）、intent、agent_id、request_excerpt、objective。能力、标题和工具策略由服务端静态映射，M1 不让模型声明 read/write 等权限。

AgentContext 继续单独传递；内部 TaskExecutionContext 只有 task（TaskSpec）、prepared（PreparedMemory）、tool_quota（ToolQuota 协议）三个字段，用冻结数据结构持有共享 ToolBudget 引用，不属于 JSON/Pydantic 对外协议。AgentContext 的原 message 不被覆盖成模型改写。复用的 Agent 在组装提示时加入任务范围。非多任务调用不传 task 上下文，行为维持现状。

TaskSnapshot 的固定字段：task_id、ordinal、intent、agent_id、status、answer_status、content、knowledge、preview_ids、error、elapsed_ms、usage。status 为 queued / running / completed / failed / interrupted；answer_status 使用现有四种 AgentResult 状态或 null；knowledge 为已有 KnowledgeMetadata 或 null；error 为 {code, message} 或 null，code 最长 64 字符、message 最长 200 字符且只用安全模板。usage 为供应商已报告的三个整数或 null。ordinal、agent、intent 与计划不可变。queued/running 时 elapsed_ms=null，终态为非负整数；未完成任务 content 为空，answer_status=null，completed 没有 error，failed/interrupted 必须有 error。每个任务 preview_ids 最多 4 个。

- queued → running → completed/failed/interrupted；queued 也能因停机/父取消转 interrupted，或因父执行预算不足转 failed/TASK_NOT_STARTED。终态不能重新变 running，不能重复产生 completed。
- completed 仅在事件完整、目标一致、正文非空、来源/预览校验成功且任务快照落库后成立。缺槽位、无资料分别是有效 needs_clarification / insufficient_evidence，属于 completed，不能显示“工具故障”。
- failed 不对外提供未验证的半截答复；content 为空，answer_status=null。已检索来源可保留但 cited_source_ids 必须清空。成功生成后又失败的预览见第 8 节，不伪装成任务成功。
- interrupted 不自动续跑；已经 completed 的兄弟任务保持原终态。

父 ChatRun 保留原有 pending/running/completed/failed/interrupted，不扩展数据库状态枚举。另用 aggregate_status 和 answer_status 表达结果：

| 条件 | 父 run | aggregate_status | 顶层 answer_status |
| --- | --- | --- | --- |
| 所有任务 completed | completed | success | 有预览则 pending_confirmation；否则有追问则 needs_clarification；否则有资料不足则 insufficient_evidence；否则 answered |
| 至少一个 completed，至少一个 failed | completed | partial_success | partial_answer；预览与追问按 task 展示 |
| 全部任务 failed，无 completed | failed | failed | failed |
| Planner 正常要求拆分/澄清，未执行 | completed | skipped | needs_split / needs_clarification |
| 用户停止、断开或父级中断 | interrupted | interrupted | interrupted；保留已完成任务 |

不能仅凭顶层 answer_status 判断是否存在待确认预览；客户端始终读任务列表和 preview_ids。系统级失败可导致父 failed，即使有已完成任务，aggregate_status=failed，但快照仍保留那些结果。

### M1-5 并发、预算、取消与故障隔离

#### M1-5.1 默认配置

以下配置已加入 Settings、.env.example 与可选 Compose，默认关闭。开关和上限在服务端固定/校验，不接受 Planner 和客户端覆盖。

| 配置 | 默认值 | 校验与用途 |
| --- | --- | --- |
| MULTI_AGENT_ENABLED | false | 仅影响 auto 的 multi_agent 分支 |
| MULTI_AGENT_MAX_TASKS | 4 | 整数 2–4；低于路由目标数则提示拆分，不丢任务 |
| MULTI_AGENT_MAX_CONCURRENCY | 2 | 整数 1–4，且不大于最大任务数 |
| PLANNER_TIMEOUT_SECONDS | 8 | 大于 0，至多 15 秒，且小于父总超时 |
| PLANNER_INPUT_MAX_TOKENS | 6000 | 至少 256，沿用保守预算算法 |
| PLANNER_OUTPUT_MAX_TOKENS | 2048 | 256–4096，JSON 仍受 16 KiB 上限 |
| MULTI_AGENT_TASK_TIMEOUT_SECONDS | 35 | 大于 0，至多 60 秒；从拿到并发槽开始计时 |
| MULTI_AGENT_MAX_TOOL_CALLS | 8 | 整数 1–16，整轮共享，不替代单 Agent 限制 |
| MULTI_AGENT_FINALIZE_RESERVE_SECONDS | 5 | 至少 2 秒，预留汇总/持久化，不能延长父 deadline |

沿用分类 5 秒、工具 Agent 3 次决策/4 次工具/30 秒、单工具 5 秒、RAG 12 秒、父聊天 120 秒、lease 150 秒；不因四任务扩大每个 Agent 的工具上限。启用多任务时配置同时满足：lease ≥ 父超时 + 10；父超时至少覆盖 intent_timeout + memory_summary_timeout + planner_timeout + ceil(max_tasks/concurrency) × task_timeout + finalize_reserve，读取实际 Settings 值，不能硬编码 5 秒。默认为 5+5+8+70+5=93 秒，小于 120 秒。配置覆盖不满足时启动报配置错误。此式为预算约束，依赖拥塞不能据此保证实际延迟。

#### M1-5.2 调度规则

一个协调者管理 bounded queue（最多 32 个内部事件）和任务结果映射，worker 只上报类型化事件。按 ordinal 入队；任务终止即释放并发槽，不能等待排在前面的任务先显示。默认最多两个 Agent 流同时执行，Planner 在子任务前结束。所有模型请求也受这两个活动任务的范围限制，不允许任务内部额外无界并行。

child_deadline=min(父 deadline - finalize reserve, 任务开始时间 + task_timeout)；业务 Agent 再取自身 30 秒上限，单工具再取 5 秒上限。排队时间仍消耗父预算。到达执行截止点，未完成/未启动任务标记 failed，error.code=TASK_TIMEOUT / TASK_NOT_STARTED，并尽量用预留时间提交部分结果。

共享 ToolBudget 用异步互斥保护检查并消耗额度；必须在工具审计 start 和实际执行前获得一个额度，失败/被拦截调用也不返还。单 Agent 原有 max_steps/max_tool_calls 继续生效。额度耗尽的任务返回 MULTI_AGENT_TOOL_LIMIT，不取消兄弟；读故障恢复服从父尝试账本，写操作不自动重放；各领域白名单继续生效。

#### M1-5.3 局部失败与父级失败

- 子模型超时/协议失败、资料依赖失败、工具业务校验失败、单任务预算耗尽：记录该任务 failed，发 task_error，其他独立任务继续。不能使用首次异常就取消所有 worker 的默认行为。
- 数据库不可写、父 run/会话归属失效、lease 失效、审计不能可靠落库、协调者内部不变量损坏：父级失败，停止所有未结束任务；不得把不可审计的工具当成功。资源权限错误由服务端阻断，不尝试换用户/Agent；父身份失效整轮终止，某个具体资源拒绝属于该任务失败。
- 用户点击现有“停止生成”造成请求中止，或 SSE 连接断开：沿用现有取消语义，整轮 interrupted，主动取消 worker 并等待清理；浏览器刷新从 GET 快照读取，不续跑。
- 父硬超时与预留时间内数据库失败：尽力保存已完成结果后父 failed，分别 CHAT_TIMEOUT / RESULT_PERSIST_FAILED；不能发 completed/done 承诺未落库内容。租约恢复只中断未终止任务，不重放 LLM/工具。

取消必须关闭模型异步流、回收业务 Agent 的 producer/queue 任务，并完成可用的审计终态写入。每次工具/预览事务仍检查父 run 的 _live；取消不能回滚已提交预览或声称后台 I/O 从未发生。租约恢复对遗留 running 审计按既有规则标 interrupted。

### M1-6 会话记忆与任务输入隔离

父协调者在并发执行前准备一次不可变工作快照，避免重复摘要、context_version变化和共享状态竞争：

1. MultiAgentOrchestrator 在 Planner 前调用 memory.prepare(user, cid, run_id)，完成归属检查和上下文准备，返回不可变PreparedMemory。legacy策略必要时摘要，默认最多5秒、512估算tokens；three_level按工作游标取原文，归档/画像使用独立状态机。
2. PreparedMemory字段为context_version、summary_text、rows、memory_policy、working_archived_through_seq、user_memory_revision、prepared_at。rows是(role,content,seq,run_id)元组序列，只含已完成父运行消息；无当前子任务/原始工具结果，仅供当前run使用，用户/会话范围由外层上下文绑定。
3. Planner 和所选专业 Agent 从同一个快照渲染上下文；memory.build/build_knowledge接受prepared和task，retrieval_history接受prepared，不再各自重复_load、摘要或刷新缓存。RAG 改写也用该快照，历史只用于理解，不成为新证据。
4. 各 Agent 系统规则、当前任务、证据和工具 Schema 分别组装，兄弟输出不相互注入。不得用可变 list 拼接污染快照。
5. 父最终提交完成后刷新 Redis 一次；context_version 按既有父轮次机制更新一次。分类发生在 prepare 前，RoutingSummary.context_version 保留分类时版本，另保存 memory_context_version，不为版本差异再次分类。

资料检索使用当前任务 request_excerpt 作为 task_query，结合快照中的有限历史改写；原问题与 objective 仅作为受约束的任务背景，不把整段多域问题直接当检索 query。业务Agent在AgentService._run替换首条system消息后重新注入服务端task_scope，确保任务范围规则仍生效。原问题中的否定/时间/条件优先于 Planner 改写，工具槽位必须来自原文/已授权 SQL 草稿，不能来自推测。

这些接口兼容显式chat/knowledge/tools和auto单目标。partial_success 的父正文可进入后续 completed 历史，但包含固定失败标题且不含失败任务的半截事实；摘要规则必须保留“失败/未执行/待确认”的限定，不把预览总结为已预约/已出账。失败/中断父轮次沿用现有不进入 completed 上下文规则。

### M1-7 汇总、引用、正文与使用量

M1 不增加自由生成的 Summarizer Agent。ResultRenderer 按计划 ordinal 依次生成领域标题、任务正文、待确认/追问标记或安全失败提示。这样不会把一次查询变成预约成功，也不需要额外模型调用。跨来源推理和更流畅的融合回答留待单独验收。

子任务文本先在服务端有界缓冲，原有 TextDelta 不发父 message_delta，也不逐字符持久化。完整 AgentResult 验证成功后，保存 content 和任务状态，再发 task_result。最终父 message_delta 只承载确定性汇总正文，分块发送前先保存正文检查点，最终正文与 metadata/父终态同事务保存。工具和检索状态可以实时显示，不能将交错的两个 Agent 文本拼成一段。

每任务正文上限 16 KiB UTF-8，完整序列化 TaskSnapshot 上限 28 KiB，超限 TASK_RESULT_LIMIT；总最终正文上限 80 KiB，metadata JSON 上限 128 KiB（含来源和快照）。这些是现行协议硬限制，内存、SQL 和前端校验一致；不得裁掉引用/预览后宣称成功。候选任务过大则保存小型失败快照（无半截正文/knowledge，保留已验证预览），兄弟继续。四任务最多 112 KiB，剩余空间供固定有界头部；仍须持久化前预检总字节数。整轮汇总超限是 MULTI_AGENT_RESULT_LIMIT，父失败并保留已持久化任务；前端提供任务卡查看。

资料引用保留每个 Knowledge Agent 原有 S1…S10。身份为 (run_id, task_id, source_id)，M1 只会有一个 knowledge 任务，但也按此分组。父正文每个领域区块引用其任务内来源；前端来源键与定位必须含 task_id，不能把兄弟任务的 S1 混用。GET knowledge/chunks 权限/版本校验继续复用。cited_source_ids 必须是对应检索事件中真实 source_id 的子集，失败任务不保留已引用集合。

使用量保存 usage_breakdown={preparation: usage|null, planner: usage|null, tasks: [{task_id, usage|null}], complete: boolean}；preparation 包含本轮分类/摘要，task usage 只有覆盖该任务全部模型调用才算完整。usage 只允许 prompt_tokens/completion_tokens/total_tokens 三个非负整数。模型未提供的项不能当 0；complete 仅在分类、摘要、Planner、改写、工具决策和回答等所有实际调用都报告完整使用量时为 true。兼容的父 usage 仅在可完整汇总时返回总和，否则 null。当前适配器不能完整上报时 complete=false，task.usage=null，不把局部回答数字装进该字段。不能将局部数字宣称为真实整轮成本；日志可另记已报告回答使用量、调用次数与耗时，须说明统计范围。

### M1-8 业务预览、权限与持久审计

#### M1-8.1 一任务一业务域与独立确认

venue_agent 只执行 list_venues/check_availability/list_reservations/preview_reservation；billing_agent 只执行 list_bills/preview_bill；general/knowledge 无业务工具。Planner 不持有工具权限。所有身份和资源授权继续在服务端工具与服务层处理，请求文字中的 user_id 不用于查询。

场馆和账单草稿种类不同，可以作为两个独立任务并行生成各自预览。预览依然 10 分钟到期，必须通过授权 GET 恢复完整字段，再由用户分别点击确认；确认请求含 preview_id、confirmed=true、独立幂等键。聊天里的“全部确认”“确认预约并缴费”不能批量确认，不能注册 confirm_* 工具。

#### M1-8.2 审计归属

M1 前 tool_calls 只有 run_id，不能仅给 SSE 加 task_id 来恢复历史。M1 通过 **Alembic 0005_tool_task_id** 添加 nullable task_id VARCHAR(8) 和索引 (run_id, task_id, created_at, id)。down_revision=0004_business；M1 引入该迁移；当前完整 head 为 0009_knowledge_import，运行库通过 alembic current 单独核对。旧数据和非多任务运行 task_id=null；新多任务工具 task_id 必须为 t1…t4，并检查属于该父计划。

ToolContext、ToolActivity、ToolCallRepository.start/finish/list_for_runs 与 AgentService._run 全链路传递 task_id。模型无权提供/修改该值，SQL 归属检查继续包含 user/cid/run；task_id 不单独构成授权。不新建任务表，最多四个任务快照存现有 Message metadata JSON，由单协调者串行更新；工具相关性用独立列保障审计与查询。未来需要跨进程续跑时再评估任务表。

AgentExecutor 校验预览时，在既有 user/cid/run/agent/tool_call_id 校验上额外匹配 task_id、成功工具记录的 preview_id、预览类型/有效状态/到期时间。兄弟任务生成的合法 preview_id 不能被当前任务冒领。

任务在预览已落库后回答模型失败时，真实预览不能消失：协调者按该任务成功审计记录收集实际 preview_ids，验证后在失败任务中保留，显示“本事项回答失败，存在已保存预览，请查看后决定是否确认”。顶层 preview_ids 是所有已验证、仍可访问的任务预览去重合集，不是预约/账单结果。恢复时业务面板仍用授权 API 读取实际状态，包括已取消/已过期；不得只依赖模型最后的 AgentResult。

审计只增加任务 ID、状态、耗时和安全摘要，不保存完整 Planner 请求、原始工具参数/结果、提示词、模型推理或密钥。任务 content 属于受权聊天记录，沿用私人消息访问控制，不复制到日志或通用审计。

### M1-9 metadata v3、事务、幂等与恢复

现有 AutoMessageMetadata v2 严格要求单一 execution，不能塞多个目标。新增独立 MultiAgentMessageMetadata schema_version=3，与旧 knowledge v1、auto v2 做按版本区分的联合类型。仅开启多任务分支后从接受时的 auto v2 原子升级至 v3；单目标和开关关闭保持 v2。

v3 顶层字段固定如下；额外字段拒绝，规划摘要、任务和聚合结果分别校验。

| 字段 | 内容 |
| --- | --- |
| schema_version / answer_mode | 3 / auto |
| answer_status | pending、answered、partial_answer、insufficient_evidence、needs_clarification、needs_split、pending_confirmation、failed、interrupted |
| routing | 已有 RoutingSummary，必须 route_type=multi_agent |
| orchestration | 下述完整对象 |
| preview_ids | 已验证任务预览的去重集合，最多 16 个 |
| usage_breakdown | 第 7 节的使用量对象；未产生调用时对应值为 null |

orchestration 固定字段：schema_version=1、strategy=independent_parallel、planning_status=pending/running/completed/failed/interrupted、plan_decision=execute/needs_split/needs_clarification/null、plan_reason_code（第 3 节枚举或 null）、memory_context_version（非负整数或 null）、tasks（0–4 个 TaskSnapshot）、aggregate_status=pending/running/success/partial_success/failed/interrupted/skipped、error（安全 {code,message} 或 null）。不复制原始 plan JSON/提示词；TaskSnapshot 不保存自由推理，request_excerpt/objective 仅存当前执行内存。标题从 agent_id 映射恢复。

接受运行、幂等键与 payload_hash_version=2 继续复用，指纹仍为会话/请求模式/原文，不加入服务端开关。相同 key 返回原 run 和已选择的策略，不因为开关改变重新规划。计划提交后 ordinal/agent/intent 不得变更。父运行只分类一次、Planner 最多一次，不在恢复/重发中再次调用。

进入 multi 分支时先保存 v3 初值：planning_status=running、plan_decision/reason=null、tasks=[]、aggregate_status=pending。prepare 失败则 planning_status=failed；未调用 Planner 的超任务上限直接保存 completed/needs_split/unsupported_scope。执行计划提交后 planning_status=completed、aggregate_status=running；任务终态按第 4 节折叠。父级失败不回写已完成的 planning_status，只设置 aggregate_status/error；执行中断把未终止 tasks 标 interrupted。计划/任务摘要落库后不可由新开关值重选。

协调者持有完整 v3 状态，逐次验证后写入。Repository.save_metadata / finish / terminal_metadata / 租约恢复均须显式分派 v1/v2/v3，不能旧逻辑覆盖新对象。子任务完成事务先写入 task snapshot，提交后才发 task_result；父最终 finish 同事务保存汇总正文、v3、run 终态。所有写入通过会话锁/_live 防止过期 worker 回写。不得让多个 worker 同时对整份 JSON 做 read-modify-write。

GET /chat/runs/{run_id} 和历史返回持久化 v3 及已有 SQL tool_calls（含可空 task_id）。客户端 GET 不触发 Planner、子任务或写工具。崩溃恢复将未完成任务转 interrupted，保留 completed/failed 和对应正文/预览；父标 interrupted，不重建执行队列。若终态 COMMIT 结果未知，沿用先 GET/snapshot 核实的机制；未确认落库不得重试模型或宣告成功。

任务落库与最后父正文之间可能有崩溃窗口，快照中任务卡能恢复已完成 content，即使父正文还空。恢复可用确定性 renderer 重建展示，但不把原 interrupted run 改成 completed。用户重试应发新 client_request_id 并明确所需事项，M1 无自动重跑失败任务 API。

### M1-10 SSE 与前端契约

HTTP 请求仍为原 /api/v1/chat/stream、answer_mode=auto；不新增客户端计划字段，不新增规划接口。accepted、routing_result 和父事件信封沿用当前 request_id/conversation_id/run_id/event_seq，所有序号由父事件出口递增。子任务只有局部状态，不分配自己的全局序号。

| 事件 | 新增载荷（信封除外） | 顺序/持久化要求 |
| --- | --- | --- |
| planning_start | type、strategy=independent_parallel | v3 planning_status=running 先落库 |
| plan_result | type、decision、reason_code、tasks: [{task_id,ordinal,intent,agent_id}] | 计划摘要与 queued 任务先落库；不发 objective/原始计划 |
| task_start | type、task_id、agent_id | running 先落库，每任务最多一次 |
| task_retrieval_result | type、task_id、agent_id、retrieval | retrieval 为既有 RetrievalEvent 除 kind 的字段；先更新对应 knowledge |
| tool_start / tool_result | 既有活动字段，另有 task_id | 审计先落库；不得把兄弟工具合并到一个 Agent 状态 |
| task_result | type、task: TaskSnapshot | completed 快照先落库；任务文本仅完整结果时发送 |
| task_error | type、task: TaskSnapshot | failed 快照先落库；不发父 error 来中断兄弟 |
| message_delta | 既有 content 等字段 | 所有任务终止后，只发送父汇总，按计划排序 |
| done | 既有 ID/status/usage，另有 metadata_schema_version=3、answer_status、orchestration、preview_ids | 父 completed 已提交；partial_success 也是 completed |
| error | 既有 code/message/request_id，另有可选 metadata_schema_version=3 | 仅父级失败/中断；随后按现有终止协议关闭，通过 GET 恢复详情 |

M1 不增加 task_delta；避免未校验半截答复持久化和客户端多流混写。多任务分支不发送单目标 agent_start 或不带归属的 retrieval_result。plan_result 的拒绝决策 tasks=[]，随后固定提示和 done；规划故障走父 error。子任务之间事件可交错，但每个工具 start 在对应 result 前、task_start 在运行中事件前、task_result/task_error 只出现一个。唯一未启动即失败的例外是 queued → failed/TASK_NOT_STARTED：可直接发 task_error，前端不得为它伪造 task_start。取消导致的 queued → interrupted 通过父快照恢复，不广播虚假运行状态。

新父错误码固定为 PLANNER_CONTEXT_LIMIT、PLANNER_INVALID_PLAN、PLANNER_TIMEOUT、PLANNER_UNAVAILABLE、MULTI_AGENT_ALL_TASKS_FAILED、MULTI_AGENT_RESULT_LIMIT、CHAT_TIMEOUT；存储故障沿用 RESULT_PERSIST_FAILED，其他已有身份/租约错误保留原码。全部子失败时发 MULTI_AGENT_ALL_TASKS_FAILED，具体失败留在 tasks。task_error.code 保留已有安全专业/工具错误，或使用 TASK_TIMEOUT / TASK_NOT_STARTED / TASK_RESULT_LIMIT / MULTI_AGENT_TOOL_LIMIT；父取消时任务 error.code=CLIENT_DISCONNECTED，租约/停机恢复沿用已有中断码。错误码仅供定位，不返回异常堆栈、原始供应商响应或模型原文。

任务完成事件的信封沿用父 request_id/conversation_id/run_id/event_seq，task 按严格快照类型校验。

完整字段由对应Pydantic Schema定义；服务端按下述不变量验证。

前端 TypeScript 解码按版本区分，不将 v3 强转 v2。新增 MultiAgentStatus.vue 显示“规划中/等待/执行/完成/失败/中断”与各领域卡片；TaskSnapshot 校验 agent/intent 映射、唯一 ID/ordinal、状态和正文/来源一致性。坏事件使用现有错误与 GET 恢复路径，不能显示伪造完成。

Pinia 以 (run_id, task_id) 更新任务，以 tool_call_id 更新工具；过期 run/会话切换/生成标记隔离沿用现有逻辑。父正文到来后任务卡默认只展示状态与查看详情入口，避免重复显示整段回答。资料按 task 分组，BusinessPanel 展示所有本人预览并分别确认。规划失败、部分失败与停止后的已完成结果都能由快照/刷新恢复，不靠仅存浏览器内存的计划。

上线顺序必须先部署能解码 v3 的前端与后端，再显式开启 MULTI_AGENT_ENABLED；未知 v3 客户端不得被承诺兼容。开关关闭只阻止新多任务运行，不改写历史 v3 或正在执行的计划。

## M2a 闭环协议

## 2. 两层循环与职责

~~~mermaid
flowchart TD
    A[同一父运行与只读会话快照] --> B[Planner 首次决策]
    B --> C[服务端校验目标 计划 输入与预算]
    C -->|continue| D[一批子任务有界并行]
    C -->|立即澄清或终止| J[Planner 生成结构化最终合并]
    D --> E[子 Agent 决策]
    E -->|tool 或 retrieve| F[服务端动作校验 执行 观测]
    F --> E
    E -->|finish| G[校验任务结果并提交]
    G --> H[本批全部结算]
    H --> I[Planner 评估全部已提交结果]
    I -->|continue 且有新进展| C
    I -->|已解决 需补充 待确认 无法继续| J
    J --> K[引用与状态校验 正文及终态提交]
    K --> L[done 或结构化 error]
~~~

Planner 的外层循环处理目标与任务分工，子 Agent 的内层循环处理本领域动作与观测。服务端 Orchestrator 始终掌握预算、执行权、持久化与取消权。Planner 不直接调用业务工具，不能自建身份、能力或确认权限。

每个子任务完成即校验、落库并发布任务结果；Planner 默认只在本批全部结算后评估一次，不在每个并发回调中重新规划，避免重复/冲突任务。一批可只有一个补充任务，首批也不强制每个意图都启动任务；但必须覆盖所有原始目标的处理状态，不能静默遗漏某一事项。

同一 Planner 角色使用独立的 decide 和 compose 请求：decide 返回控制决策，compose 根据冻结的目标状态和证据生成用户回答。两者无需共享模型会话里的隐藏思维；每次输入均由服务端状态重新构建。

## 3. 通信信封与信任边界

### 3.1 三种对象分离

1. **模型提议**：PlannerLoopDecision、AgentAction、FinalAnswerDraft，不允许模型生成/覆盖 user_id、run_id、新task_id、工具额度、deadline 或执行成功记录；允许引用请求中已分配的goal_id、已提交task_id/output_id/evidence_id，不由此取得执行权。
2. **服务端对象**：TaskAssignment、ActionObservation、TaskReport、GoalAssessment、FinalAnswer，ID、状态、输出及证据由可信运行时生成/核实。
3. **前端投影**：公开状态、安全摘要、回答、来源和预览引用；不发送原始提示、内部工具全文、未验证模型动作或完整思维链。

通信是类型化字段；objective/answer/message 可为受限自然语言。自然语言用于说明与展示，调度、金额、资源ID、条件判断和确认必须使用类型化字段。子 Agent 不能彼此发任意消息；结果交由协调者提交，按授权引用转交下游。

内部服务端信封统一为schema_version、run_id、round_no（执行前可空）、task_id（非任务消息可空）、sequence、kind、payload。父运行ID由外部上下文注入；模型请求只含当前步骤需要的投影。step_no从1递增，证据ID/动作ID由服务端生成，不能采用模型生成ID作为权威标识。

外部边界采用 strict/extra forbid 的 Pydantic 判别联合和对应 TypeScript 联合；JSON拒绝重复键、非有限数、额外字段、未知版本和超限输入，不依赖供应商的 JSON 输出模式保证正确。原始模型响应在解析前按UTF-8字节检查：AgentAction最多24KiB、PlannerLoopDecision最多32KiB、FinalAnswerDraft最多64KiB；不截断JSON再解析。各文本/输出的独立上限仍须同时满足。

### 3.2 稳定ID和有限范围

| 标识 | 生成方与范围 | 不变量 |
| --- | --- | --- |
| goal_id | 服务端，g1…g4 | 请求Planner前按已接受的路由意图逐项预分配；首次填充内容经验证后冻结，不得删除失败目标 |
| round_no | 协调者，1…3 | 仅实际执行一批任务时递增 |
| task_id | 协调者，父run内t1…t8 | 跨批递增，永不复用；终态不可改写 |
| step_no | ReActRuntime，任务内1…step_limit | 默认4、可配置硬上限5；一步一次模型动作决策，finish也计一步 |
| output_id | 运行时，任务内o1…o4 | 对可信输出槽位分配，更新同槽位投影须保留观测来源；报告提交后不再变化；父run+task_id+output_id唯一 |
| evidence_id | 证据注册表，父run内e1…e64 | 关联真实工具或知识片段，不从回答文字创建 |

字面 task_id 不是授权。每次读取/绑定仍验证服务端用户、会话、父run、能力和资源归属。跨运行引用及其他用户资源一律拒绝。客户端不能提交以上计划对象。

## 4. 目标、分配与依赖

### 4.1 GoalSpec 与完成条件

服务端在首次decide前，按IntentRoute中稳定顺序为每个意图预分配一个待填充目标槽位g1…gN（多目标路径N为2–4），请求携带goal_id与固定intent。M2a每意图仅一个目标，可有1–3项完成条件；同域多笔操作仍需拆分。首次decide的proposed_goals必须恰好填满这些槽位，每项包含goal_id、固定intent、request_excerpt（原问题连续子串，最多1000字符）、objective（最多1000字符）、completion_criteria（1–3项）。同一响应的next_tasks可引用这些预分配goal_id；全部验证通过后一次性提交，不能先执行再补目标。服务端校验全部意图覆盖、原文与能力要求并冻结GoalSpec；后续只更新评估，不增删目标。目标解释需保留原文否定/条件，模型语义仍需真实功能验收，类型不能证明语义正确。

criterion.kind 固定为 answer_available、evidence_available、query_result_available、preview_ready；每项可附期望output_type，由服务端能力表验证。knowledge事实问答至少要求evidence_available，venue/billing查询要求对应query_result_available，写预览要求preview_ready；Planner不能把这些要求降为answer_available绕过证据。只有general的一般解释允许单独answer_available，不得承载校园事实或私人业务事实。申请实际预约/创建账单的目标在聊天内最多做到preview_ready，整体为awaiting_confirmation，不能标为实际业务已完成。若缺槽位或能力不足，保留原criterion并通过目标状态解释，不能降低标准来声称成功。

目标状态为 pending、satisfied、needs_clarification、awaiting_confirmation、unable_to_complete、condition_not_met；服务端验证Planner提议的评估，返回 GoalAssessment。condition_not_met 是已验证条件不成立，不等同于预约成功或技术失败。

### 4.2 TaskProposal / TaskAssignment

模型提议字段为 goal_ids（非空）、agent_id、purpose、objective、request_excerpt、input_bindings、execution_condition、supersedes_task_id（可空）。purpose固定为answer、retrieve_evidence、query_venues、query_availability、query_bills、query_reservations、prepare_reservation、prepare_bill。服务端能力表约束purpose与Agent、完成条件、可执行工具的对应关系：查询/取证目的不能调用prepare；预览目的只能使用同域必要查询和对应的一次prepare。服务端生成TaskAssignment，增加task_id、round_no、ordinal、已解析类型输入和只读能力描述。单批1–4任务、同一专业Agent至多1任务；总计最多8任务。首次和后续都受目标白名单和任务总数限制。

| purpose | agent_id | 允许动作（均可finish） |
| --- | --- | --- |
| answer | general_agent | 无外部动作 |
| retrieve_evidence | knowledge_agent | retrieve |
| query_venues | venue_agent | list_venues |
| query_availability | venue_agent | list_venues、check_availability |
| query_reservations | venue_agent | list_reservations |
| query_bills | billing_agent | list_bills |
| prepare_reservation | venue_agent | list_venues、check_availability、preview_reservation |
| prepare_bill | billing_agent | list_bills、preview_bill |

purpose中的prepare对应现有preview_*工具和workflow.prepare，不新增可写业务结果的prepare_*模型工具；白名单在模型动作Schema和执行网关同时限制。是否允许预览仍须原始目标授权与PreviewActionLedger验证，不能只凭purpose取得权限。

TaskProposal还含search_query（仅retrieve_evidence必填、1–1000字符，其他purpose必须为null），表示下一任务拟检索的问题，不是可执行业务参数。服务端验证其仍服务已有目标，放入TaskAssignment的类型化检索输入和task_key；可包含基于已有证据的查询改写，不能据此扩大目标。模型输入保留原request_excerpt和授权证据投影，检索结果仍按来源与充分性验证。其他业务字段均通过input_bindings和服务端InputResolver取得，不增设自由参数字典。

IntentRoute 的 target_agents 是业务范围线索，不能赋予权限。对某目标新增原路由未列出的支持型Agent，仅允许静态能力表中的只读辅助动作，并必须关联已有goal_id。新增预约/账单预览必须对应原始明确业务目标；Planner不得借“补充任务”自行新增另一笔预约或账单。

input_bindings 只允许两种判别联合：

- literal：字段为kind=literal、target_field、value、source_ref；value使用target_field对应的严格业务类型。source_ref是message_excerpt（excerpt为当前原文连续子串）或draft_snapshot（draft_ref、field）的判别联合；draft_ref必须由服务端在本请求中预先注册、属于本人/当前会话并带版本，模型不能自建。领域输入解析器核对value与引用的原文/授权SQL草稿一致，存在歧义时缺信息结束，保留必要的语义核查边界。
- output_ref：source_task_id、output_id、source_field、target_field；字段名必须在固定BindingRegistry映射表中。

只能引用此前批次的completed任务输出；本批任务互相引用、悬空引用、循环引用、对failed/interrupted输出绑定均拒绝。预览在任务失败后可恢复展示，但不因此允许其他任务把失败结果当作可执行输入。不存在通用JSONPath、表达式求值或从answer文本抽取金额后执行的通道。BindingRegistry在启动任务前解析绑定，工具网关每次执行时再次核对实际arguments与TaskAssignment的已解析输入和授权槽位；子Agent不能覆盖日期、金额、资源ID或绕过条件，冲突返回TASK_BINDING_INVALID。缺少的必需字段必须来自可验证的原文/授权草稿，否则请求澄清。

完整字段由对应Pydantic Schema定义；服务端按下述不变量验证。

这里只允许已有VenueAvailabilityOutput的字段流向对应预约槽位。源日期/时段必须在上游成功查询中出现；预览服务仍重新校验时段冲突，不把查询可用性当锁定承诺。固定映射只含venue_availability的venue_id/date/start_time/end_time到同名预约槽位，以及venue_list.selected_venue_id到venue_id；列表多候选而无用户选择时不能由模型任选。账单汇总金额、知识文本和预览ID不能作为新增写操作参数。M2a预览只接受显式或绑定的完整槽位：子任务开始前InputResolver汇合授权草稿/原文，缺字段可直接返回澄清报告，不调用现有会保存部分草稿的preview工具来补槽。

条件仅支持 availability_is_true、query_has_items、query_is_empty，后两者必须 complete=true；条件由服务端求值，false时记录目标 condition_not_met 和本次未执行说明，不调用子Agent。无完整账目/真实支付能力时，“没有欠费才预约”不能从当前模拟账单status推导欠费结论，应澄清或说明不支持。当前场馆工具也没有收费数据，不能编造价格再绑定账单金额。

## 5. 子 Agent 的 ReAct 动作与观测

### 5.1 统一 AgentAction 判别联合

| kind | 模型字段 | 可用Agent |
| --- | --- | --- |
| tool | name、arguments | venue/billing的静态白名单 |
| retrieve | query（1–1000字符） | knowledge，仅封装现有RAG服务 |
| memory_retrieve | arguments=MemoryRetrievalArgs | 四类Agent，主动查询私人记忆/原文，见统一检索设计 |
| memory_read_source | arguments=MemorySourceArgs | 四类Agent，只读取本消费者已命中情景来源 |
| finish | proposed_outcome、answer、selected_output_ids、claim_evidence、unresolved_items | 四类Agent |

旧memory_search/memory_query_history保留运行时ActionAdapter解析与分派兼容，不在新供应商Schema展示。私人结果走独立memory_observations，不属于下节可信ActionObservation；新检索和来源读取的配额由服务端检查，ReAct按能力/步骤展示动作，Recall另按消费者剩余额度展示。

一次动作只执行一个工具或一次检索，不允许模型一次返回任意并发列表、嵌套计划或自由代码。general_agent可直接finish；没有外部动作仍是统一执行协议的合法路径，不强制增加无用检索。knowledge_agent可检索、读取观测、改写查询再检索，证据足够才finish。

AgentAction不包含thought、chain_of_thought、scratchpad、reasoning_content。适配器只保留动作或最终结果字段，不索取/存储供应商额外推理流；步骤进展由运行时根据动作类型生成安全短提示。最终answer是面向用户的任务答复，限定不超过16KiB UTF-8。finish的claim_evidence最多8项，每项为text（1–1000字符）、evidence_refs（1–8个本任务真实证据）；它描述可向用户展示的事实及来源，不含推理过程。answer中的事实与这些条目必须语义一致；类型/引用校验之外仍须内容验收。proposed_outcome与第6.1节completed结果枚举一致，运行时验证后才生成正式outcome。

### 5.2 ActionObservation

字段为action_id、step_no、kind（tool/retrieve）、name（白名单工具名或knowledge_search）、status（succeeded/failed/blocked）、output_refs、evidence_refs、data、error。output_ref固定为{task_id,output_id}，evidence_ref为父run内的evidence_id；data为tool_observation/retrieval_observation判别联合：前者含已验证DomainOutput投影和必需安全业务字段；后者含query、insufficient_evidence、degraded_steps，以及每片段的evidence_id/title/location/content。数据来自实际动作适配层，限本任务所需范围；每次data最多12KiB，知识片段受现有证据token预算约束，全部观测最多48KiB。超限先确定性投影并声明完整性，否则返回容量错误。模型必须收到实际可读数据而非只有ID，不能获得兄弟任务全部私人数据。error包括code、safe_message、recoverability（retryable_read/invalid_input/non_retryable/fatal）、missing_fields；recoverability由服务端映射，模型不能声明。succeeded要求error=null，failed/blocked要求data=null和非空error；已成功结果之后投影失败须保留真实预览恢复入口，不能回写执行失败掩盖已存在预览。

正常查询无结果是succeeded，不是可重试错误。可恢复查询超时可作为观测交回模型；同一标准化只读请求最多执行两次，第二次需显式动作且仍计步数/全局额度。子循环和Planner补任务共用父run的ReadAttemptLedger，不允许各自再重试一次；第三次请求执行前拒绝。read_key由服务端用户/会话、工具名和规范化实际参数生成，不含Agent、goal、task或step编号，不能换任务绕过。供应商传输层自动重试关闭，以实际请求为计数边界。权限、身份、审计、租约或存储失败直接父级终止；禁止通过换Agent绕过。

预览属于保存业务状态的动作，不自动重试。父run的PreviewActionLedger对reservation/bill各只允许一次自动prepare调用，调用前预占且失败不退款；同类后续只可授权读取既有SQL状态，不能再prepare或改槽位生成另一份预览。缺槽位时先needs_clarification结束，不消耗prepare来探测参数；新预览需用户下一轮请求。M2b才支持同类多笔操作。预览成功后回答失败或返回状态不明，只读取SQL核实已有预览，不重新执行prepare。无进展/重复动作会在模型新动作前被运行时阻止。

### 5.3 子循环伪代码

~~~python
async def run_task(assignment, runtime):
    observations = []
    for step_no in range(1, runtime.step_limit + 1):
        runtime.ensure_live_and_budget()
        action = await runtime.propose(assignment, tuple(observations))
        if action.kind == "finish":
            return await runtime.validate_finish(assignment, action, tuple(observations))
        if step_no == runtime.step_limit:
            return await runtime.limit_result(assignment, tuple(observations))
        observation = await runtime.execute_action(assignment, step_no, action)
        observations.append(observation)
    return await runtime.limit_result(assignment, tuple(observations))
~~~

示例中runtime是职责伪代码，实际实现见下文“实现定位”。默认第4步（配置为5时第5步）若仍要动作则拒绝执行并生成AGENT_STEP_LIMIT结果，不先执行工具后才发现没有完成额度。任务/父deadline在每次模型调用、动作执行和提交前检查。

## 6. TaskReport、类型输出与证据

### 6.1 结果字段和状态

TaskReport固定字段：schema_version=1、task_id、round_no、agent_id、goal_ids、execution_status、outcome、answer、outputs、evidence_refs、unresolved_items、preview_ids、error、elapsed_ms。所有枚举/ID都为严格类型，elapsed_ms是非负整数；completed的error=null，failed要求安全error，interrupted按取消原因记录安全error。usage单独纳入预算统计，无法完整统计则仍为null。

| execution_status | outcome | 约束 |
| --- | --- | --- |
| completed | answered | 有非空answer；需要证据的事实有经过校验的引用 |
| completed | insufficient_evidence | 检索完成但证据不足，不能标satisfied |
| completed | needs_clarification | unresolved_items包含缺失字段/问题，不继续猜测 |
| completed | pending_confirmation | 至少一个有效本人预览，目标awaiting_confirmation |
| completed | unable_to_complete | 有unsupported_capability/dependency_blocked/budget_exhausted事项，明确能力或可继续性限制；不能标satisfied |
| failed | null | 安全error；不发布半截answer，不向下游绑定输出 |
| interrupted | null | 保留已保存真实预览；未完成输出不可执行 |

unresolved_items是列表（最多4项），元素为code、goal_id、missing_fields、message、suggested_agent_id（可空）；insufficient_evidence必须含evidence_gap，needs_clarification必须含非空的missing_input字段/问题。code为missing_input、evidence_gap、unsupported_capability、dependency_blocked、recoverable_read_failure、budget_exhausted。服务端按最终列表顺序分配item_index（从0开始），Planner的unresolved_item_refs固定为{task_id,item_index}，不得仅凭自由文本匹配。建议仅是数据，不能触发调度。

failed任务的真实预览引用继续可授权恢复，但answer为空、outputs为空；展示预览并等待确认，不能重规划同样预览。TaskReport由AgentExecutor根据验证结果生成，不能直接信任模型声称执行成功。

以下为第1批可用性查询的完整TaskReport示例。用户请求已明确gym-a与2026-12-18的18:00–19:00，任务t1只查询并输出真实模拟结果；目标g1包含后续条件预览，所以该子任务answered不代表g1已满足。服务端提交后Planner才能用第4.2节提议生成第2批任务；日期和可用性仅为协议示例，不代表运行环境的实际结果。

完整字段由对应Pydantic Schema定义；服务端按下述不变量验证。

### 6.2 DomainOutput 判别联合

输出固定信封为output_id、type、evidence_refs、data；data按type选择严格Pydantic模型，不用任意dict。output_id、数据、证据和完整性由可信工具/检索适配层生成；模型finish只选择现存output_id。每任务最多4个输出、合计12KiB；数据超限要显式返回结果容量错误或确定性有界投影，不能静默截断后继续声称全集。真实预览不受模型selected_output_ids遗漏影响，始终单独核实保留。

| type | 关键字段 | 来源与消费边界 |
| --- | --- | --- |
| venue_list | items（最多20）、selected_venue_id（可空）、complete | 成功list_venues；selected_venue_id只能由服务端根据用户明确选择确定，不由模型任选 |
| venue_availability | venue_id、date、start_time、end_time、available、observed_at、simulated=true | 成功check_availability中的一个实际时段 |
| bill_summary | items（最多20，含bill_id/bill_type/amount_cents/due_date/status）、returned_count、total_amount_cents、complete、simulated=true | 授权SQL金额用Decimal归一到分；汇总只对应本投影返回项，未证明全量时complete=false，不等同欠费/余额 |
| reservation_list | items（最多20）、complete、simulated=true | 本人list_reservations；不能映射为用户已授权的新预约 |
| knowledge_evidence | evidence_refs、insufficient_evidence | 当前检索真实来源；文本用于证据，不可绑定成业务金额/条件 |
| business_preview | preview_id、kind、status、expires_at | SQL真实预览，仅可展示/等待确认，不能作为确认授权 |

旧HTTP查询保持原协议；M2a内部账单/预约查询limit21、返回前20项及complete标记，金额直接从SQL Decimal归一到分。无法证明全集或投影被容量裁剪时complete=false，不能据此判空/断言全量；venue_list最多20项的投影同样要明确完整性。bill_summary的returned_count=len(items)、total_amount_cents=sum(items.amount_cents)，不把截取项之和称为全部账单总额；需全量总额时使用授权SQL聚合另行定义类型，不扩张本字段含义。amount_cents须由可信Decimal数据转换，不能对模型数字或既有float进行猜测性修正；旧HTTP金额协议可暂保留，新增内部输出单独适配。

一般问答的自然语言answer没有可执行DomainOutput。无结构化费率、支付状态等服务时返回 unsupported_capability，不能让LLM文本伪装为服务输出。

### 6.3 EvidenceRef与引用命名

证据注册表保存 evidence_id、task_id、step_no、kind（tool/knowledge）、origin_id（真实tool_call_id或chunk_id）、observed_at、source_version，以及该结果投影的digest。知识来源同时保存标题/位置/授权来源快照。工具失败不生成成功证据；伪造origin_id、跨任务冒领或过期权限均拒绝。

同一任务多次检索的局部S1不能直接混用。运行时把检索结果映射为父run唯一e编号；最终回答引用采用[E1]…[E64]并有确定的evidence_id映射，前端按任务/检索步骤展示来源。M1旧[S1]和metadata v1/v2/v3仍按旧规则解码，不全局改名。

日志和审计只存参数字段名、状态、耗时、错误类型及证据摘要，不存完整动作参数、提示词、观测或思维链。为Planner跨批使用而持久化的最小类型输出/来源属于受权聊天metadata，沿用私人消息访问控制，不能复制到普通日志。完整原始工具结果只在任务内有界使用。

## 7. Planner 决策、目标评估与进展

### 7.1 PlannerLoopDecision

初次与复评使用同一判别联合PlannerLoopDecision，避免改写M1已有PlannerDecision：decision、reason_code、goal_assessments、next_tasks；首轮额外包含proposed_goals，后续必须为空。goal_assessments逐个覆盖所有预分配goal_id，包含status、supporting_task_ids、evidence_refs、unresolved_item_refs（{task_id,item_index}）。首次无任务结果时只能pending、需澄清或能力不足，不能编造证据。next_tasks只有continue时非空，终止决策不得夹带可执行任务。

| decision | 适用条件 |
| --- | --- |
| continue | 仍有可执行未完成目标，有新任务或有限只读重试，预算可覆盖 |
| finalize | 全部目标satisfied或已验证condition_not_met，进入最终合并 |
| needs_clarification | 剩余任务必须由用户补信息，先合并已有结果并追问 |
| awaiting_confirmation | 存在有效待确认预览，剩余不能由Agent自行完成 |
| unable_to_complete | 能力缺失、证据不足且无新途径、无进展或预算耗尽 |

reason_code固定为 initial_plan、additional_evidence_required、dependent_task_ready、recoverable_read_retry、goals_satisfied、condition_not_met、missing_input、user_confirmation_required、unsupported_capability、insufficient_evidence、no_progress、budget_exhausted。服务端校验decision/reason组合，模型不得自定义重试策略。

多个目标状态混合时：若仍有合法独立工作，允许continue；不能为了等待某个确认而丢弃其他可执行任务。停止执行后，用户缺信息优先needs_clarification，其次awaiting_confirmation，其次unable_to_complete，全部已满足/条件不成立才finalize。各目标原始状态均保留，顶层主状态不能遮蔽失败或待确认事项。

### 7.2 服务端完成检查

Planner提出目标评估，GoalValidator核实：目标全集不可减少；支持任务已提交且属于该目标；需要证据的criteria有真实来源；preview_ready必须读取SQL确认有效pending_confirmation；模型说已解决不能覆盖failed/insufficient_evidence。语义“答案是否充分”由Planner与真实场景验收负责，程序只保证协议、证据和操作事实，不能宣称形式校验证明回答正确。

对多目标的“原问题已解决”与“本次自动执行已终止”分别记录。等待用户确认不是系统故障，也不是业务已完成。用户补充信息/确认之后，当前run不自动恢复执行；后续聊天创建新的幂等run，引用授权持久化业务状态。

### 7.3 防重复与无进展

TaskLedger按规范化agent_id、purpose、goal_ids、已解析输入（含search_query）计算task_key；成功读禁止本run重复执行，若需相同输入刷新应另起run，不含objective的同义改写。成功任务结果复用，不重复执行；新的合法查询必须有改变的输入或受控刷新理由。只读失败重试最多一次，新task_id并supersedes旧任务，但同样受共享ReadAttemptLedger限制；预览永不自动重试。纯复用任务只追加引用，不创建新task_id，不因此发起空执行批；若无其他合法新任务即停止为no_progress。改变goal_ids也不能绕过底层read_key和PreviewActionLedger；进展签名使用真实来源digest与outcome，不采用新分配ID制造变化。

每批进展是：新增受验证的有效证据/输出、目标状态变化、或授权的一次只读恢复尝试。相同查询取得相同digest的证据不算新进展，不能靠新ID续命。Planner计划经复用/去重后没有新可执行任务、无新查询维度且已用完重试时，服务器直接停止为no_progress，不为解释这一停止再调用一次decide；有compose预算时仍允许最终合并。原始continue且next_tasks为空属于协议无效，返回PLANNER_DECISION_INVALID；不能与合法计划归一化后的无进展混为一类。成功结果只追加引用，不覆盖旧任务终态。

## 8. Planner 最终合并与降级

Planner.compose输入原始问题、冻结GoalAssessment、所有必要TaskReport的有界投影、证据和真实预览引用；不得包含未提交候选或未验证半截文本。与原文无关的兄弟数据不扩大传入范围。

FinalAnswerDraft包含sections（1–8项）和user_requests（0–4项）；每个section字段为goal_ids、text、evidence_refs、task_refs。user_requests是判别联合：clarification含kind、goal_ids、missing_fields、question（1–1000字符）；confirmation含kind、goal_ids、preview_id，不接受URL或确认命令。引用必须匹配对应目标的已提交报告或真实预览。模型不返回父状态、成功计数或新的业务数据。

FinalAnswerValidator检查目标覆盖、引用存在与归属、所有失败/待确认/缺信息事项有安全说明、不能引用失败任务作为成功证据；引用按[E编号]渲染。正文中的事实是否与引用一致无法只靠Schema保证，必须用受控负面测试与真实样例核查。待确认/失败等关键提示由服务端模板附加，避免模型遗漏；预览名称/状态由SQL读取，LLM不能生成“已确认”按钮或URL。

FinalAnswer由服务端补全decision、goal_statuses、preview_ids、evidence、composition_status（model_generated/deterministic_fallback）并生成content。先有界缓冲、完整验证、提交后再发父message_delta；任务卡仍实时更新。compose至多一次，超时/无效/遗漏引用时不再次生成，使用确定性renderer保留原任务结果和安全状态，不重新执行子任务。无任何可用结果且Planner/存储故障则父error。

业务权限不能依靠最终文本校验获得；即便模型误称已完成，后端也不存在自动确认路径。展示层须始终显示真实状态；模型把预览说成已完成的功能场景应判验收失败。

## 9. 预算、停止与错误

以下是 Settings 的默认预算；Compose 仅显式映射部分配置，运行方式和启用依赖见运行手册：

| 配置 | 推荐默认/硬上限 | 范围 |
| --- | --- | --- |
| RUNTIME_INPUT_MAX_TOKENS | 24000 | 三种结构化模型请求的保守输入上限 |
| PLANNER_LOOP_ENABLED | false | 同时MULTI_AGENT_ENABLED与INTENT_ENABLED为true才选M2a |
| PLANNER_MAX_ROUNDS | 3 / 3 | 执行批次，包括首次；停止评估不占新执行批次 |
| PLANNER_MAX_TOTAL_TASKS | 8 / 8 | 所有批累计，不因失败/复用退款 |
| PLANNER_MAX_TASKS_PER_ROUND | 4 / 4 | 每批同Agent至多一任务 |
| PLANNER_REVIEW_TIMEOUT_SECONDS | 8 / 15 | 首次/复评每次上限；父运行共享一次瞬态重试 |
| PLANNER_COMPOSE_TIMEOUT_SECONDS | 12 / 20 | 最终合并一次 |
| REACT_MAX_STEPS | 4 / 5 | 每任务动作决策，包含finish |
| REACT_MAX_RETRIEVALS | 2 / 2 | 每knowledge任务检索次数，计共享工具额度 |
| ORCHESTRATION_MAX_TOOL_CALLS | 16 / 16 | 查询、预览、检索合计，执行前互斥预占，不退款 |
| ORCHESTRATION_MAX_LLM_CALLS | 40 / 40 | 分类、摘要、Planner、改写、动作决策/回答全部实际LLM请求 |
| ORCHESTRATION_FINALIZE_RESERVE_SECONDS | 8 / 最少5 | SQL结算、降级和父终态保留 |

沿用M1并发默认2与任务超时35秒。启用M2a时CHAT_TOTAL_TIMEOUT_SECONDS推荐300、RUN_LEASE_SECONDS至少330；旧默认120/150不自动修改。启动校验要求父超时覆盖分类5+摘要5+(max_rounds+2)×review8+max_rounds×ceil(4/2)×task35+compose12+reserve8+最大退避0.6=280.6秒；使用配置实际值计算，依赖执行不延长父deadline。lease需大于父超时并至少预留30秒恢复宽限。

Planner控制决策至多4次（初次+3批后各一次），父运行内额外瞬态重试至多1次，compose至多1次，总计至多6次Planner模型请求。预留最后一次复评/合并的调用数；worker启动前校验剩余工具/LLM/时间预算。若未剩compose额度或复评耗尽直接用固定renderer。每个实际LLM请求在可替换传输边界reserve一次，避免分类、RAG改写等旁路超额；Embedding调用仍由检索次数及现有超时约束，不混称LLM调用。

stop条件包括用户停止、断线、父deadline、最大批次/任务/动作/请求次数、无进展、需要用户输入/确认、无支持能力。fatal存储/身份/权限/审计故障立即取消未完成任务；普通子失败保留兄弟结果，是否补只读任务由规则和Planner共同决定。预算耗尽属于有记录的部分终止，不声称解决。

当前结构化错误包括：PLANNER_DECISION_INVALID、PLANNER_REVIEW_TIMEOUT、PLANNER_COMPOSITION_INVALID、PLANNER_COMPOSITION_TIMEOUT、AGENT_ACTION_INVALID、AGENT_RESULT_INVALID、TASK_BINDING_INVALID、TASK_EVIDENCE_INVALID、ORCHESTRATION_NO_PROGRESS、ORCHESTRATION_BUDGET_EXHAUSTED。外部error仍含code/message/request_id；fatal错误沿用既有代码，不能被包装成可重试子错误。

## 10. 持久化、版本与恢复

### 10.1 新metadata v4

不原地放宽v3的不可变计划与t1…t4约束。v4固定字段为 schema_version=4、answer_mode=auto、strategy=planner_loop、routing、goals、rounds、tasks、evidence、final_answer、termination、usage_breakdown。仍一个父ChatRun、一条assistant消息、幂等指纹v2；新增策略只由接受运行后服务端选择一次并保存，不能中途改变开关切换。

goals是GoalSnapshot列表：goal_id、intent、spec（规划前为null，首次提交后为冻结GoalSpec）、assessment（初始pending）。tasks是TaskSnapshotV4列表：assignment、status（pending/running/completed/failed/interrupted）、steps、report（非终态为null），终态status必须与report.execution_status一致。final_answer/termination在对应提交前为null；规划前rounds/tasks/evidence可为空。轮次只在计划通过、实际启动批次时追加，最终一次复评写入最后一批；初次直接终止不伪造第1批。初始规划失败时保留槽位及安全错误，通过确定性提示恢复，不伪造有效GoalSpec。

持久化保留完整执行契约；SSE、历史和运行GET统一调用public_metadata投影，assignment只含任务身份/目标/能力目的/简述，TaskReport不发outputs，GoalSpec不发request_excerpt。业务完整字段由业务面板授权GET读取。每个执行事件携带已提交的公开v4快照，前端验证追加及终态不变。

rounds记录round_no、plan_status、task_ids、review_status、validated_decision、safe_reason_code；tasks保存TaskAssignment的最小投影、步骤安全摘要、TaskReport。task终态不变，轮次/任务只能追加；goal评估可从pending更新，已satisfied目标不得被悄悄删去，刷新证据须新任务并保留历史。未验证模型提议不落成功状态。

v4总JSON上限512KiB、每TaskReport含证据引用最多40KiB、每任务answer16KiB、所有证据快照最多96KiB、FinalAnswer正文最多32KiB。每次提交前检查总预算；Planner/动作/合并输入统一受RUNTIME_INPUT_MAX_TOKENS默认24000保守token（UTF-8字节计数）限制，并取LLM_CONTEXT_WINDOW扣除4096输出与chat_token_reserve后的较小值；输出4096。模型请求剔除步骤审计和重复绑定来源、压紧Schema，超限在发送前拒绝，不静默裁掉问题/目标/证据。大结果不能只取前半段并声称完整；可用有界证据投影或确定性降级，超限记结构化失败。

协调者是唯一metadata写入者；ReActRuntime只发内部事件。每个任务start、步骤终态、任务终态、复评和最终结果提交后才向SSE发布。最近已提交快照与候选分离，防止持久化失败被清理逻辑写成成功。证据数据与TaskReport在同一次metadata事务提交。

### 10.2 0006迁移

0006 是步骤审计的结构增量，当前源码 head 为 0009_knowledge_import；运行库版本独立核查。0006 新增：

- tool_calls补可空step_no整数，索引(run_id,task_id,step_no,created_at,id)；task_id现有VARCHAR(8)可容纳t1…t8，只调整v4路径的Schema校验，v3仍限制t1…t4。
- 新增agent_steps：id UUID、run_id、conversation_id、user_id、task_id、step_no、action_kind、action_name、status、safe_summary JSON、error_code、elapsed_ms、created_at、finished_at。唯一(run_id,task_id,step_no)，父run/会话外键沿用既有归属约束。
- agent_steps只记录安全动作摘要；tool_calls继续业务工具审计，二者通过run/task/step关联。检索也必须有step审计；metadata不代替SQL审计。

2026-12-17 实际开发库迁移补充：新agent_steps沿用0001/0003的InnoDB、utf8mb4、utf8mb4_bin，保证复合外键与chat_runs字符排序规则一致。MySQL的DDL可能在版本更新前已提交，因此0006在线执行时先检查本迁移新增列/索引/表；仅跳过结构一致的已存在对象，缺失部分继续创建，结构不符立即停止。只通过Alembic完成恢复，不手动修改alembic_version、不关闭外键检查、不改变旧表排序规则。升级前保存整库SQL备份与旧行哈希；独立MySQL测试覆盖数据库默认排序规则不同以及部分DDL已提交后重入。

步骤status固定为running/succeeded/failed/blocked/interrupted；原业务/知识动作action_kind为tool/retrieve/finish，私人记忆/学术按对应设计映射安全tool步骤，action_name为认可静态名称；safe_summary只含安全动作标签、字段名及错误/结果分类，不含参数值。步骤登记必须早于任何工具/检索执行，finish同样记录验证结果；无效模型动作记录AGENT_ACTION_INVALID，不能获得执行权。任务关闭统一结算悬空动作/工具。预览ID及preview_committed标记与业务预览在同一事务写入tool_calls.result_summary，投影/响应丢失后仅查SQL恢复，不重放prepare。0005旧行step_no=null，旧模式无需新步骤对象但新ORM部署前仍须迁移。SQLite base→head→0005→head→base和MySQL离线DDL、旧行保留、唯一索引及活动任务权限均需测试。

### 10.3 终止与恢复

| 场景 | 父run | v4 termination |
| --- | --- | --- |
| 正常合并/澄清/等待确认/能力不足或预算停止且状态已可靠保存 | completed | decision、reason_code、resolved布尔、partial布尔如实保存 |
| 所有任务技术失败且无可用结果/可操作追问 | failed | unable_to_complete，error记录真实原因 |
| 用户停止/断线/租约恢复 | interrupted | 保留所有已提交结果，中断未完成任务 |
| Planner控制协议无效、身份/审计/存储不可用 | failed | 保留已提交结果，结构化error；compose专用失败可降级 |

completed只表示本次响应可靠结束；resolved=true只能是全部用户目标已满足，存在awaiting_confirmation/needs_clarification/unable_to_complete则为false。condition_not_met可算条件请求已得到确定处理，但明确未执行后续操作。部分成功不改写失败任务。

GET/刷新/启动租约恢复不触发Planner、子Agent或任何动作；只把未终态标interrupted并保留证据/预览。COMMIT结果未知先授权snapshot核实，禁止重放任务。进程崩溃时不尝试跨进程续跑；用户后续请求新run，已有预览从SQL恢复。

## 11. SSE、前端与兼容发布

现有/chat/stream请求和四种answer_mode不变，独立/intent/route仍not_dispatched。新增strategy路径只用于auto多目标，M2a执行的四类专业Agent全部使用统一ReActRuntime；显式chat/knowledge/tools及auto单目标继续旧接口与行为。若内部复用新runtime，必须通过旧结果/事件投影兼容测试；不把M2a多轮策略顺带用于单目标，路由阈值与降级见意图设计。

v4在accepted/routing_result后首次发送orchestration_start（metadata_schema_version=4、strategy=planner_loop）；此前已提交初始目标槽位快照。后续执行事件携带round_no，任务事件另有task_id，动作事件另有step_no。非执行阶段round_no可空；父run/conversation/request身份和全局event_seq继续沿用现有出口。模型决策提议不直接上SSE，事件只投影已提交状态。

| 事件 | 内容与顺序 |
| --- | --- |
| round_start / round_plan | 当前批次、目标与任务概要；拒绝/终止决策不伪造任务start |
| task_start | 服务端任务身份和所属目标 |
| agent_step_start / agent_step_result | 安全动作名称、状态、耗时、错误；无思维链/参数全文 |
| tool_start / tool_result | 业务工具状态，增加可空step_no，与agent步骤关联 |
| task_retrieval_result | 检索步骤sources及稳定evidence映射，允许同任务多次但step唯一 |
| task_result / task_error | 已提交TaskReport，局部失败不终止父流 |
| planner_review | 经过验证的目标状态、下一决策与安全reason_code |
| synthesis_start / synthesis_result | 合并进度与model_generated/deterministic_fallback |
| message_delta / done | 一份完整校验的父回答；done携带v4最终投影 |
| error | 父级失败，后续GET恢复，不自动重发POST |

前端按父run/round/task/step隔离状态，旧v3任务卡继续解码；v4展示第几批、任务状态、检索/工具安全进展、目标未解决事项、最终来源和每份真实预览。没有必要在产品界面展示模型预算、输入绑定、内部提示或推理。引用按父run/task/evidence定位，多次S1不会互相覆盖。

停止后保留已完成卡片和真实预览；迟到事件不得复活终态任务。未知事件/版本或不合法跳转进入错误与GET恢复路径。部署先迁移当前 head 并部署支持 v1–v5 的前后端，再开启新开关；关闭PLANNER_LOOP_ENABLED只改变新运行策略，仍保留v4读取。旧开关开启且loop关闭继续M1，不改写历史。

## 实现定位

M1：schemas/orchestration.py、services/planner.py、orchestration.py、aggregation.py；M2a：schemas/agent_runtime.py、planner_loop.py、services/react_runtime.py、planner_loop.py、planner_loop_orchestration.py、planner_loop_state.py、agent_results.py。学术扩展对应 *_v5 模块，不放宽旧版类型。共享预算在 run_budget.py，步骤审计在 models/repositories/agent_steps.py，前端协议与组件在 services/plannerLoop.ts、components/PlannerLoopStatus.vue。

基础 Schema 不导入服务/仓储；metadata 联合入口在 schemas/chat_metadata.py，按版本分派。协调者唯一写快照，运行时只发内部事件。依赖注入和可信输出绑定不能由模型自由文本替代。

## 13. 验收矩阵与文档完成标准

| 场景 | 必须验证的结果 |
| --- | --- |
| 独立场馆+账单查询 | 同批并行，Planner收到真实类型输出并最终合并，来源不串任务 |
| 首次资料不足，补充检索可解决 | knowledge本任务改查询或下一批新增任务；有真实新证据，结束不超过预算 |
| 查询可用性后预览预约 | 上一批结构化字段绑定，条件服务端求值；聊天零业务结果写入 |
| 条件不成立/支付能力缺失 | 不生成预览；分别condition_not_met/unsupported_capability，不猜欠费或价格 |
| 子任务正常结束但缺参数 | execution completed、needs_clarification、resolved=false；不循环猜槽位 |
| 预览后回答失败/COMMIT响应丢失 | SQL恢复既有预览，零重复prepare；保留任务失败与待确认提示 |
| 部分查询超时、兄弟成功 | 兄弟保留；白名单只读至多一次补试，无进展或上限停止 |
| Planner重复任务/伪造证据/遗漏目标 | 服务端拒绝，不能靠新ID或改写文字绕过 |
| 最终合并遗漏失败/引用不存在/超时 | 固定renderer降级，不再次执行子任务；关键状态仍展示 |
| 3批/8任务/16工具/40LLM/父deadline | 每个上限恰好拦截，预留终止预算，不越界后再检查 |
| 停止/断线/租约恢复 | 未完成取消，任务/步骤/预览可恢复，GET零执行 |
| 前端与旧历史 | v1–v4、局部错误继续流、多次检索来源、停止/迟到事件、独立预览确认 |

新增行为先写失败测试，使用同步屏障验证并发；SQL/Alembic 集成检查落库、权限、审计和未知提交状态，HTTP模型替身检查传输。真实供应商、外部依赖、浏览器和镜像另列证据；当前未通过的全量项见验证记录。

验证范围见统一验证记录。真实模型目标解释、语义充分性和引用忠实度抽样，以及真实MySQL/Redis并发、浏览器端到端与交付镜像重建未执行；不把离线Schema校验视为语义正确证明。M2b同批复杂DAG、同域多笔预览仍后置。

## 首次规划与复评故障恢复

`planner_recovery.decide_with_recovery` 对网络、限流、模型超时、上游暂时不可用进行有限重试。各规划阶段合计每父 run 最多增加一次物理请求，每次仍受 `PLANNER_REVIEW_TIMEOUT_SECONDS=8` 和父剩余期限限制，保留最终合并与保存时间及至少一个模型额度。退避使用查询退避配置和 0.8–1.2 抖动；不重试鉴权、格式、权限或 SQL 错误。

首次规划耗尽后返回 PLANNER_REVIEW_TIMEOUT 或 PLANNER_UNAVAILABLE，说明尚未启动子任务；不能要求核对不存在的业务结果。已有子结果时复评耗尽，停止新增任务，按已有证据校验目标状态并固定合并，保留成功报告、来源、预览和未完成原因，不重放工具。最终成功仍以 SQL 提交为准。

默认 M2a 配置预算至少覆盖 `intent + summary + (max_rounds+2)×review + backoff×1.2 + max_rounds×ceil(tasks_per_round/concurrency)×task_timeout + compose + finalize`，当前默认组合约 280.6 秒，建议父超时/租约为 300/330 秒。Settings 校验实际组合，不能仅放大子阶段 timeout。公式是可行性约束，不是服务延迟承诺。
