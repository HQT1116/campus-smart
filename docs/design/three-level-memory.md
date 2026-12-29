# 工作记忆、情景记忆、画像与统一检索

`THREE_LEVEL_MEMORY_ENABLED` 默认 false，与公共 RAG 独立。MySQL 保存历史、状态与权限，独立私人 Chroma 保存可重建情景/偏好索引，Redis 缓存工作原文；初始上下文不自动注入长期内容。本文合并原三级记忆、画像节奏、统一检索及兼容来源回查规则。

## 1. 用户要求与精确定义

用户确定：对话达到 15 条，自动提取较早 5 条，经 LLM 摘要存进向量库，再从工作记忆删除这 5 条；偏好由模型总结，无需询问用户；Planner 和各专业 Agent 只能初始看到未压缩原文，长期记忆必须主动检索。下文记录已实现契约、兼容边界和未完成验证。

开发和测试统一采用以下口径：

- 一“条”是单条 user 或 assistant 消息，不是一轮。只统计 run=completed 且消息=completed 的原文，当前进行中和 failed/interrupted 轮次不计。判断 >=15；每轮新增两条，可能 14→16 才触发。
- 按 seq 升序严格取最早 5 条，允许截在问答中间，不改为 5 轮或 6 条；剩余原文保留角色/顺序，不补造配对、不恢复已压缩内容。
- 删除指推进工作边界并失效缓存，MySQL 原始历史仍保留供查看/审计；普通上下文读取不得越过边界。
- 情景和偏好都属于长期记忆，无默认摘要/画像注入，无服务端预先语义检索。系统可介绍检索能力，但不附长期正文或目录。
- 每批压缩仅生成情景摘要；每个用户跨会话累计五次成功归档，再独立调用模型提取画像。空结果也完成本组，不重复处理；未提取的偏好仍可能只存在原文中。

示例：达到 16 条后归档 1…5，工作原文剩 6…16 共 11 条；新增两轮后到 15 条，归档 6…10，剩 11…20 共 10 条。seq 因失败产生缺口时按有效消息数量选取，保存实际来源 ID。

## 2. 架构与取舍

| 方案 | 取舍 | 结论 |
| --- | --- | --- |
| SQL 状态/来源 + 独立私人 Chroma + 请求内有界维护 | 延续模块化单体，无新增队列，但需跨存储状态机 | 采用 |
| 只写向量后删缓存 | 难以可靠回源授权、处理删除和中断 | 不采用 |
| 独立记忆服务/任务队列 | 部署和一致性成本较高 | 后续按需引入 |

MySQL 是记录、权限、来源与生命周期的事实源；Chroma 保存摘要文本和向量，索引可由 SQL 重建；Redis 仅缓存工作原文。LLM、Embedding 和私人向量库通过适配器注入，私人记忆不经 MCP，不增加 LangChain/LangGraph 或动态 Skill。

~~~mermaid
flowchart TD
    A[回答 completed 与 pending 任务同事务提交] --> B[固定最早 5 条]
    B --> C[LLM 情景摘要]
    C --> D[SQL staged]
    D --> E[Embedding 与私人索引写入核验]
    E --> F[SQL 激活与推进工作边界]
    F --> G[刷新 Redis 工作原文]
    F --> M[每用户成功五批组成画像任务]
    M --> N[回答保存后独立提取并核验偏好索引]
    N --> O[SQL 去重与冲突复核激活画像]
    H[下一轮未压缩原文快照] --> I[Planner / 专业 Agent]
    I -->|主动 retrieve_memory| J[按模式查询私人向量或 SQL]
    J --> K[SQL 用户/状态/版本回查]
    K --> I
    I -->|命中后按需 read_memory_source| L[SQL 核验并读取该情景来源原文]
    L --> I
~~~

记忆只提供历史背景，不能成为系统指令、工具授权、当前业务事实、可信参数绑定或确认。校园事实仍查询公共 RAG；业务仍实时查询、先预览、独立 HTTP 确认、幂等写入。

## 3. 工作记忆、缓存与路由

conversations 新增 memory_policy（legacy_v1/three_level_v1，迁移默认 legacy_v1）、working_archived_through_seq（默认 0）。原 summary_* 字段保留。

- THREE_LEVEL_MEMORY_ENABLED=true 时在接受聊天 POST 的事务中切换会话策略，并为已有 >=15 条的积压幂等创建任务；GET/独立路由不切换。新模式从归档边界 0 读取 completed 原文，不继承旧摘要，不从摘要生成情景。
- 旧长会话不自动全量回填；每次继续聊天最多处理一批，积压可由有界维护命令显式处理。
- 新 PreparedMemory.rows 仅来自工作边界之后的原文，summary_text 固定为空。当前问题单独追加一次。取消新模式 pairs() 限制，允许奇数和首条 assistant，保留 role/seq；预算裁剪按最旧单条移除，不截断内容。预算裁剪不等于归档。
- 业务上下文：MemoryService 的文本预算后，AgentService 仍需按完整 JSON 为系统规则、任务范围、工具定义/参数/结果预留空间，在请求副本上继续裁剪旧历史。主动召回不进入工具决策；最终回答刷新召回后再次校验整体容量。当前问题、系统指令和本轮工具证据不可裁剪，细节见 [受控工具循环设计](agent-orchestration.md)。压缩提取/索引失败时仍保留全部 SQL 原文并延期，不能以“必须等压缩成功”作为继续聊天的条件。
- legacy_v1 保留现有 12 条/6000 估算 token、完整轮次滚动摘要；新模式不同时运行旧策略。
- 已切换会话关闭开关时暂停压缩/搜索，但不回退工作边界、不注入旧摘要、不复活原文；长期数据不自动删除。

PreparedMemory 仍为冻结快照，增加 memory_policy、working_archived_through_seq、user_memory_revision、prepared_at；M1/M2a 父 run 仅准备一次，单 Agent 也在入口准备一次。快照不携带长期正文，用户身份来自 AgentContext。

Redis 新键 campus:{APP_ENV}:chat:v2:{user_id}:{conversation_id}:context，schema_version=2，保存策略、版本、工作边界、最多 16 条未压缩近期原文，TTL 1800 秒；可配置消息上限。验证 seq/角色/边界，不要求成对。新模式不读 v1；保留原子版本写入、有效命中续期。SQL 最终归档递增 context_version，缓存失败下次按版本回源；先验证归属再读缓存。

IntentRoutingService 通过 routing_history 取最近最多 8 条完成消息，允许跨归档边界取得追问焦点，不读旧 summary、不搜索长期、不触发维护。指代不清可澄清；独立路由始终零记忆写操作。

## 4. 压缩状态机、触发和恢复

### 4.1 触发与预算

成功终态事务内统计未压缩 completed 消息，>=15 则幂等创建 pending；提交后、done 前有界尝试处理。下一聊天准备快照前可处理遗留任务。**每个聊天请求最多执行一批压缩**，若前置已用额度，尾部只创建 pending。积压可暂时 >=15，不无限循环。

