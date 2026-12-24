# Planner 闭环、结构化通信与子 Agent ReAct 设计

2026-12-21 MCP/学术增量已实现、默认关闭：四领域MCP经ToolGateway接入，父动作/改写预算一次预占。academic_agent/research_papers、paper证据、独立v5状态支持g1–g5，仍每批4/总8任务/并发2/最多3批；SQL按已存Agent/purpose核对能力，恢复只结算、不重放。 见 [实施记录](../implementation-mcp.md)、[MCP设计](mcp-tools.md) 和 [学术设计](academic-agent.md)。下文原阶段范围保持历史含义。

2026-12-21检索入口已统一：Planner的RecallController使用retrieve，专业ReAct使用memory_retrieve，服务端映射retrieve_memory，支持语义/关键词/时间/混合/顺序浏览，模型生成参数并主动分页。MemoryRetrievalResult独立私人传递，不进入可信证据/绑定/DomainOutput；SSE仅retrieve安全活动，公开步骤显示tool/retrieve_memory。每次原子扣一次父动作及专业步骤，每消费者4次/父run8次，最后一步仍只能finish；模型Schema按剩余能力展示，新入口耗尽不会重新展示旧搜索。全量汇总核对同retrieval_id的连续完整页面，候选耗尽不等于全库覆盖。旧search/query_history动作仅兼容解析，完整契约见 [统一检索设计](unified-memory-retrieval.md)。

后续增量 [三级记忆](three-level-memory.md) 已实现，2026-12-20已加入情景来源原文回查：Planner使用自己的RecallController，专业Agent通过memory_search/memory_read_source主动取得独立私人observations。它们不进入可信输出/证据/跨批绑定；内部动作在公开步骤映射为tool/search_memory或tool/read_memory_source，无私人正文。本文“不引入跨会话记忆”仅描述最初M2a交付边界；后续契约以三级记忆设计为准。验收场景表是目标，实际已测/未测以 [实施记录](../implementation-planner-react.md)、[记忆实施记录](../implementation-three-level-memory.md) 和 [交接](../HANDOFF.md) 为准。

更新日期：2026-12-17。状态：**M2a代码已实现，默认关闭，离线自动化见实施记录**。用户在文档完成后授权编码；保留全部既有未提交改动。代码阶段未修改运行环境；后续按用户授权完成本机开发库备份与0006迁移，迁移当时未改配置/重启/调用模型；用户后续已开启M2a并反馈简单试用可用，本轮文档核查未改运行环境。见 [实施记录](../implementation-planner-react.md)、[实施计划](../superpowers/plans/2026-12-17-planner-react-orchestration.md)，M1作为开关关闭时的兼容策略保留。

## 1. 已确认方向与阶段边界

用户明确希望：PlannerAgent 负责规划和分配任务，子 Agent 返回后再由 Planner 评估、合并；未解决时允许继续规划，直到已解决、需要用户参与或无法继续。子 Agent 采用 ReAct 结构，通信返回结构化字段，不返回完整思维链。已确认的“部分失败保留成功结果”“停止取消未完成任务”和业务独立确认规则继续生效。

本方案称为 **M2a**，实现应用内有界的规划/执行/评估循环和结构化任务结果。每一批独立任务并行执行，下一批可引用前批已提交结果；通过多批推进依赖，不一次生成任意 DAG。**M2b** 再处理同批复杂 DAG、同域多笔业务预览和操作级草稿隔离。M2a 不引入 LangGraph、MCP、动态 Agent/Skill、跨会话记忆或独立工作进程。

| 项目 | 当前 M1 代码 | M2a 代码 |
| --- | --- | --- |
| Planner | 至多一次独立任务规划 | 首次规划、每批后评估/追加规划、最后合并 |
| 汇总 | ResultRenderer 固定拼接各任务结果 | Planner 基于已验证结果生成结构化最终回答；固定 renderer 保留为降级 |
| 完成判断 | 折叠任务技术终态 | 执行状态、业务结果、用户目标分别判断 |
| 子 Agent | 场馆/账单有界工具循环；资料固定 RAG；通用一次回答 | 共用有界 ReAct 协议，按能力可直接 finish 或使用工具/检索 |
| 数据传递 | 文本、来源、preview_ids | 类型化输出、证据引用、未解决事项、依赖绑定 |
| 版本 | metadata v3，task_id=t1…t4，0005 | 新 metadata v4；任务 ID t1…t8；新增0006审计步骤迁移 |

