# 多 Agent 任务规划、并行执行与结果汇总

2026-12-21 MCP/学术增量已实现、默认关闭：academic可作为M1原4任务之一，五目标needs_split零执行；M2a新v5支持第五目标，保持每批4/总8/并发2等预算。学术上游失败保留其他成功结果/预览；旧v3/v4保持独立严格解析。 见 [实施记录](../implementation-mcp.md)、[MCP设计](mcp-tools.md) 和 [学术设计](academic-agent.md)。下文原阶段范围保持历史含义。

本文保留M1契约：MULTI_AGENT_ENABLED=true且PLANNER_LOOP_ENABLED=false时选择M1；两者true时使用 [M2a](planner-react-orchestration.md)，支持跨批依赖但不支持同批任意DAG。120/150秒为默认值，本机当前300/330秒；状态见 [交接](../HANDOFF.md)。

2026-12-17 设计衔接：本文保留**已实现 M1**的一次规划/确定性汇总契约。用户新确认的Planner规划→子Agent ReAct→结构化结果→Planner评估/合并/有界重规划，已单独细化为 [M2a技术设计](planner-react-orchestration.md) 和 [实施计划](../superpowers/plans/2026-12-17-planner-react-orchestration.md)，M2a代码已实现并默认关闭，见 [实施记录](../implementation-planner-react.md)。本文后段M2方向以新文档为准；同批复杂DAG和同域多笔预览归M2b，不与M2a混称已实现。

更新日期：2026-12-17（M1正文及证据保留2026-12-16基线）。状态：**M1 已实现并通过自动化验证；代码默认关闭；本机库0006、当前配置选择M2a，用户简单试用反馈可用，正式验收单列**。本文指导单意图 auto 之后的增量，实施步骤见 [开发计划](../superpowers/plans/2026-12-16-multi-agent-orchestration.md)。已实现基线见 [专业 Agent 设计](specialist-agents-and-auto-chat.md) 和 [实施记录](../implementation-specialist-agents-auto.md)。

## 1. 用户决定、交付边界与架构选择

用户已确认：多意图由核心 Planner Agent 拆分任务、分配专业 Agent，独立任务由服务端并行调用；一个子任务失败时保留其他成功结果，并明确标注失败事项。用户主动停止生成时取消整轮。用户随后要求实现，M1 代码与验证见 [实施记录](../implementation-multi-agent.md)。

MULTI_AGENT_ENABLED=false 时，多意图仍返回 completed / needs_split / skipped。开启且PLANNER_LOOP_ENABLED=false时执行本文M1流程；条件/依赖或同域多预览仍提示拆分。独立 POST /api/v1/intent/route 始终只返回决策，execution_status=not_dispatched。

| 范围 | M1：首个代码阶段 | M2：后续阶段 |
| --- | --- | --- |
| 任务 | 两至四个独立任务，每个专业 Agent 最多一个任务 | M2a分批绑定结构化结果；M2b同批复杂DAG/同域多预览 |
| 规划 | 一次 Planner 输出严格计划；不重试、不动态重规划 | M2a新增首规/批末评估/有界重规划 |
| 调度 | 并发上限默认 2，按队列执行，任务失败互不取消 | 有向无环图拓扑调度，满足前置条件才执行 |
| 汇总 | 服务端按计划顺序确定性排版，保留原始已验证答复 | M2a由Planner合并，验证证据/目标/状态，固定汇总降级 |
| 写边界 | 只允许已有查询和预览；确认仍独立 HTTP | 延续相同确认与幂等边界 |
| 恢复 | 一个父 run、一条 assistant 消息、持久化任务状态；不续跑 | 可恢复调度必须另有持久化执行协议，不能凭本设计自动启用 |

M1/M2 的划分、并发值和汇总方式是本文根据现有代码提出的实现默认值；用户确认的是 Planner 分工与部分失败原则，并未单独确认这些参数。后续实现可在保持边界的前提下调整并同步文档。

选择应用自身的轻量编排服务，复用现有 Agent、SQL 审计和 SSE。固定遍历 target_agents 无法解释任务分工、条件或数据依赖，因此不作为执行方案。引入编排框架会增加状态与生命周期迁移，当前规模不需要新增依赖。Planner 是编排内部角色，不加入四目标注册表，不成为新的意图或 answer_mode。

## 2. 职责与完整链路