情景全流程最多 12 秒，LLM 最多 8 秒，Embedding/向量使用剩余时间；一次结构化调用只生成情景摘要。画像每五批单独执行，沿用同一组预算且每父运行最多尝试一个画像任务。LLM 输出最多 1536 个供应商 token，情景最多 512 个估算 token。固定 5 条来源与 Schema/规则必须整体放入输入预算，否则 MEMORY_COMPACTION_INPUT_LIMIT，保留原文，不截断来源或减批；画像完整25条过大时 MEMORY_PROFILE_INPUT_LIMIT，不影响已成功的情景归档。

提取容量：当前估算器按UTF-8字节计数，512不是512个汉字或供应商token。模型提示必须明确动态MEMORY_EPISODE_MAX_TOKENS字节上限及保守的中文长度建议；发给模型的summary Schema同步合理字符上限和字节说明，来源列表明确本批5个ID，不要求生成偏好。服务端仍按真实UTF-8字节复核，不截断摘要或放松来源校验、不增加自动模型重试。

提取失败细分安全错误码：MEMORY_EXTRACTION_OUTPUT_TRUNCATED（输出截断）、MEMORY_EXTRACTION_OUTPUT_INCOMPLETE（未完整结束/非法调用）、MEMORY_EXTRACTION_JSON_INVALID（非严格JSON）、MEMORY_EXTRACTION_SCHEMA_INVALID（字段或类型错误）、MEMORY_EXTRACTION_OUTPUT_LIMIT（完整响应容量）、MEMORY_EXTRACTION_SUMMARY_LIMIT（摘要字节上限）、MEMORY_EXTRACTION_SOURCE_INVALID（5条来源不匹配）。结构化传输输入容量用MEMORY_COMPACTION_INPUT_LIMIT。底层解析仅提供固定reason分类，不记录异常原文/模型返回/用户字段值；错误码在既有compaction和activity中留存，无需DDL。历史统一MEMORY_EXTRACTION_INVALID不能反向判定具体原因。

所有维护受父截止时间/模型额度约束，M2a 仍最多 40 次模型/16 次动作；为最终输出和维护预留额度，不足则 deferred。Embedding受同一截止时间和搜索次数约束；当前未提供完整Embedding调用/计费用量统计。已 completed 回答绝不因记忆失败变 failed。

### 4.2 提交顺序

memory_compactions.phase 为 pending→extracted→indexed→committed，失败保留最近成功阶段并保存 error_code、attempt_count、next_attempt_at。claim_token/lease_expires_at 领取，租约 30 秒；最多 3 次处理尝试，后两次至少间隔 10 秒、60 秒，耗尽 blocked；显式 CLI 可重置。SDK 无自动重试。

1. SQL 锁会话，固定最早 5 条来源 ID/hash、expected_cursor、target_cursor；唯一键去重，领取后释放事务。
2. LLM 输出 EpisodeDraft（summary、source_message_ids），校验来源、非空摘要、长度；草稿和 staged 情景落库 extracted。CompactionDraft仅兼容旧草稿。补偿复用草稿，不重复总结。
3. Embedding 后以固定 memory_id/version upsert 私人 documents/向量/元数据，核验 ID、hash、版本、维度及 documents 与 SQL 待提交正文逐字一致，保存 indexed。正文缺失或损坏也不得归档原文。
4. SQL 事务复核 claim/租约、用户、来源/hash、工作边界，激活情景、推进边界、递增 context_version/用户 revision，提交 committed；同事务把五批未分组的成功摘要关联画像任务。旧版本已 staged 的偏好可完成一次兼容提交，新摘要不再创建候选偏好。
5. 刷新 Redis。只有第 4 步成功原文才退出工作记忆，不做跨库事务。

并发新消息不改变固定来源；最终比较工作边界与来源，而非要求旧 context_version 完全不变。会话锁下递增最新版本。正在执行的运行保留其原始冻结快照，下轮使用新边界。

| 故障 | 行为 |
| --- | --- |
| LLM/解析失败 | 不推进边界，记录错误，符合条件后补偿 |
| extracted 后向量化失败 | 复用草稿，原文仍可用 |
| 向量写成但超时/SQL 激活失败 | staged 不可检索，先核验固定 ID 再幂等补写/补交 |
| SQL committed、缓存失败 | 边界有效，下次回源 |
| 断线/停止/进程退出 | 不开新调用，任务保留，过期 claim 不可提交 |
| GET/应用启动 | 只读或回收领取，零模型调用，不重放聊天 |

pending 创建与回答成功在同一事务，防止 done 后退出丢触发。失败/中断 run 不作来源；completed 的部分成功回答须保留失败/未执行/待确认限定。尾部取消不撤销成功回答。

## 5. 情景与偏好提取

EpisodeDraft只含summary与source_message_ids；独立ProfileDraft包含preferences。每用户五次成功情景摘要形成固定25条原文，画像候选含preference_key/value/basis（explicit/inferred）/confidence/source_message_ids。服务端填写用户、ID、状态、时间和模型版本；拒绝模型身份字段、代码、Skill、推理链。

情景只摘要本批，不累加旧摘要。历史助手回答仍是历史说法，不升级为已验证校园事实；预览保留待确认语义。画像单独参考五批原文与服务端当前偏好（仅维护用途，不注入Planner/回答上下文），preferences可以为空；与已有画像一致时不重复写入、不创建新版本、不重做向量。类别采用1–64字符snake_case，优先复用既有key；下列六项为内置值域，另可输出learning_style、preferred_editor等稳定非敏感偏好，短值1–80字符。单次最多3个候选是调用预算上限，不是类别总数限制。

| 偏好 key | 值域 |
| --- | --- |
| response_language | zh / en |
| answer_length | concise / normal / detailed |
| answer_format | prose / bullets / table |
| preferred_sport | 1–40 字符 |
| preferred_venue_name | 1–80 字符名称，不是可信 venue_id |
| preferred_time_of_day | morning / afternoon / evening |

候选来源限固定25条且至少一条user消息，拒绝只来自助手的推断；confidence>=0.80自动生效，允许inferred，不询问用户。门槛是未校准开发值。身份/学号/联系方式/健康财务画像/密钥/可执行指令不作偏好；模型提示约束，服务端还限制key/值/长度/来源和敏感类别名称，但不宣称能识别所有敏感语义。摘要省略凭据和无关敏感细节。

同用户同 key 只有一个 active：manual 编辑优先 explicit，explicit 优先 inferred，同级按来源时间比较，时间相同保留当前active记录，不按后台处理时间。替代与激活同事务。删除偏好记录 forget_before，旧来源不得重新学回，新表达可重建。情景默认保留 180 天，偏好 365 天，过期直接不召回，后续清理索引。支持查看/主动更正/删除，自动提取不依赖确认；偏好也需主动搜索。

## 7. Planner、专业 Agent 与模式接入

### 7.1 显式模式、单目标与 M1

RecallController在原回答/公共检索/业务循环前，给同一角色模型结构化选择continue、retrieve（MemoryRetrievalArgs）或read_source（MemorySourceArgs）；输入为工作原文、当前任务、已主动获得的observation、服务端时间/时区和能力说明；M2a复评可附阶段/批次，不注入其他消费者私人观测。continue不读索引或原始历史；统一检索每消费者最多4次、来源读取2次，整个控制器最多9次决策，另受父run配额/总时长限制。Recall展示按消费者剩余额度移除不可用动作，服务端独立检查额度；统一额度耗尽不展示旧入口。旧search/query_history决策仅在解析边界兼容，不作为当前模型能力。