“最多3批执行、8任务、并发2”等是本方案的工程默认值，不声称用户逐项指定。代码阶段若调整，先同步预算、类型和验收。新策略默认关闭；代码及本机开发库head均为0006，用户当前配置已开启M2a（300/330秒）；正式验收范围见交接。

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

~~~json
{
  "goal_ids": ["g1"],
  "agent_id": "venue_agent",
  "purpose": "prepare_reservation",
  "search_query": null,
  "objective": "按用户原先指定的日期和时段准备预约预览",
  "request_excerpt": "如果该时段可用就帮我预览预约",
  "input_bindings": [
    {"kind": "output_ref", "source_task_id": "t1", "output_id": "o1", "source_field": "venue_id", "target_field": "venue_id"},
    {"kind": "output_ref", "source_task_id": "t1", "output_id": "o1", "source_field": "date", "target_field": "date"},
    {"kind": "output_ref", "source_task_id": "t1", "output_id": "o1", "source_field": "start_time", "target_field": "start_time"},
    {"kind": "output_ref", "source_task_id": "t1", "output_id": "o1", "source_field": "end_time", "target_field": "end_time"}
  ],
  "execution_condition": {"kind": "availability_is_true", "source_task_id": "t1", "output_id": "o1"},
  "supersedes_task_id": null
}
~~~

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

示例中runtime方法职责由第12节文件地图与实施计划定义。默认第4步（配置为5时第5步）若仍要动作则拒绝执行并生成AGENT_STEP_LIMIT结果，不先执行工具后才发现没有完成额度。任务/父deadline在每次模型调用、动作执行和提交前检查。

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

~~~json
{
  "schema_version": 1,
  "task_id": "t1",
  "round_no": 1,
  "agent_id": "venue_agent",
  "goal_ids": ["g1"],
  "execution_status": "completed",
  "outcome": "answered",
  "answer": "模拟查询显示该时段可用。[E1]",
  "outputs": [{
    "output_id": "o1",
    "type": "venue_availability",
    "evidence_refs": ["e1"],
    "data": {
      "venue_id": "gym-a", "date": "2026-12-18",
      "start_time": "18:00", "end_time": "19:00", "available": true,
      "observed_at": "2026-12-17T10:00:00+08:00", "simulated": true
    }
  }],
  "evidence_refs": ["e1"],
  "unresolved_items": [],
  "preview_ids": [],
  "error": null,
  "elapsed_ms": 120
}
~~~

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

以下配置已加入Settings、.env.example和可选Compose；代码实现时未修改真实.env；用户后续已启用，本轮仅核查。代码默认配置如下：

| 配置 | 推荐默认/硬上限 | 范围 |
| --- | --- | --- |
| RUNTIME_INPUT_MAX_TOKENS | 24000 | 三种结构化模型请求的保守输入上限 |
| PLANNER_LOOP_ENABLED | false | 同时MULTI_AGENT_ENABLED与INTENT_ENABLED为true才选M2a |
| PLANNER_MAX_ROUNDS | 3 / 3 | 执行批次，包括首次；停止评估不占新执行批次 |
| PLANNER_MAX_TOTAL_TASKS | 8 / 8 | 所有批累计，不因失败/复用退款 |
| PLANNER_MAX_TASKS_PER_ROUND | 4 / 4 | 每批同Agent至多一任务 |
| PLANNER_REVIEW_TIMEOUT_SECONDS | 8 / 15 | 首次/复评每次上限，无网络自动重试 |
| PLANNER_COMPOSE_TIMEOUT_SECONDS | 12 / 20 | 最终合并一次 |
| REACT_MAX_STEPS | 4 / 5 | 每任务动作决策，包含finish |
| REACT_MAX_RETRIEVALS | 2 / 2 | 每knowledge任务检索次数，计共享工具额度 |
| ORCHESTRATION_MAX_TOOL_CALLS | 16 / 16 | 查询、预览、检索合计，执行前互斥预占，不退款 |
| ORCHESTRATION_MAX_LLM_CALLS | 40 / 40 | 分类、摘要、Planner、改写、动作决策/回答全部实际LLM请求 |
| ORCHESTRATION_FINALIZE_RESERVE_SECONDS | 8 / 最少5 | SQL结算、降级和父终态保留 |