~~~mermaid
flowchart TD
    A[同一次幂等 auto 请求] --> B[接受父 run 并启动]
    B --> C[现有意图识别一次]
    C -->|single_agent| D[现有单目标执行]
    C -->|clarification| E[现有澄清提示]
    C -->|multi_agent 且开关关闭| F[现有拆分提示]
    C -->|multi_agent 且开关开启| G[准备一次只读记忆快照]
    G --> H[Planner Agent 一次规划]
    H --> I[服务端严格校验与任务编号]
    I -->|需澄清或依赖不支持| J[保存提示 零子任务]
    I -->|独立计划有效| K[有界调度与共享预算]
    K --> L[复用通用与资料 Agent]
    K --> M[复用场馆与账单 Agent]
    L --> N[逐任务校验并持久化]
    M --> N
    N --> O[按计划顺序汇总 成功与失败均明确]
    O --> P[正文 metadata 父终态同事务保存]
    P --> Q[done 或父级 error 快照恢复]
~~~

| 组件 | 负责 | 接口边界 |
| --- | --- | --- |
| IntentRoutingService | general/knowledge/venue/billing 分类及候选目标 | 不拆任务，不分配工具权限 |
| PlannerService + PlannerModel 适配器 | 请求与有限上下文转为类型化独立任务计划 | 无工具执行能力，无用户身份/预算控制字段 |
| MultiAgentOrchestrator | 计划校验、任务队列、限流、取消、汇总与持久化顺序 | 由 ChatService 调用；不直接处理 HTTP |
| AgentExecutor | 执行一个明确目标，校验其事件、来源、预览和终态 | SingleAgentDispatcher 与多任务共用；不再次分类 |
| 四专业 Agent | 处理分配到的任务，复用各自服务与工具策略 | 不写父 metadata，不生成兄弟任务，不直接发父文本 |
| ChatService / ChatRepository | 父 run、lease、幂等、事件序号、检查点及最终事务 | 只有一个状态写入协调者；SQL 是事实来源 |
| ResultRenderer | 固定格式按序组装已验证结果和安全错误提示 | 不再调用 LLM，不推断跨域事实或自动确认 |

父请求的 user_id、conversation_id、run_id、消息 ID 来自已校验的服务端上下文。子任务只有 task_id，不创建子 ChatRun/Message，不调用 chat accept，不占用第二个会话活动运行。

## 3. Planner 输入、输出与校验

### 3.1 输入与信任边界

PlannerRequest 包含原始 message（沿用 8000 字符入参上限）、路由的 intents/target_agents、有限会话摘要与完整近期轮次、服务端 Asia/Shanghai 当前时间、四种固定能力描述和首版约束。记忆来自第 6 节的同一个 PreparedMemory；不复制完整私人工具结果、凭据或任意历史。输入总预算默认 6000 个保守估算 token，超限返回 PLANNER_CONTEXT_LIMIT，不静默裁掉当前问题。

历史、用户文本和检索内容均为数据，不能覆盖系统规划规则。适配器复用现有 LLM 配置但保持独立协议，便于替换供应商；只请求一次有界 JSON，无 function tools，不要求或保存思维链。实际模型是否支持服务端结构化输出不能替代本地校验。

### 3.2 原始输出协议（schema_version=1）

固定字段：schema_version、decision、reason_code、tasks；额外字段拒绝。decision 为 execute / needs_clarification / needs_split。reason_code 与 decision 配对：execute 仅 independent_tasks；needs_clarification 仅 ambiguous_scope；needs_split 为 dependency_required / conditional_request / same_domain_conflict / unsupported_scope。面向用户的提示由服务端按代码生成，不直接展示模型理由。

execute 的 tasks 有 2–4 项，每项字段如下。非 execute 的 tasks 必须为空。

| 字段 | 类型/边界 | 含义 |
| --- | --- | --- |
| intent | 四类 IntentId 之一 | 必须与 agent_id 静态映射一致 |
| agent_id | 四类 AgentId 之一 | 必须在本次路由目标集合内 |
| request_excerpt | 1–1000 字符 | 当前原文中的连续原样片段，含该任务必要条件；服务端检查 substring |
| objective | 1–1000 字符 | 只描述该任务，保留限定条件与否定，不替用户补业务参数 |
| depends_on | 空数组 | M1 必须为空，非空是无效协议；依赖请求应整体返回 needs_split |