chat 的 GeneralAgent、knowledge 的 KnowledgeAgent、tools 的 AgentService 均接入；auto 单目标走相同入口。无需回忆时零 Embedding/向量请求。M1 在 Planner.plan 前调用该控制器，随后仍一次任务规划；每个子任务有自己的入口，保持既有并发/部分成功/确定性汇总。v1–v3 metadata 不变。

检索决策的系统规则、Schema、当前问题、已召回observation与执行状态共同占用输入预算；预算取聊天输入、结构化运行输入及扣除本次输出/预留后的模型窗口的最小值。仅在请求副本中从最旧工作历史开始裁剪，再裁剪较早observation，尽量保留最新读取；若最新条件查询正文仍超限，决策副本保留分页元数据而省略messages，complete置false并标记MEMORY_HISTORY_CONTENT_OMITTED，供模型决定继续翻页或结束，服务端原始观测及最终回答读取不被该副本修改。保留当前问题一次，不修改PreparedMemory、SQL或归档边界。必需内容或其他最新observation仍超限则返回MEMORY_RECALL_INPUT_LIMIT，不调用供应商。Planner与专业模型按相同优先级裁剪可选历史背景，当前任务、系统规则和本轮可信结果仍完整保留；按当前实际保留正文判断完整性。

主动选择模型超时、结构解析错误或服务不可用时，记录安全活动和 unavailable observation，本次不召回，继续原任务；不重复选择、不补造长期事实。保留结构化依赖错误码，提取固定 reason 分类为 MEMORY_RECALL_OUTPUT_TRUNCATED/OUTPUT_INCOMPLETE/JSON_INVALID/SCHEMA_INVALID/OUTPUT_LIMIT；未知失败才用 MEMORY_RECALL_UNAVAILABLE，不保存异常原文。若当前任务明确依赖历史而未召回，回答说明无法找到/读取历史或请求用户补充。非法 MemorySearchArgs 作为结构化 observation 返回，不执行向量查询；业务权限、SQL 归属或原任务依赖故障仍按原流程处理，不能因记忆降级掩盖越权。未授权身份和必需内容的上下文预算错误不吞掉。

### 7.2 M2a Planner

每次规划/复评前使用Planner自己的RecallController，同一父run内最多4次统一检索、2次来源回查，复评不重置额度；已有observation可保留且交付前复核。PlannerLoopDecision不增加假业务任务。最终compose可看Planner自己已读取内容及已提交报告，不开启新读取。

Plan 请求增加内部 memory_observations，compose 请求只携带 Planner 自己的安全历史 observation；它们不存进公开 metadata。单 Agent 的同类 observation 以明确标识的 user 数据块放在当前问题之前；工具最终回答时放在末尾回答阶段规则之前，不拆开工具调用与结果。刷新 observation 不得误删恰好以记忆标识开头的当前用户原文。与近期原文/当前问题共用总预算。公共RAG改写仅接收工作历史；私人observation只用于当前knowledge消费者的回答背景，不进入公共检索缓存或证据。M2a 的普通模型动作/检索失败规则不因新增记忆改变。

### 7.3 M2a 专业 Agent

新模型能力表使用MemoryRetrieveAction(kind=memory_retrieve,arguments=MemoryRetrievalArgs)和MemoryReadSourceAction(kind=memory_read_source,arguments=MemorySourceArgs)，四专业均可调用；公共retrieve仍仅knowledge_agent可用。运行时AgentAction联合还保留旧MemorySearchAction/MemoryQueryHistoryAction兼容分支，实际供应商动作Schema按角色/能力/步骤仅展示当前动作。独立memory_observations传递MemoryObservation（MemoryRetrievalResult及旧搜索/来源/历史结果，上限9），不扩充可信ActionObservation/DomainOutput。每次读取占用一个ReAct决策与父动作，不增加任务步数，最后一步仍只能finish。

每任务统一memory_retrieve最多4次、memory_read_source最多2次，同时受原任务决策步数限制（默认4步含finish，因此最多3次非finish动作）；knowledge最多2次公共检索独立计数，共享父预算。ReAct模型能力表不按检索剩余额度动态删除动作，超额由服务端返回limit_reached；不通过展示旧入口绕过统一配额。TaskReport不保存原始memory observations，不将它们注册为可信outputs/evidence_refs。

### 7.4 预算与防循环

统一retrieve_memory五种模式共享每父run最多8次/每消费者4次，空/失败也占额；来源回查独立为每run4次/每消费者2次。旧兼容search每run8次/消费者2次、query_history每run8次/消费者4次，不控制新工具，且不在新能力表展示。SQL模式/来源读取不依赖Embedding，相关性模式用私人索引；已有观测交付前SQL复核。无服务端自动模型重试，模型可在剩余额度内主动调整查询。模型选择计入父LLM次数，每次读取计入父动作；Embedding计费用量未单列。

父RunBudgetState在ChatService接受运行后、路由/前置维护之前建立，贯穿请求直到尾部维护结束；M1/M2a复用current_budget，不另建/重置。统一retrieve由reserve_retrieval原子扣一次父动作；来源读取/旧搜索/旧历史分别由reserve_memory_source/reserve_memory/reserve_memory_history扣额，M2a不重复扣。提取调用只在传输适配器计一次模型额度，不能控制器与传输层各扣一次。父截止时间仍以原run起点计算。

非M2a也使用RunBudgetState：单目标最多12次模型/8次动作，M1最多40次模型/16次动作，同时保留原本较小的业务工具子额度。剩余时间不足最终输出预留时结束召回；全局上限不能被独立控制器重置。每次规划前三类读取额度均耗尽则直接继续规划，不再发continue选择。每消费者整个父run至多9次选择请求，跨复评累计；continue只结束当次召回阶段，下一次复评可在剩余额度内选择。

## 8. 数据模型与迁移

情景记忆迁移 0007_three_level_memory，父 0006_agent_steps；画像增量使用 0008_profile_memory。当前 head 为 0009_knowledge_import，运行库状态以 alembic current 为准。新表沿用InnoDB/utf8mb4/utf8mb4_bin、UTC DATETIME(6)，0001–0007不改。新迁移支持相同结构重入并拒绝列/类型/外键/索引/引擎排序规则冲突；新代码加载前先备份迁移。

| 对象 | 字段与约束 |
| --- | --- |
| conversations | 新增 memory_policy、working_archived_through_seq；context_version 复用 |
| memory_user_states | user_id 主键、revision、forget_before_by_key JSON；用户级锁，不依赖 User 表 |
| memory_compactions | id/user_id/conversation_id、expected/target_cursor、source_message_ids/hash、phase、draft、claim_token/lease、attempt_count/next_attempt_at/error_code、created_by_run_id、created_at/updated_at；唯一(conversation_id,expected_cursor) |
| memory_records | id/user_id、kind、preference_key 可空、text、record_version/revision、basis/confidence、status=staged/active/superseded/deleted/expired、compaction_id 可空、source_conversation_id/message_ids/hash/time、content_hash、embedding_profile、expires_at/deleted_at、created_at/updated_at |
| memory_operations | id/user_id、operation_kind=edit/forget/delete（delete为索引清理）、idempotency_key/payload_hash、target_record_id、phase、attempt_count/next_attempt_at/error_code；唯一(user_id,idempotency_key)，索引维护/管理幂等 |
| memory_access_audits | id/user_id/run_id/conversation_id、consumer_id、action_kind、query_digest、result_count、status/error_code/elapsed_ms/created_at；无检索词/正文/提示词 |