沿用M1并发默认2与任务超时35秒。启用M2a时CHAT_TOTAL_TIMEOUT_SECONDS推荐300、RUN_LEASE_SECONDS至少330；旧默认120/150不自动修改。启动校验要求父超时覆盖分类5+摘要5+(max_rounds+1)×review8+max_rounds×ceil(4/2)×task35+compose12+reserve8=272秒；使用配置实际值计算，依赖执行不延长父deadline。lease需大于父超时并至少预留30秒恢复宽限。

Planner控制决策至多4次（初次+3批后各一次）、compose至多1次，总计至多5次Planner模型请求。预留最后一次复评/合并的调用数；worker启动前校验剩余工具/LLM/时间预算。若未剩compose额度直接用固定renderer。每个实际LLM请求在可替换传输边界reserve一次，避免分类、RAG改写等旁路超额；Embedding调用仍由检索次数及现有超时约束，不混称LLM调用。

stop条件包括用户停止、断线、父deadline、最大批次/任务/动作/请求次数、无进展、需要用户输入/确认、无支持能力。fatal存储/身份/权限/审计故障立即取消未完成任务；普通子失败保留兄弟结果，是否补只读任务由规则和Planner共同决定。预算耗尽属于有记录的部分终止，不声称解决。

新增错误码拟定：PLANNER_DECISION_INVALID、PLANNER_REVIEW_TIMEOUT、PLANNER_COMPOSITION_INVALID、PLANNER_COMPOSITION_TIMEOUT、AGENT_ACTION_INVALID、AGENT_RESULT_INVALID、TASK_BINDING_INVALID、TASK_EVIDENCE_INVALID、ORCHESTRATION_NO_PROGRESS、ORCHESTRATION_BUDGET_EXHAUSTED。外部error仍含code/message/request_id；fatal错误沿用既有代码，不能被包装成可重试子错误。

## 10. 持久化、版本与恢复

### 10.1 新metadata v4

不原地放宽v3的不可变计划与t1…t4约束。v4固定字段为 schema_version=4、answer_mode=auto、strategy=planner_loop、routing、goals、rounds、tasks、evidence、final_answer、termination、usage_breakdown。仍一个父ChatRun、一条assistant消息、幂等指纹v2；新增策略只由接受运行后服务端选择一次并保存，不能中途改变开关切换。

goals是GoalSnapshot列表：goal_id、intent、spec（规划前为null，首次提交后为冻结GoalSpec）、assessment（初始pending）。tasks是TaskSnapshotV4列表：assignment、status（pending/running/completed/failed/interrupted）、steps、report（非终态为null），终态status必须与report.execution_status一致。final_answer/termination在对应提交前为null；规划前rounds/tasks/evidence可为空。轮次只在计划通过、实际启动批次时追加，最终一次复评写入最后一批；初次直接终止不伪造第1批。初始规划失败时保留槽位及安全错误，通过确定性提示恢复，不伪造有效GoalSpec。

持久化保留完整执行契约；SSE、历史和运行GET统一调用public_metadata投影，assignment只含任务身份/目标/能力目的/简述，TaskReport不发outputs，GoalSpec不发request_excerpt。业务完整字段由业务面板授权GET读取。每个执行事件携带已提交的公开v4快照，前端验证追加及终态不变。