~~~json
{
  "schema_version": 1,
  "decision": "execute",
  "reason_code": "independent_tasks",
  "tasks": [
    {"intent": "venue", "agent_id": "venue_agent", "request_excerpt": "查一下体育馆今晚是否有空位", "objective": "查询体育馆今晚是否有空位，缺少具体时段则追问。", "depends_on": []},
    {"intent": "billing", "agent_id": "billing_agent", "request_excerpt": "列出我的未缴账单", "objective": "列出当前用户的未缴账单。", "depends_on": []}
  ]
}
~~~

示例原文为“查一下体育馆今晚是否有空位，并列出我的未缴账单”。是否需要追问由专业 Agent 和业务 Schema 判定，Planner 不把“今晚”编成固定时段。

### 3.3 服务端完整校验

1. JSON 字节上限 16 KiB；拒绝重复键、非有限数、非完整 JSON、截断、Markdown 包裹、额外字段、类型强转、超长字符串和未知枚举。严格 Pydantic 模型校验成功才进入领域校验。
2. execute 必须覆盖本次路由的全部目标，集合相等、每个目标恰好一次；不允许丢掉账单任务、加入新目标或重复同一业务 Agent。intent/agent 必须匹配；顺序按计划数组固定。
3. 不接受模型提供 task_id、用户/资源归属、工具名/Schema、执行代码、URL、deadline、预算或确认指令字段。服务端生成 t1…t4，仅在父 run 内唯一，持久化主键语义为 (run_id, task_id)。
4. request_excerpt 必须是原问题的原样片段；objective 仅为任务说明。子 Agent 同时收到原问题与该片段，系统规则要求原文约束优先；业务工具仍独立校验槽位与权限。子串校验只能验证来源，不能证明语义拆分正确，需靠功能样例验收，不宣称杜绝模型误分。
5. “如果没有欠费再预约”“按查询到的费用生成账单”等条件/依赖必须整体拒绝并提示拆分；M1 不删除依赖边后并行执行。不确定任务是否独立则返回 needs_clarification。原文含显式条件而输出 execute 的负面样例必须验收；模型遗漏仍属已知语义风险。
6. 对需要两笔不同预约或两笔不同账单的跨域请求返回 same_domain_conflict。当前草稿按 (conversation_id, kind) 合并，多个同类写预览可能互相取消；M1 不改变这个业务模型。查询和一个同类预览可在单任务原有工具循环内顺序完成，不承诺批量预览。

有效的 needs_clarification/needs_split 是正常结束，零子 Agent、零业务工具、零回答模型；Planner 本身已调用一次。解析/Schema/覆盖关系失败是 PLANNER_INVALID_PLAN，父 run failed，不伪装成用户歧义，不重试或回退通用 Agent。供应商故障分别为 PLANNER_TIMEOUT / PLANNER_UNAVAILABLE，保留安全错误。若配置最大任务数小于本次目标数，在调用 Planner 前按 unsupported_scope 提示拆分。

固定提示建议如下，保存在服务端而非由 Planner 自由生成：ambiguous_scope 为“请分别说明每个事项要查询的内容或要预览的操作，我再为你处理。”；dependency_required / conditional_request 为“这些事项需要前一步的结果或条件判断。当前请先发送前一步问题，再根据结果发送后续事项。”；same_domain_conflict 为“同类的多笔预约或账单预览需要分别处理，请每次发送一笔，并核对对应预览。”；unsupported_scope 为“这次需要处理的事项超出当前范围，请拆分后分别发送。”。提示不声称任何事项已执行。

## 4. 子任务协议、状态和结果语义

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

## 5. 并发、预算、取消与故障隔离

### 5.1 首版推荐配置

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

### 5.2 调度规则

一个协调者管理 bounded queue（最多 32 个内部事件）和任务结果映射，worker 只上报类型化事件。按 ordinal 入队；任务终止即释放并发槽，不能等待排在前面的任务先显示。默认最多两个 Agent 流同时执行，Planner 在子任务前结束。所有模型请求也受这两个活动任务的范围限制，不允许任务内部额外无界并行。

child_deadline=min(父 deadline - finalize reserve, 任务开始时间 + task_timeout)；业务 Agent 再取自身 30 秒上限，单工具再取 5 秒上限。排队时间仍消耗父预算。到达执行截止点，未完成/未启动任务标记 failed，error.code=TASK_TIMEOUT / TASK_NOT_STARTED，并尽量用预留时间提交部分结果。