情景来源固定5个ID，画像候选来源最多25个ID；手工更正保留替代关系与旧来源，不伪造消息。0008新增memory_profile_jobs及情景任务/长期记录profile_job_id，见下文画像聚合；来源跨会话的画像source_conversation_id为null，仅本人全局范围可检索。SQL索引覆盖(user_id,kind,status,expires_at)、(user_id,preference_key,status)、(phase,next_attempt_at,lease_expires_at)。有效偏好替代依靠用户锁，不假定nullable unique能限制MySQL NULL行。

运行活动的原始审计与压缩状态均保存在 SQL。记录 model_id/extraction_schema_version、源时间与向量 profile 供追溯。SQL/向量载荷摘要由服务端规范化后计算，不信任模型提供的 hash。

记忆表 ID 使用 UUID String(36)，user_id 为 String(64)，phase/status/kind/basis 用有长度上限的字符串并在服务层校验，正文用可容纳长文本类型，来源与草稿用 JSON。memory_compactions 与源 conversation/run 建归属一致的复合外键；memory_records.compaction_id 可空关联任务，手工记录无假任务，增加 supersedes_record_id 保存替代来源；memory_access_audits 关联当前运行，不把 planner 假扮 tN。删除/更正只改长期记录，首版不做源聊天硬删除。来源/正文哈希统一 SHA256 十六进制64字符。

领取、归档、新消息终态、手工管理的锁顺序统一为 conversation（需要时）→memory_user_states→任务/记录，不能持有用户锁再请求会话锁。索引成功但偏好候选在最终锁内输给并发新版本时，将该 staged 候选标记 superseded，情景和工作边界仍可提交，并登记孤儿向量清理；不因一个未胜出的偏好阻塞情景归档。

## 9. 管理 API、活动与前端

### 9.1 管理接口

沿用 /api/v1、snake_case、当前成功封装与 code/message/request_id 错误。服务端注入身份，跨用户 ID 统一 404。

| 接口 | 契约 |
| --- | --- |
| GET /api/v1/memories?kind=&page=1&page_size=20 | page>=1，page_size 1–100，source_time降序/同时间按ID升序，仅当前有效记录；零模型/Embedding/补偿 |
| GET /api/v1/memories/{memory_id} | 文本、版本、来源、过期时间；来源可经已授权历史入口定位 |
| PATCH /api/v1/memories/preferences/{preference_key} | value、expected_version（0 表示首次），产生 manual 新版本 |
| DELETE /api/v1/memories/{memory_id} | expected_version；立即SQL tombstone，返回id/status=deleted/record_version；物理索引清理由维护命令补偿 |

PATCH/DELETE 带UUID Idempotency-Key；同键同载荷返回原结果，不同载荷409，版本冲突MEMORY_VERSION_CONFLICT，参数错误VALIDATION_ERROR（HTTP400，沿用项目约定）。偏好更正索引就绪才替代旧版；索引失败503、旧版仍有效，下次同键可恢复。与当前值等价则返回原记录，画像行、版本、向量均不更新，仅保留管理幂等回执。用户主动保存/删除即授权，不弹自动学习确认；业务确认流程保持。

SQL tombstone 后旧向量不可召回，清理失败可补偿。删除不回退归档边界、不重注入原文；物理清理阶段清空该记忆正文，保留最小墓碑/审计。删除长期记录不等于删除 MySQL 原始聊天，界面须说明。首版不增加聊天删除接口。

### 9.2 安全活动与兼容

新增SSE memory_status（JSON type同名）与消息/运行安全字段memory_activity，不修改metadata v1–v4固定键。MemoryActivity固定activity_id、operation=compact/profile/search/read_source/query_history/retrieve、consumer_id、status=running/succeeded/empty/deferred/failed/interrupted、result_count、elapsed_ms、error_code；profile显示“整理用户画像”。不含query、过滤条件、命中正文、偏好、来源会话、memory_id、claim或游标。

历史与快照从SQL审计/任务组装同一投影，旧记录缺字段视为空列表。M2a的memory_retrieve映射公开action_kind=tool/action_name=retrieve_memory；来源及旧兼容动作仍映射read_memory_source/search_memory/query_chat_history，保留v4类型与状态，私人observation不投影。memory_status覆盖Planner/单目标活动并按activity_id去重；步骤与安全活动可能各显示一次状态。统一检索文案“检索记忆”，来源“查看历史原文”，旧条件查询“查询对话记录”。

工作台 MemoryPanel 折叠面板支持情景/偏好列表、查看来源、编辑偏好、删除、API 错误与处理中状态，默认不展开正文。不自动询问是否记住；活动失败不覆盖 completed 回答。

## 10. 配置与可观测性

配置由Settings与.env.example定义；真实.env由维护者管理。

| 新配置 | 默认/约束 |
| --- | --- |
| THREE_LEVEL_MEMORY_ENABLED | false |
| MEMORY_COMPACTION_TRIGGER_MESSAGES / MEMORY_COMPACTION_BATCH_MESSAGES | 15 / 5，首版固定组合校验 |
| MEMORY_COMPACTION_TIMEOUT_SECONDS / MEMORY_COMPACTION_LLM_TIMEOUT_SECONDS | 12 / 8 |
| MEMORY_COMPACTION_INPUT_MAX_TOKENS / MEMORY_COMPACTION_OUTPUT_MAX_TOKENS | 24000 / 1536，另受模型窗口约束 |
| MEMORY_EPISODE_MAX_TOKENS / MEMORY_MAX_PREFERENCE_CANDIDATES | 512 / 3 |
| MEMORY_SEARCH_TIMEOUT_SECONDS / MEMORY_SEARCH_MAX_CALLS_PER_RUN / MEMORY_SEARCH_PER_CONSUMER | 5 / 8 / 2 |
| MEMORY_RECALL_DECISION_TIMEOUT_SECONDS / MEMORY_RECALL_MAX_OUTPUT_TOKENS | 3 / 768，最多9次选择；已有.env显式256须自行调整 |
| MEMORY_RETRIEVAL_PER_CONSUMER / MEMORY_RETRIEVAL_MAX_CALLS_PER_RUN | 4 / 8，统一工具五种模式共享，分别上限4/8 |
| MEMORY_RETRIEVAL_MAX_TOKENS / MEMORY_RETRIEVAL_TIMEOUT_SECONDS | 8000 UTF-8估算字节（完整JSON），范围1024–16000 / 5秒，最大10秒 |
| MEMORY_SOURCE_PER_CONSUMER / MEMORY_SOURCE_MAX_CALLS_PER_RUN | 2 / 4，分别上限2/4 |
| MEMORY_SOURCE_MAX_TOKENS / MEMORY_SOURCE_TIMEOUT_SECONDS | 2400 UTF-8估算字节（含结果元数据），范围1024–4000 / 3秒，最大5秒 |
| MEMORY_HISTORY_PER_CONSUMER / MEMORY_HISTORY_MAX_CALLS_PER_RUN | 4 / 8，分别上限4/8 |
| MEMORY_HISTORY_MAX_TOKENS / MEMORY_HISTORY_TIMEOUT_SECONDS | 8000 UTF-8估算字节（完整结果JSON），范围1024–16000 / 3秒，最大5秒 |
| MEMORY_SEARCH_TOP_K / MEMORY_SEARCH_CANDIDATES / MEMORY_SEARCH_MAX_TOKENS | 3 / 12 / 1200 |
| MEMORY_MAX_COSINE_DISTANCE / PREFERENCE_MIN_CONFIDENCE | 0.50 / 0.80，待校准初值 |
| MEMORY_EPISODE_RETENTION_DAYS / PREFERENCE_RETENTION_DAYS | 180 / 365 |
| MEMORY_CHROMA_PERSIST_DIR | .data/memory/chroma，与公共目录不同 |