rounds记录round_no、plan_status、task_ids、review_status、validated_decision、safe_reason_code；tasks保存TaskAssignment的最小投影、步骤安全摘要、TaskReport。task终态不变，轮次/任务只能追加；goal评估可从pending更新，已satisfied目标不得被悄悄删去，刷新证据须新任务并保留历史。未验证模型提议不落成功状态。

v4总JSON上限512KiB、每TaskReport含证据引用最多40KiB、每任务answer16KiB、所有证据快照最多96KiB、FinalAnswer正文最多32KiB。每次提交前检查总预算；Planner/动作/合并输入统一受RUNTIME_INPUT_MAX_TOKENS默认24000保守token（UTF-8字节计数）限制，并取LLM_CONTEXT_WINDOW扣除4096输出与chat_token_reserve后的较小值；输出4096。模型请求剔除步骤审计和重复绑定来源、压紧Schema，超限在发送前拒绝，不静默裁掉问题/目标/证据。大结果不能只取前半段并声称完整；可用有界证据投影或确定性降级，超限记结构化失败。

协调者是唯一metadata写入者；ReActRuntime只发内部事件。每个任务start、步骤终态、任务终态、复评和最终结果提交后才向SSE发布。最近已提交快照与候选分离，防止持久化失败被清理逻辑写成成功。证据数据与TaskReport在同一次metadata事务提交。

### 10.2 0006迁移

代码当前head为0006_agent_steps；已在隔离库验证迁移，并按后续用户授权完成开发库备份与升级。0006新增：

- tool_calls补可空step_no整数，索引(run_id,task_id,step_no,created_at,id)；task_id现有VARCHAR(8)可容纳t1…t8，只调整v4路径的Schema校验，v3仍限制t1…t4。
- 新增agent_steps：id UUID、run_id、conversation_id、user_id、task_id、step_no、action_kind、action_name、status、safe_summary JSON、error_code、elapsed_ms、created_at、finished_at。唯一(run_id,task_id,step_no)，父run/会话外键沿用既有归属约束。
- agent_steps只记录安全动作摘要；tool_calls继续业务工具审计，二者通过run/task/step关联。检索也必须有step审计；metadata不代替SQL审计。

2026-12-17 实际开发库迁移补充：新agent_steps沿用0001/0003的InnoDB、utf8mb4、utf8mb4_bin，保证复合外键与chat_runs字符排序规则一致。MySQL的DDL可能在版本更新前已提交，因此0006在线执行时先检查本迁移新增列/索引/表；仅跳过结构一致的已存在对象，缺失部分继续创建，结构不符立即停止。只通过Alembic完成恢复，不手动修改alembic_version、不关闭外键检查、不改变旧表排序规则。升级前保存整库SQL备份与旧行哈希；独立MySQL测试覆盖数据库默认排序规则不同以及部分DDL已提交后重入。

步骤status固定为running/succeeded/failed/blocked/interrupted，action_kind为tool/retrieve/finish，action_name为静态工具名、knowledge_search或finish；safe_summary只含安全动作标签、字段名及错误/结果分类，不含参数值。步骤登记必须早于任何工具/检索执行，finish同样记录验证结果；无效模型动作记录AGENT_ACTION_INVALID，不能获得执行权。任务关闭统一结算悬空动作/工具。预览ID及preview_committed标记与业务预览在同一事务写入tool_calls.result_summary，投影/响应丢失后仅查SQL恢复，不重放prepare。0005旧行step_no=null，旧模式无需新步骤对象但新ORM部署前仍须迁移。SQLite base→head→0005→head→base和MySQL离线DDL、旧行保留、唯一索引及活动任务权限均需测试。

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

现有/chat/stream请求和四种answer_mode不变，独立/intent/route仍not_dispatched。新增strategy路径只用于auto多目标，M2a执行的四类专业Agent全部使用统一ReActRuntime；显式chat/knowledge/tools及auto单目标继续旧接口与行为。若内部复用新runtime，必须通过旧结果/事件投影兼容测试；不把M2a多轮策略顺带用于单目标，不在本阶段改变路由门槛。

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