共享 ToolBudget 用异步互斥保护检查并消耗额度；必须在工具审计 start 和实际执行前获得一个额度，失败/被拦截调用也不返还。单 Agent 原有 max_steps/max_tool_calls 继续生效。额度耗尽的任务返回 MULTI_AGENT_TOOL_LIMIT，不取消兄弟；无条件重试仍禁止。只允许原有六项工具，场馆四项/账单两项执行层隔离继续生效。

### 5.3 局部失败与父级失败

- 子模型超时/协议失败、资料依赖失败、工具业务校验失败、单任务预算耗尽：记录该任务 failed，发 task_error，其他独立任务继续。不能使用首次异常就取消所有 worker 的默认行为。
- 数据库不可写、父 run/会话归属失效、lease 失效、审计不能可靠落库、协调者内部不变量损坏：父级失败，停止所有未结束任务；不得把不可审计的工具当成功。资源权限错误由服务端阻断，不尝试换用户/Agent；父身份失效整轮终止，某个具体资源拒绝属于该任务失败。
- 用户点击现有“停止生成”造成请求中止，或 SSE 连接断开：沿用现有取消语义，整轮 interrupted，主动取消 worker 并等待清理；浏览器刷新从 GET 快照读取，不续跑。
- 父硬超时与预留时间内数据库失败：尽力保存已完成结果后父 failed，分别 CHAT_TIMEOUT / RESULT_PERSIST_FAILED；不能发 completed/done 承诺未落库内容。租约恢复只中断未终止任务，不重放 LLM/工具。

取消必须关闭模型异步流、回收业务 Agent 的 producer/queue 任务，并完成可用的审计终态写入。每次工具/预览事务仍检查父 run 的 _live；取消不能回滚已提交预览或声称后台 I/O 从未发生。租约恢复对遗留 running 审计按既有规则标 interrupted。

## 6. 会话记忆与任务输入隔离

当前每个 Agent 自己调用 MemoryService._load，可能压缩摘要并改缓存。直接并行复用会造成重复摘要、context_version 变化和共享会话状态竞争。改造为：

1. MultiAgentOrchestrator 在 Planner 前调用 memory.prepare(user, cid, run_id)，完成一次归属检查、必要的单次摘要和上下文预算检查，返回不可变 PreparedMemory。摘要仍最多 5 秒、512 tokens，保留现有失败策略。
2. PreparedMemory 字段为 conversation_id、context_version、summary、completed_pairs、retrieval_history。序列使用不可变结构，内容仅来自已完成父轮次；不含当前正在生成的子任务或原始工具结果。只在当前 run 生命周期使用。
3. Planner 和四个 Agent 从同一个快照渲染上下文；memory.build / build_knowledge / retrieval_history 新增可选 prepared/task 参数，不再各自 _load、摘要或刷新缓存。RAG 改写也用该快照，历史只用于理解，不成为新证据。
4. 各 Agent 系统规则、当前任务、证据和工具 Schema 分别组装，兄弟输出不相互注入。不得用可变 list 拼接污染快照。
5. 父最终提交完成后刷新 Redis 一次；context_version 按既有父轮次机制更新一次。分类发生在 prepare 前，RoutingSummary.context_version 保留分类时版本，另保存 memory_context_version，不为版本差异再次分类。

资料检索使用当前任务 request_excerpt 作为 task_query，结合快照中的有限历史改写；原问题与 objective 仅作为受约束的任务背景，不把整段多域问题直接当检索 query。业务 Agent 的底层 AgentService._run 当前会替换首条 system 消息，改造必须在该处重新注入服务端任务范围规则，不能只在 memory.build 添加后又被覆盖。原问题中的否定/时间/条件优先于 Planner 改写，工具槽位必须来自原文/已授权 SQL 草稿，不能来自推测。

新签名必须兼容显式 chat/knowledge/tools 和 auto 单目标。partial_success 的父正文可进入后续 completed 历史，但包含固定失败标题且不含失败任务的半截事实；摘要规则必须保留“失败/未执行/待确认”的限定，不把预览总结为已预约/已出账。失败/中断父轮次沿用现有不进入 completed 上下文规则。

## 7. 汇总、引用、正文与使用量

M1 不增加自由生成的 Summarizer Agent。ResultRenderer 按计划 ordinal 依次生成领域标题、任务正文、待确认/追问标记或安全失败提示。这样不会把一次查询变成预约成功，也不需要额外模型调用。跨来源推理和更流畅的融合回答留待单独验收。