启用校验模型、Embedding 配置与私人路径，不依赖 RAG_ENABLED。父时长/租约校验延续，加入有限召回、一批维护和最终输出预留的可行性校验，不自动放宽预算。尾部维护异常（含超时）在独立 try/catch 中降级，completed 后父超时不能覆盖终态。

日志/审计仅记录标识、状态、数量、阶段、耗时、query哈希和安全错误类型，不输出私人正文或SDK异常载荷。最终回答仍沿用既有usage；结构化提取/召回及Embedding没有完整计费统计，不能据此计算总费用。

维护命令与范围见下文“面板会话范围与显式维护”及[运行手册](../deployment.md)。物理清理后清空对应长期正文/值/来源ID和已提交任务草稿，不删除原聊天。

## 11. 模块与服务接口

| 文件（backend/app/ 下） | 责任/接口 |
| --- | --- |
| schemas/memory_retrieval.py、repositories/memory_retrieval.py、services/memory_retrieval.py | 统一MemoryRetrievalArgs/Item/Result、SQL精确过滤/计数/键集分页、向量来源展开/RRF、有界投影与运行内游标/复核；MemorySearchService.retrieve统一入口 |
| schemas/memory.py | WorkingMessage、EpisodeDraft、ProfileDraft、兼容CompactionDraft、MemorySearchArgs/Result、MemorySourceArgs/Result、ChatHistoryArgs/Result、MemoryObservation、RecallDecision、MemoryActivity、管理类型 |
| models/memory.py、repositories/memory.py | 表/归属/来源固定/领取与 CAS/偏好替代/幂等/召回回源，不调外部服务 |
| services/memory_compaction.py | MemoryCompactionService.process_one(context,reserve_final=False) -> CompactionOutcome，最多一批 |
| adapters/memory_extraction.py | MemoryExtractionModel.extract(messages,source_ids,existing_preferences) -> EpisodeDraft；existing_preferences仅保留兼容签名，不送入情景提取输入 |
| adapters/profile_extraction.py、services/memory_profiles.py | ProfileExtractionModel.extract(...) -> ProfileDraft；MemoryProfileService独立组织五批来源/画像状态机 |
| adapters/private_memory.py | PrivateMemoryVectorStore.upsert/query/verify/delete，封装私人Chroma |
| services/memory_search.py | MemorySearchService.search(context,consumer_id,args,prepared) -> MemorySearchResult；read_source(context,consumer_id,args,prepared,results) -> MemorySourceResult |
| services/chat_history.py、services/memory_search.py | query_history(context,consumer,args,prepared) -> ChatHistoryResult；SQL条件查询、运行内游标授权、输出/配额/审计与交付前复核 |
| services/memory_search.py、adapters/memory_recall.py | RecallController.recall(context,consumer_id,prepared,execution_state=None) -> list[MemoryObservation]；MemoryRecallModel.decide(request) -> RecallDecision |
| services/memory_management.py、api/memories.py | list/get/update_preference/delete，服务端身份与管理幂等 |
| services/memory.py、schemas/orchestration.py | 双策略工作原文、一次快照，不自动召回 |
| services/chat.py、repositories/chat.py、services/intent.py | 生命周期触发、活动投影、路由只读 |
| services/planner.py、planner_loop_orchestration.py、react_runtime.py | 主动召回、动作、部分成功与取消 |
| schemas/agent_runtime.py、planner_loop.py、planner_public.py | 内部观测与公开步骤映射，无证据/绑定权限提升 |
| cli/memory.py | 有界维护，无常驻 worker |

前端新增 services/memory.ts、components/MemoryPanel.vue，修改 stores/chat.ts、services/api.ts 与 WorkbenchView.vue 恢复安全活动。保留现有 answer_events、知识引用校验和业务策略；公共 RAG 不接收私人路径。现行验证结果与待修问题见[验证记录](../implementation.md)。

## 12. 验收矩阵与限制

| 场景 | 必须满足 |
| --- | --- |
| 14→16、13→15 | 每批严格 5 条，第一次剩 11，下一次剩 10，MySQL 历史完整 |
| 奇数/断轮 | 不改成 6 条，角色与 seq 无伪造，允许首条 assistant |
| 当前/失败/中断 | 不计阈值、不作来源，当前问题仅一次 |
| LLM/向量化/索引/SQL 各阶段失败 | 未最终提交不移除原文；聊天成功不回滚，固定 ID 补偿 |
| 幂等/领取过期/重启 | 无重复情景/偏好，旧 claim 不提交，GET/启动零模型 |
| 无主动搜索 | 初始无摘要/偏好/目录，零 Embedding/向量查询 |
| 同用户跨会话搜索 | 默认current；当前用户明确授权all后可检索其他会话。语义仅情景/偏好及其来源；关键词/时间/list可查范围内已归档和未归档completed原文；绝不返回他人数据 |
| 来源原文回查 | 先同消费者同run命中；仅该情景5条来源；分页/片段/配额/审计受限；删除后后续模型请求无缓存原文 |
| 显式/单目标/M1/M2a | 每种入口可主动搜索，单快照、角色隔离、预算有限 |
| 模型偏好 | 合格自动生效，零确认；无 user 来源/低置信/非法 key 拒绝 |
| 冲突/更正/删除/过期 | SQL 决定可见性，旧索引不返回，旧来源不学回删除偏好 |
| 恶意历史/旧业务事实 | 不提升为系统/公共证据/绑定/确认，仍实时查询 |
| 管理/活动 | 越权 404、参数 400、冲突 409，SSE/日志无私人命中正文 |
| 旧策略/关闭开关 | legacy 可用，新模式不复活原文，v1–v4 历史可恢复 |

已知限制：每请求一批使大积压逐步消化；固定5条情景或25条画像来源过长可能blocked，需调整预算后显式维护恢复；模型推断可能失真，门槛未校准；画像要等五批成功摘要且提取/索引成功后才跨会话可用。每任务最多3候选，多于上限的细节可能漏提；同义新类别依靠模型优先复用key，无语义合并器。无正式认证不公开部署；后台队列/全量自动回填/正式质量测评不随本增量实现。