停止后保留已完成卡片和真实预览；迟到事件不得复活终态任务。未知事件/版本或不合法跳转进入错误与GET恢复路径。部署先迁移0006并部署支持v4的前后端，再开启新开关；关闭PLANNER_LOOP_ENABLED只改变新运行策略，仍保留v4读取。旧开关开启且loop关闭继续M1，不改写历史。

## 12. 模块文件与接口

以下为实现模块地图，实际差异与验证见实施记录。

| 文件 | 职责/接口 |
| --- | --- |
| backend/app/schemas/agent_runtime.py（新增） | GoalSpec、TaskAssignment、AgentAction、ActionObservation、TaskReport、DomainOutput、EvidenceRef |
| backend/app/schemas/planner_loop.py（新增） | PlannerLoopRequest、PlannerLoopDecision、GoalAssessment、FinalAnswerDraft/FinalAnswer、metadata v4与严格事件payload |
| backend/app/schemas/chat_metadata.py（新增） | v1–v4联合解码入口，仅依赖schema，旧版本不变量保留 |
| backend/app/adapters/agent_runtime.py（新增） | AgentActionModel.propose_action(request) → AgentAction；复用现有模型传输，不接数据库 |
| backend/app/adapters/planner.py、llm.py | 新增decide_loop(request)和compose_answer(request)替换协议；保留M1 plan_tasks |
| backend/app/services/react_runtime.py（新增） | ReActRuntime.run_task(assignment, context, emit) → TaskReport；propose/execute_action/validate_finish/limit_result |
| backend/app/services/agent_results.py（新增） | 可信类型输出/证据构建、结果校验、BindingRegistry和GoalValidator |
| backend/app/services/planner_loop.py（新增） | PlannerLoopService.decide(state) → ValidatedDecision；compose(state) → FinalAnswer；TaskLedger/进展/控制循环 |
| backend/app/services/planner_loop_orchestration.py、planner_loop_state.py、run_budget.py（新增） | 批次单协调者、状态追加与共享预算 |
| backend/app/services/orchestration.py、dispatch.py | 复用单协调者/并发/取消；新增v4策略，不放宽v3不变量 |
| backend/app/services/agents/*.py、agent.py | 专业策略接统一runtime；旧模式通过适配保留行为 |
| backend/app/services/rag.py、tools.py、business.py、workflow.py | 检索适配、完整性/Decimal投影、白名单、审计、共享额度、预览去重与核实 |
| backend/app/models/agent_steps.py、repositories/agent_steps.py（新增） | 步骤审计start/finish/settle、归属校验、历史与恢复 |
| backend/app/models/tools.py、repositories/tools.py、chat.py | step关联、v4追加不变量、终态/lease恢复 |
| backend/migrations/versions/0006_agent_steps.py（新增） | 仅迁移结构，保留历史版本 |
| frontend/src/services/plannerLoop.ts、components/PlannerLoopStatus.vue（新增） | v4严格解码/状态机；独立组件显示批次与步骤 |

依赖方向：基础schema不导入服务/Repository；agent_runtime可复用既有知识/业务只读类型，planner_loop依赖agent_runtime，M1 schema不反向导入v4。新的metadata联合解码入口放独立chat_metadata模块，repositories/API从入口分派v1/v2/v3/v4，避免循环导入。共享Quota协议放基础schema，不让工具服务导入Planner服务。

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

代码阶段必须先失败测试再实现，使用同步屏障验证并发；真实Repository/Alembic集成验证落库、权限、审计和未知提交状态；模型HTTP替身验证实际传输。后端全量、前端测试/构建和迁移检查通过后才声称代码完成。真实供应商抽样、专用MySQL/Redis、浏览器和交付镜像如未执行单列，不复用M1的482/37作为M2a成绩。

本轮代码验收见实施记录。真实模型目标解释、语义充分性和引用忠实度抽样，以及真实MySQL/Redis并发、浏览器端到端与交付镜像重建未执行；不把离线Schema校验视为语义正确证明。M2b同批复杂DAG、同域多笔预览仍后置。