子任务文本先在服务端有界缓冲，原有 TextDelta 不发父 message_delta，也不逐字符持久化。完整 AgentResult 验证成功后，保存 content 和任务状态，再发 task_result。最终父 message_delta 只承载确定性汇总正文，分块发送前先保存正文检查点，最终正文与 metadata/父终态同事务保存。工具和检索状态可以实时显示，不能将交错的两个 Agent 文本拼成一段。

每任务正文上限 16 KiB UTF-8，完整序列化 TaskSnapshot 上限 28 KiB，超限 TASK_RESULT_LIMIT；总最终正文上限 80 KiB，metadata JSON 上限 128 KiB（含来源和快照）。这些是现行协议硬限制，内存、SQL 和前端校验一致；不得裁掉引用/预览后宣称成功。候选任务过大则保存小型失败快照（无半截正文/knowledge，保留已验证预览），兄弟继续。四任务最多 112 KiB，剩余空间供固定有界头部；仍须持久化前预检总字节数。整轮汇总超限是 MULTI_AGENT_RESULT_LIMIT，父失败并保留已持久化任务；前端提供任务卡查看。

资料引用保留每个 Knowledge Agent 原有 S1…S10。身份为 (run_id, task_id, source_id)，M1 只会有一个 knowledge 任务，但也按此分组。父正文每个领域区块引用其任务内来源；前端来源键与定位必须含 task_id，不能把兄弟任务的 S1 混用。GET knowledge/chunks 权限/版本校验继续复用。cited_source_ids 必须是对应检索事件中真实 source_id 的子集，失败任务不保留已引用集合。

使用量保存 usage_breakdown={preparation: usage|null, planner: usage|null, tasks: [{task_id, usage|null}], complete: boolean}；preparation 包含本轮分类/摘要，task usage 只有覆盖该任务全部模型调用才算完整。usage 只允许 prompt_tokens/completion_tokens/total_tokens 三个非负整数。模型未提供的项不能当 0；complete 仅在分类、摘要、Planner、改写、工具决策和回答等所有实际调用都报告完整使用量时为 true。兼容的父 usage 仅在可完整汇总时返回总和，否则 null。当前适配器不能完整上报时 complete=false，task.usage=null，不把局部回答数字装进该字段。不能将局部数字宣称为真实整轮成本；日志可另记已报告回答使用量、调用次数与耗时，须说明统计范围。

## 8. 业务预览、权限与持久审计

### 8.1 一任务一业务域与独立确认

venue_agent 只执行 list_venues/check_availability/list_reservations/preview_reservation；billing_agent 只执行 list_bills/preview_bill；general/knowledge 无业务工具。Planner 不持有工具权限。所有身份和资源授权继续在服务端工具与服务层处理，请求文字中的 user_id 不用于查询。

场馆和账单草稿种类不同，可以作为两个独立任务并行生成各自预览。预览依然 10 分钟到期，必须通过授权 GET 恢复完整字段，再由用户分别点击确认；确认请求含 preview_id、confirmed=true、独立幂等键。聊天里的“全部确认”“确认预约并缴费”不能批量确认，不能注册 confirm_* 工具。

### 8.2 审计归属改造

M1 前 tool_calls 只有 run_id，不能仅给 SSE 加 task_id 来恢复历史。M1 通过 **Alembic 0005_tool_task_id** 添加 nullable task_id VARCHAR(8) 和索引 (run_id, task_id, created_at, id)。down_revision=0004_business；M1引入0005_tool_task_id，当前代码head为0006_agent_steps；本机已在备份后升级0006；升降级回归使用隔离测试库，其他环境需单独核对。旧数据和非多任务运行 task_id=null；新多任务工具 task_id 必须为 t1…t4，并检查属于该父计划。

ToolContext、ToolActivity、ToolCallRepository.start/finish/list_for_runs 与 AgentService._run 全链路传递 task_id。模型无权提供/修改该值，SQL 归属检查继续包含 user/cid/run；task_id 不单独构成授权。不新建任务表，最多四个任务快照存现有 Message metadata JSON，由单协调者串行更新；工具相关性用独立列保障审计与查询。未来需要跨进程续跑时再评估任务表。