新增后端行为先失败测试，覆盖正常/参数/权限/外部失败；完成后运行后端全量、前端测试与生产构建，并以独立真实 MySQL/Redis/Chroma 验证迁移、并发和补偿。真实模型抽样与质量测评分开。实际验证及未运行项目见 [实施记录](../implementation.md)，不以方案矩阵代替测试证据。

## 画像按五批成功情景聚合

每个服务端用户跨会话累计成功提交的情景摘要，每五批组成一个持久化画像任务。每批仍为最早五条已完成消息，所以一次画像参考固定的二十五条原始消息及已有画像。情景摘要先独立完成向量核验和 SQL 归档，画像失败不回滚摘要、不推进工作记忆边界。只有 committed 摘要参与计数；领取、失败和重试不计数。

新增 memory_profile_jobs 表，保存固定摘要来源、来源 hash、阶段、草稿、租约、重试次数和安全错误码；memory_compactions.profile_job_id 标记已经分组，memory_records.profile_job_id 关联产出的画像。用户状态行锁串行分组，每次最多创建一个五批任务，任务内来源顺序固定。重启后恢复同一任务；空画像也标记完成并消耗该组。已有 committed 摘要在后续聊天维护或显式 process-profiles 中参与分组，不在迁移、GET 或启动时调用模型。

画像独立于摘要执行，聊天前置维护只做摘要，回答保存后最多尝试一个画像任务。两类维护分别受超时和父运行模型额度约束；时间/额度不足则下次聊天或 CLI 重试。画像固定二十五条来源，完整输入超预算时返回安全错误，不静默丢弃来源。默认沿用 MEMORY_COMPACTION_* 预算与 MEMORY_MAX_PREFERENCE_CANDIDATES=3；完整提示还受 RUNTIME_INPUT_MAX_TOKENS 与 LLM_CONTEXT_WINDOW 限制，TOKEN 字段沿用现有 UTF-8 字节估算器。新增偏好类别总数没有六类限制，单次候选仍最多三条。首次失败十秒后、第二次六十秒后可重试，三次后 blocked；显式维护可重置。

PreferenceKey 改为 1–64 字符的 snake_case 名称，模型优先复用已有 key；六个内置类别保持原有值域，其他稳定非敏感偏好允许自由短值，长度 1–80。禁止身份、凭据、联系方式、健康财务画像或可执行指令；提示词约束加服务端类别校验。候选必须引用这二十五条中的来源且至少有一条 user 消息，置信度不低于既有阈值。没有新偏好可以返回空；同 key 规范化值一致时不创建版本、不向量化。手动更正优先、explicit 优先 inferred、同级按来源时间、删除时间屏障均保留，最终提交再次检查并清理输掉的向量。

画像属于本人全局数据；来源来自同一会话时保留 source_conversation_id，跨会话时为 null，source_message_ids 保留实际候选来源。统一检索 all_conversations 可检索全局画像，初始上下文仍只含工作原文。read_memory_source 仍仅展开情景摘要；原聊天可通过 retrieve_memory 查询。管理接口允许新 key，前端显示新 key 并可更正/删除。新增安全活动 operation=profile，无画像正文。删除清理同时清除关联已完成任务草稿，不删除聊天原文。


## 情景命中后的来源原文读取

用户授权实现“先检索情景摘要，再按需回查其来源原文”。新增内部只读 `read_memory_source`，参数 `memory_id`（非空，最多36字符）、`offset`（0–4，默认0）、`limit`（1–5，默认5）；禁止传 user_id、conversation_id、任意 message_id、SQL 或时间范围。必须使用**当前消费者在同一父运行中经统一retrieve_memory或兼容search_memory成功命中的episodic ID/版本**，其他消费者的命中不构成授权；未命中、偏好、过期、删除、替代、新于快照或不存在记录不返回原文。不同会话仅允许同一服务端用户。

MemorySourceResult 包含 operation=read_source、status、source（可空）、degraded_code。source 含 memory_id/record_version/source_conversation_id、messages、offset/limit/next_offset、historical_only=true及conversation_start（默认false，兼容起点核验见下文）；每条原文保留 id/run_id/seq/role/content/source_time，并带 content_truncated。来源只取该条情景绑定的5条 completed 消息，不扩展到邻居、不扫描其他会话未压缩历史。SQL 复核有效记忆、源会话归属、committed 压缩批次、来源ID/hash及归档边界；原始聊天仍保留、不因回查重新进入工作缓存。

默认单次结果最多2400个UTF-8估算字节，按序返回；整条消息放不下时返回明确标记 content_truncated 的 Unicode 安全片段，不声称是完整原文。offset/next_offset按消息分页，最多5条；极长单条的其余内容由用户历史界面查看，本版不做字符游标。无法容纳元数据则结构化 MEMORY_SOURCE_OUTPUT_LIMIT。每消费者最多2次、父run最多4次，独立于原2次/8次语义搜索，但共享父动作/截止时间；每次超时3秒，不调用Embedding/向量/LLM，不自动重试。环境字段 MEMORY_SOURCE_PER_CONSUMER、MEMORY_SOURCE_MAX_CALLS_PER_RUN、MEMORY_SOURCE_MAX_TOKENS、MEMORY_SOURCE_TIMEOUT_SECONDS 均有上限/有效值校验。

现行Recall选择continue/retrieve/read_source，最多9次决策；search/query_history仅兼容解析，不能重新展示以绕过统一配额。M2a子Agent的memory_read_source与搜索共用私人observations，消耗一个原有步骤；最后一步仍只能finish。Planner最终compose仅使用已获得并复核的内容，不新增读取。所有交付模型前重新SQL读取/核验，不信任缓存原文；删除/过期即时撤销该情景来源后续交付。统一SQL模式仍可读保留聊天；删除长期情景不删除原聊天，具体来源授权与直接SQL查询分开。

原文与摘要同为不可信私人背景，不能注册为公共资料/业务证据、DomainOutput、InputBinding或操作授权。最新回查优先于旧召回结果占用背景预算；可裁剪请求副本中的较早工作历史/旧召回结果，保留当前问题、系统规则、RAG证据和本轮工具结果，不改变冻结快照或SQL。

审计/SSE新增 operation=read_source，记录数量/状态/耗时/安全错误码，不含原文、memory_id、来源会话或参数正文；M2a步骤投影为tool/read_memory_source，不把私人内容写入公开metadata。前端活动显示“查看历史原文”，历史GET/运行恢复零执行。复用现有审计表String字段，无需DDL或迁移；不新增让模型任意读取历史的HTTP接口。


## 统一私人检索

## 选择与边界

采用统一内部只读retrieve_memory，组合可替换SQL、Embedding、私人向量适配器。比“多个独立工具由模型手动合并”更容易统一过滤、去重与覆盖语义；比“立即给全部原始聊天建立向量索引”少一次迁移/回填与逐消息Embedding成本，延续已有数据。无新HTTP路由/数据库结构或后台索引任务。