AgentExecutor 校验预览时，在既有 user/cid/run/agent/tool_call_id 校验上额外匹配 task_id、成功工具记录的 preview_id、预览类型/有效状态/到期时间。兄弟任务生成的合法 preview_id 不能被当前任务冒领。

任务在预览已落库后回答模型失败时，真实预览不能消失：协调者按该任务成功审计记录收集实际 preview_ids，验证后在失败任务中保留，显示“本事项回答失败，存在已保存预览，请查看后决定是否确认”。顶层 preview_ids 是所有已验证、仍可访问的任务预览去重合集，不是预约/账单结果。恢复时业务面板仍用授权 API 读取实际状态，包括已取消/已过期；不得只依赖模型最后的 AgentResult。

审计只增加任务 ID、状态、耗时和安全摘要，不保存完整 Planner 请求、原始工具参数/结果、提示词、模型推理或密钥。任务 content 属于受权聊天记录，沿用私人消息访问控制，不复制到日志或通用审计。

## 9. metadata v3、事务、幂等与恢复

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

## 10. SSE 与前端契约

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

一条任务完成事件的 payload 示例（父出口另加 request_id/conversation_id/run_id/event_seq）：

~~~json
{
  "type": "task_result",
  "task": {
    "task_id": "t2", "ordinal": 2, "intent": "billing", "agent_id": "billing_agent",
    "status": "completed", "answer_status": "answered", "content": "当前没有未缴的模拟账单。",
    "knowledge": null, "preview_ids": [], "error": null, "elapsed_ms": 420, "usage": null
  }
}
~~~

前端 TypeScript 解码按版本区分，不将 v3 强转 v2。新增 MultiAgentStatus.vue 显示“规划中/等待/执行/完成/失败/中断”与各领域卡片；TaskSnapshot 校验 agent/intent 映射、唯一 ID/ordinal、状态和正文/来源一致性。坏事件使用现有错误与 GET 恢复路径，不能显示伪造完成。

Pinia 以 (run_id, task_id) 更新任务，以 tool_call_id 更新工具；过期 run/会话切换/生成标记隔离沿用现有逻辑。父正文到来后任务卡默认只展示状态与查看详情入口，避免重复显示整段回答。资料按 task 分组，BusinessPanel 展示所有本人预览并分别确认。规划失败、部分失败与停止后的已完成结果都能由快照/刷新恢复，不靠仅存浏览器内存的计划。

上线顺序必须先部署能解码 v3 的前端与后端，再显式开启 MULTI_AGENT_ENABLED；未知 v3 客户端不得被承诺兼容。开关关闭只阻止新多任务运行，不改写历史 v3 或正在执行的计划。

## 11. 场景与验收期望

| 用户请求/情形 | 期望 |
| --- | --- |
| “查体育馆场地，并列出我的账单” | Planner 给 venue+billing，两任务独立执行，按计划顺序汇总 |
| “查图书馆借阅规定，同时看看我的预约” | knowledge RAG + venue 查询；资料引用有任务归属，预约资源限本人 |
| “给我预览今晚预约，并预览一笔打印费账单” | 两种草稿分别补槽位/预览，不创建 Reservation/Bill；两个独立确认按钮 |
| 场馆查询成功，账单供应依赖失败 | 父 completed/partial_success，显示场馆成功和账单失败；不取消成功结果 |
| RAG 无证据，账单查询成功 | 两任务 completed；资料标 insufficient_evidence，不能生成无来源校园事实 |
| “查一下这个，再帮我处理那个” | 规划澄清或既有路由澄清，零子任务执行 |
| “如果没欠费，才帮我预约” | M1 提示拆分，零子任务执行；不能同时先生成预约预览 |
| “查场馆，然后把它的价格写入账单” | M1 dependency_required，零子任务执行；M2 再支持数据依赖 |
| “分别预览两笔预约，再看我的账单” | M1 same_domain_conflict，不并发改同一预约草稿 |
| “确认上述两项” | 不因 Planner 获得确认权限；仅提示查看预览并分别点按钮 |
| 停止时已完成一个任务 | 取消其余任务，父 interrupted；已完成任务与真实预览可恢复 |
| 重复发送同 client_request_id 或刷新 | 同一个 run，Planner/任务/预览调用次数不增加 |

## 12. M2 的依赖规划与数据传递方向

以下保留M1阶段提出的后续方向。2026-12-17起，M2a以 [Planner闭环与ReAct设计](planner-react-orchestration.md) 为准：依赖通过后批引用前批已提交输出实现；本节同批任意DAG、同域多预览隔离属于M2b，不能据此扩大M2a范围。