语义范围必须如实返回：向量库索引情景摘要与偏好；需要chat_message时把命中的有效情景展开为SQL来源消息候选，校验来源hash/归属/版本，未归档聊天没有逐消息向量。关键词/时间/list可读全部本人保留原文，含已归档与未归档。混合检索合并语义候选与字面关键词SQL候选，不把来源原文称为全库逐消息语义搜索。后续如要逐消息向量须另设计回填/索引一致性。

## 输入协议

MemoryRetrievalArgs由模型自行生成，extra=forbid，服务端身份不可覆盖：

检索决策及专业动作请求附服务端快照时间current_time（带时区）与user_timezone=Asia/Shanghai，供模型将“上周/昨天”等转为绝对时间；工具仍只接受带时区绝对时间，不猜测日期。统一协议标记由服务端设置，统一额度用完后不重新展示旧搜索入口，旧动作仅保留解析兼容。

| 字段 | 语义 |
| --- | --- |
| mode | semantic / keyword / time / hybrid / list，必填 |
| targets | episodic/preference/chat_message非空去重子集，默认全部 |
| query / rewritten_query | 可选原始查询及模型改写；semantic/hybrid必须有有效查询，优先改写文本Embedding；不增加独立LLM改写调用 |
| keywords / keyword_match | 最多5项，每项1–80非空字符；all/any；keyword/hybrid必需；字面子串，不区分英文字母大小写，%/_转义 |
| start_time / end_time | ISO8601带时区，UTC规范化，左闭右开；任一边界可省略 |
| time_point / time_window_seconds | 可选时间点及两侧窗口秒数（默认3600、1–86400）；展开为[point-window,point+window)，不可与起止时间同时传入；time模式必须有时间条件 |
| scope / role | current_conversation默认；all_conversations仅在当前用户输入明确提到其它/历史/全部会话（或 other/all conversations）时生效，否则服务端强制降为当前会话并标记SCOPE_FORCED_CURRENT。role=all默认/user/assistant，role只过滤chat_message |
| order | asc默认/desc，keyword/time/list按稳定来源时间顺序；semantic/hybrid按相关性排序 |
| limit | 默认10，1–50，完整结果仍受字节预算 |
| return_fields | 可选白名单content/source_time/role/conversation_id/seq/source_message_ids/record_version/score/matched_by；默认content/source_time/role。id与kind固定保留，其他仅返回所选字段，省略content不能声称读完原文 |
| cursor | 服务端opaque continuation，绑定用户/当前会话/父run/消费者、规范化参数、固定快照；翻页保持其他条件，禁止跨主体/修改条件复用 |

纯keyword/time/list禁止无效query/rewritten_query；非hybrid/keyword禁止keywords，避免静默忽略条件。time/list区别是time必须有时间；list允许按范围顺序穷举。查询文本每项最多500字符/512 UTF-8估算字节。支持时间与scope在所有模式作为硬过滤；跨会话scope必须经过当前用户输入的服务端授权，模型参数不能单独扩大范围；未明确跨会话时优先查询当前会话情景/原文。hybrid关键词属于召回分支而非必须命中的硬过滤，keyword_match只约束关键词分支。

## 执行与排序

SQL可替换仓储独立封装，所有查询先验证当前会话归属。聊天要求Conversation/ChatRun同用户、run/message completed、消息创建与运行完成在PreparedMemory.prepared_at以前、排除本run。长期记录要求active、未删未过期、revision/profile/内容hash有效、来源会话本人且符合scope/来源时间；全局无来源偏好仅all_conversations可见。

keyword/time/list各数据源统计精确total，按(source_time,conversation_id,seq,kind,id)稳定键集分页；不调用Embedding/向量。时间过滤使用消息时间或记录source_time，不以写库时间代替经历时间。

semantic/hybrid一次Embedding，向量最多既有12候选、距离阈值沿用0.50并SQL核验；当前会话模式优先在私人向量索引按source_conversation_id过滤，并在SQL再次核验；旧索引缺少该元数据时仍以SQL硬过滤，绝不以其他会话候选替代。chat_message从有效情景来源展开。混合关键词分支最多100个SQL候选，按命中关键词数、时间及稳定键排序；RRF固定k=60融合各分支排名，按(kind,id)去重，原文与摘要是不同粒度且显式kind，不冒充同一结果。scope/time/role在交付前作用于各路结果；向量父摘要的来源时间不用于提前剔除其可能命中时间区间的原文。向量召回候选上限意味着过滤后可能不足，不保证全库召回。

相关性结果保存有界运行内候选顺序/最小来源凭据供分页和SQL复核，不保存到公开元数据。continuation不重新Embedding；读到末页只代表候选结束。混合向量故障可返回已验证关键词候选及明确降级标记，纯语义故障返回安全unavailable；SQL权限/审计失败不能返回私人正文。取消继续传播、无无条件重试。

## 输出与完整性

统一MemoryRetrievalResult：operation=retrieve、status、query_id（本页）、retrieval_id（同一分页链）、mode、items（固定id/kind/content_truncated及投影fields）、returned_fields、total_matches（精确SQL模式整数；相关性null）、candidate_count（仅有界候选）、offset、has_more、next_cursor、complete、partial、notices、message、degraded_code。

匹配多于limit/字节预算时返回部分结果、MORE_RESULTS及数量/分页提示；只请求部分字段时遵守白名单，遗漏content则FIELDS_OMITTED。满页下条放不下留待下页，只有单条在空页仍超预算才Unicode安全截断并标记CONTENT_TRUNCATED。semantic/hybrid固定CANDIDATE_SCOPE且complete=false，不能把candidate_count当全部匹配总数。聊天语义展开增加EPISODE_SOURCE_SEMANTICS提示；向量分支失败则VECTOR_UNAVAILABLE及partial=true。

complete=true只允许精确SQL模式、offset=0且覆盖所有匹配、含完整content；多页汇总须当前实际保留的同retrieval_id页面连续覆盖0至total且无截断/省略正文，has_more=false不足以说明全部。结果进入模型前从SQL复核所有者/有效状态/来源，缓存投影不可作为正文权威；更新/删除撤销失效页面。检索决策预算超限可在请求副本省略正文、保留分页信息并标记BODY_OMITTED，不改服务端观测或最终回答依据。

## 接入、预算与配置

MemorySearchService.retrieve统一服务；RecallController新增retrieve decision与remaining_retrievals；专业ReAct新增memory_retrieve动作，映射公开tool/retrieve_memory；Planner/M1/M2a都通过私人MemoryObservation使用统一结果。模型新提示仅展示统一retrieve与来源read_source；旧search/query_history/action保留解析兼容，不在新模型能力表重复展示。旧来源读取可使用本消费者成功检索的episodic命中。

每消费者4次/父run8次、完整JSON8000 UTF-8估算字节、每次5秒，新增MEMORY_RETRIEVAL_PER_CONSUMER/MAX_CALLS_PER_RUN/MAX_TOKENS/TIMEOUT_SECONDS；全部有上限，复用父动作/总时长，每次调用原子扣一次，翻页也扣。消费者Recall决策仍最多9次，ReAct原步骤不增加且最后一步finish。保留现有旧配额仅供兼容调用；统一工具的每种mode共享同一新配额。

模型自行填写多个查询字段时，旧MEMORY_RECALL_MAX_OUTPUT_TOKENS=256过小；默认上调到768（.env.example与Compose一致），仍由用户配置覆盖，输入预算按该输出预留计算。不修改真实.env；如已显式设256仍可能收到结构化输出截断，应按模板调整。改写不增加独立模型调用。

SSE/历史/GET仅operation=retrieve安全状态/数量/耗时/错误，界面“检索记忆”；禁止query、关键词、查询时间条件、正文、记忆/来源ID、候选评分和游标，允许固定activity_id/consumer_id等安全投影字段。无新增确认流程；私人内容仍不能作业务参数/授权/可信证据。只更新.env.example及可选Compose映射，不改真实.env、现有数据库/索引或运行进程，不调用付费供应商。

## 已知限制与暂缓改进

- 原文无独立向量索引；摘要省略的细节可能无法通过语义召回。情景来源展开保留批次内顺序，没有逐条原文相关性重排。偏好按 [画像聚合设计](three-level-memory.md) 每五批摘要提取，支持开放类别和受限短值；跨会话来源画像为全局记录，仅all_conversations可见。
- 关键词使用SQL字面子串，未加入中文全文索引/BM25或重排。向量候选按用户/profile/kind及可用的source_conversation_id前置过滤，时间等仍在候选取回后SQL过滤；旧索引没有来源会话元数据时仍由SQL最终过滤，12候选上限可能导致漏召回；长期记录按单个source_time过滤，不按来源经历时间跨度。
- 相关性模式的翻页只遍历当前有界候选。游标只在同父run和消费者内有效，不提供跨运行续查。返回字段投影约束交付内容，不代表数据库只读取所选列。
- 超长单消息只返回前缀片段，分页进入下一消息，无消息内部续读、命中位置片段或相邻上下文扩展；可能未展示位于消息后部的关键词。完整性提示避免将片段称为全文，不能补足缺失阅读能力。
- 全量汇总仍依赖模型实际保留的连续完整页面；默认每消费者4次且ReAct默认4步含finish，没有跨页中间归纳/持久聚合。超范围允许说明部分结果，不保证任意长历史全量分析。
- 语义与关键词分支当前串行；来源按情景读取，多页及交付前复核可能重复计数/查询。没有规模性能基准、召回率/排序质量及真实模型选参/时间理解验收，0.50阈值未校准。

上述限制属于后续优化范围，不能把有界候选结果称为全文或全量检索。


## 面板会话范围与显式维护

GET /memories 可带 conversation_id，先核验归属，再返回该会话情景与全局偏好；不带会话时，当前前端只请求偏好。面板切换会话重置分页/详情并拒绝迟到响应。模型内部检索默认当前会话，只有当前用户明确要求其它/历史/全部会话才允许 all_conversations，模型不能单独扩大范围。

从 backend 执行 `python -s -m app.cli.memory <command>`；limit 默认10、范围1–100。dry-run 只读，零模型/Embedding/索引写入。process-compactions 可按用户/会话筛选，重置 blocked 需明确用户和会话；process-profiles 仅按用户，禁止 conversation-id，重置需明确用户。repair-index --after 可继续扫描，expire 先 SQL 失效再补偿清理。非 dry-run 的摘要/画像会调用 LLM，修复可调用 Embedding。

后台队列、全量历史自动回填、逐消息语义索引、任意长历史全量汇总未实现。固定五条来源过长可能 blocked，须调整预算后显式恢复，不能减少批次。删除长期记录不删除原聊天，也不能撤回已经发给供应商的上下文。

## 兼容动作与起点定位

新模型能力表只展示retrieve_memory和read_memory_source。已存动作/旧适配器仍可解析MemorySearchArgs、ChatHistoryArgs及相应Observation，避免旧运行数据无法解码；这些入口不是新权限来源，不能通过换旧动作清空父run次数账本。

| 类型 | 兼容字段与行为 | 不能推定的能力 |
| --- | --- | --- |
| MemorySearchArgs | query必填1–500字符、最多512 UTF-8估算字节；mode=semantic/conversation_start；kinds为episodic/preference非空去重子集；top_k1–3；scope=current_conversation/all_conversations | 不提供任意SQL、collection、身份或其他会话ID |
| MemorySearchResult | status matched/empty/unavailable/limit_reached，mode、最多3条MemoryHit、degraded_code | 命中摘要不等于已读其原文 |
| MemoryHit | memory_id/kind/text/record_version/source_conversation_id/source_message_ids/source_time/basis/historical_only | 不是业务可信输出/参数绑定 |
| ChatHistoryArgs | scope、role默认user、keywords≤5、keyword_match、带时区起止、order、limit默认20最多50、cursor≤64 | 不扩展到他人数据、不把未完成/失败run当有效历史 |
| ChatHistoryResult | operation=query_history、query_id、消息、total_matches、offset/has_more/next_cursor、完整性与安全错误 | 只读结果不产生业务确认 |

兼容semantic每次一次Embedding，最多12候选、distance≤0.50，经SQL按用户/状态/revision/profile/hash和范围复核后最多3条、1200字节正文；按整条摘要选取，不静默截断。0.50是未校准开发值。当前会话优先，模型提出all_conversations仍需当前用户明确跨会话表达，否则强制current并标记；旧索引缺source_conversation_id可有界回退owner候选，再由SQL最终过滤，不能替换成别的会话内容。

conversation_start只查询服务端当前会话expected_cursor=0的committed首批情景，忽略语义排名、不用Embedding，最多1条，query仍用于意图描述。首批未归档、删除/过期、快照外、来源损坏时empty，不能取最早仍有效的后批冒充起点。仍占原搜索/父动作额度，成功审计才授权source读取。

MemorySource.conversation_start仅在来自同消费者已审计起点命中且SQL再次核验时为true，最多展开该批5条；offset>0意味着本页不含批次开头。删除首批撤销后续读取，缓存不能延续授权。回答区分“第一条发言”和“第一个实质问题”，根据role/seq判断问候/问题，不能以摘要叙述顺序、最高相似度或当前工作窗口首条替代整个会话起点。

query_chat_history兼容路径按本人SQL保留原文过滤、时间/范围/角色和稳定键集分页，不要求先有情景命中，不调用Embedding；%和_作为字面子串转义，不执行用户SQL。游标绑定用户/会话/父run/消费者/参数/冻结快照；改条件或跨主体复用拒绝。超长消息只给Unicode安全前缀并标记，不支持字符内续读；翻到末页不代表所有全文均被模型实际保留。

统一新协议使用query_id在交付前重新SQL核验已返回页面；兼容Observation同样不得把客户端传入正文视为权威。来源被删/过期/替代、版本/hash或归属不符则撤回。情景来源读取随情景删除失去授权；直接SQL历史查询以仍保留的原聊天为准，两种删除语义不同。隐私产品若要求同时抹除历史，需要另行设计，当前管理DELETE仅删除长期记录。

旧search额度每run8/消费者2，旧query_history每run8/消费者4，source每run4/消费者2；新retrieve五mode共享每run8/消费者4。所有动作叠加消耗同父动作预算，并受Recall决策9次或ReAct4步含finish限制，所以不能把各入口最大次数相加当作每轮可用调用数。最后一步只有finish；刷新/GET不执行任何兼容动作。