此节用于后续设计衔接，不属于 M1 待办。M1 遇到依赖要整体提示拆分，不能只执行其中一部分来猜测用户意愿。

M2 计划增加 schema 新版本，任务可声明 depends_on（已存在任务 ID）、input_bindings 和可选 execution_condition。服务端检查重复 ID、悬空引用、自依赖、环、最大深度/节点数、目标能力、输入类型和整轮预算后才执行；只调度入度归零且条件满足的任务。失败前置使后继 blocked，不影响独立分支；条件不成立为 skipped，不能伪装成技术失败。

数据传递只能引用服务端定义的具名类型输出，例如 VenueAvailabilityResult 的 venue_id/start_at/end_at 或 AuthorizedBillSummary 的金额/币种。input_bindings 通过固定字段名绑定，类型与来源授权重新校验；不能用 JSONPath 任意读取私人对象、执行表达式/代码，或从自然语言答复解析金额/资源 ID。现有 AgentResult 只有文本/来源/preview IDs，尚无这类业务输出，需先新增受约束的 DomainResult 并保留工具证据，不能假设文本就是结构化结果。

条件从固定枚举和授权结构化值求值；涉及跨资源操作仍执行目标服务的权限/Schema 检查。任务传递预览不能替用户确认，生成账单预览不等于付款。同域多个预览需要先将草稿键和预览替换规则隔离到操作级，另行迁移/并发验证。动态 Agent、递归 Planner、无限重规划、跨会话记忆、MCP 和多智能体自由对话不随 M2 自动引入。

## 13. 实现影响、测试与发布要求

已新增模块：schemas/orchestration.py、adapters/planner.py、services/planner.py、services/orchestration.py、services/aggregation.py；复用 services/dispatch.py 提取 AgentExecutor。其余精确文件地图与 TDD 步骤见 [实施计划](../superpowers/plans/2026-12-16-multi-agent-orchestration.md)。不引入新的 Agent 框架或任务队列。

必须先写失败测试，覆盖严格计划、覆盖关系、提示注入、依赖拒绝、正常并行、共享预算竞态、局部失败、父取消、超时、归属失效、审计失败、跨任务预览冒领、摘要只执行一次、同域草稿冲突、幂等与崩溃恢复、旧版本兼容和前端关键交互。并行测试使用同步屏障/事件证明两个任务确实同时启动；不只比较耗时。

代码阶段完成前运行后端全量、前端测试/构建、Alembic 临时 SQLite 升降级与 MySQL 离线 DDL，必要的真实依赖测试使用独立库。真实模型功能抽样与正式质量评测分开；本轮代码未调用真实供应商；最终自动化证据见实施记录。433/30 等数字为单意图历史基线。

发布先迁移 nullable 审计列，默认关闭开关，部署前后端，验证旧三种显式模式与 auto 单目标，再启用受控多任务。回退可关闭新运行开关，保留 v3 解码与审计列以读取历史；不要在有多任务数据时直接降级旧后端或删除列。开发配置启用、开发库迁移和进程重启属于后续运行步骤，本轮未执行；测试迁移只在隔离 SQLite。

## 14. 实现补充（2026-12-16）

现行实现增加 TOOL_AUDIT_UNAVAILABLE（审计不可用，父级失败）及 ORCHESTRATION_STATE_INVALID（拒绝计划/终态篡改）安全错误。明确条件、常见数据依赖和同域多预览在 PlannerService 中保守预检，可零 Planner 调用返回拆分；其他请求至多调用一次 Planner。预检可能多拒绝，不能代替模型语义验收。

TaskSnapshot/metadata/父事件 payload 均严格校验；ChatEvent 放 schemas/orchestration.py。ResultRenderer、Orchestrator 每运行实例、最近已提交快照隔离和 Repository 状态迁移检查共同防止未提交候选显示为成功。工具 task_id 校验、运行中任务匹配、审计故障整轮终止及任务关闭后的 SQL 结算已实现。

当前适配器使用量不完整，usage_breakdown.complete 固定 false，各阶段值可空。原计划的真实模型抽样未执行；真实 MySQL/Redis 及浏览器端到端验收未执行。前端实际组件编译渲染与状态/确认交互自动化通过。完整命令、结果与启用要求见 [实施记录](../implementation-multi-agent.md)。
