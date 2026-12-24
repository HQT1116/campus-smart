# 三级记忆技术方案

2026-12-21画像规则更新：每个用户跨会话累计五次成功情景摘要，独立参考这五批二十五条原文提取一次画像；类别不再限于六种。详细状态机、预算、兼容与0008迁移以 [画像聚合设计](profile-memory-cadence.md) 为准。

2026-12-21模型检索入口统一改造以 [统一记忆检索设计](unified-memory-retrieval.md) 为准：retrieve_memory选择语义/关键词/时间/混合/顺序浏览，模型生成改写、过滤和投影参数，统一分页/完整性/预算；旧工具保持解析兼容。执行计划见 [计划](../superpowers/plans/2026-12-21-unified-memory-retrieval.md)。本文件6.1–6.6描述既有存储与兼容路径，新模型协议/召回融合及配置以新设计为准。

更新日期：2026-12-21。状态：**代码已实现，默认关闭；已接入情景来源回查及通用关键词/时间/批量原始历史查询，独立测试与运行边界见 [实施记录](../implementation-three-level-memory.md)**。本文件是实现依据，实际接口与取舍已同步；步骤见 [开发计划](../superpowers/plans/2026-12-17-three-level-memory.md) 和 [回查计划](../superpowers/plans/2026-12-18-memory-source-read.md)，通用查询开发顺序见6.6，运行状态见 [交接](../HANDOFF.md)。新增迁移0007，本机开发库已按授权备份升级；2026-12-18已核实3条情景进入私人Chroma，[专项核查](../audit-three-level-memory-2026-12-18.md)记录当时存储证据和检索预算等修正。来源/起点/条件查询增量无需新迁移。2026-12-21只读检查真实.env已为15/5，上次触发值冲突已消除；开发者未修改真实.env、重启服务或调用付费模型。

## 1. 用户要求与精确定义

用户确定：对话达到 15 条，自动提取较早 5 条，经 LLM 摘要存进向量库，再从工作记忆删除这 5 条；偏好由模型总结，无需询问用户；Planner 和各专业 Agent 只能初始看到未压缩原文，长期记忆必须主动检索。其余技术选择由开发者决定，先方案与计划，后续依此编码。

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

MySQL 是记录、权限、来源与生命周期的事实源；Chroma 保存摘要文本和向量，索引可由 SQL 重建；Redis 仅缓存工作原文。LLM、Embedding 和私人向量库通过适配器注入，不增加 LangChain/LangGraph/MCP/动态 Skill。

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
- 2026-12-18 修正校园服务上下文：MemoryService 的文本预算后，AgentService 仍需按完整 JSON 为系统规则、任务范围、工具定义/参数/结果预留空间，在请求副本上继续裁剪旧历史。主动召回不进入工具决策；最终回答刷新召回后再次校验整体容量。当前问题、系统指令和本轮工具证据不可裁剪，细节见 [受控工具循环设计](agent-orchestration.md)。压缩提取/索引失败时仍保留全部 SQL 原文并延期，不能以“必须等压缩成功”作为继续聊天的条件。
- legacy_v1 保留现有 12 条/6000 估算 token、完整轮次滚动摘要；新模式不同时运行旧策略。
- 已切换会话关闭开关时暂停压缩/搜索，但不回退工作边界、不注入旧摘要、不复活原文；长期数据不自动删除。

PreparedMemory 仍为冻结快照，增加 memory_policy、working_archived_through_seq、user_memory_revision、prepared_at；M1/M2a 父 run 仅准备一次，单 Agent 也在入口准备一次。快照不携带长期正文，用户身份来自 AgentContext。

Redis 新键 campus:{APP_ENV}:chat:v2:{user_id}:{conversation_id}:context，schema_version=2，保存策略、版本、工作边界、最多 16 条未压缩近期原文，TTL 1800 秒；可配置消息上限。验证 seq/角色/边界，不要求成对。新模式不读 v1；保留原子版本写入、有效命中续期。SQL 最终归档递增 context_version，缓存失败下次按版本回源；先验证归属再读缓存。

IntentRoutingService 对新模式仅取未压缩原文最近最多 8 条，不读旧 summary、不搜索长期、不触发维护。指代不清可澄清；独立路由始终零记忆写操作。

## 4. 压缩状态机、触发和恢复

### 4.1 触发与预算

成功终态事务内统计未压缩 completed 消息，>=15 则幂等创建 pending；提交后、done 前有界尝试处理。下一聊天准备快照前可处理遗留任务。**每个聊天请求最多执行一批压缩**，若前置已用额度，尾部只创建 pending。积压可暂时 >=15，不无限循环。

情景全流程最多 12 秒，LLM 最多 8 秒，Embedding/向量使用剩余时间；一次结构化调用只生成情景摘要。画像每五批单独执行，沿用同一组预算且每父运行最多尝试一个画像任务。LLM 输出最多 1536 个供应商 token，情景最多 512 个估算 token。固定 5 条来源与 Schema/规则必须整体放入输入预算，否则 MEMORY_COMPACTION_INPUT_LIMIT，保留原文，不截断来源或减批；画像完整25条过大时 MEMORY_PROFILE_INPUT_LIMIT，不影响已成功的情景归档。

2026-12-18 提取约束修正：当前估算器按UTF-8字节计数，512不是512个汉字或供应商token。模型提示必须明确动态MEMORY_EPISODE_MAX_TOKENS字节上限及保守的中文长度建议；发给模型的summary Schema同步合理字符上限和字节说明，来源列表明确本批5个ID，不要求生成偏好。服务端仍按真实UTF-8字节复核，不截断摘要或放松来源校验、不增加自动模型重试。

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

## 6. 私人索引与搜索协议

### 6.1 隔离与回源

新增可注入的 PrivateMemoryVectorStore 适配器，与公共 ChromaVectorStore 分开。默认目录 .data/memory/chroma，启动校验解析后路径不得等于公共 .data/rag/chroma；集合 private-memory-{embedding_profile前32字符}，metadata固定scope=private_memory及完整profile。允许复用现有 Embedding 适配器与配置，不复用公共集合或公共 BM25。

Chroma记录ID为memory_id；向量元数据：record_version、kind、owner_key、content_hash、embedding_profile；documents 保存摘要或规范化偏好文本，不保存原始 5 条聊天。owner_key 是服务端按 APP_ENV/user_id 生成的稳定哈希，仅用于检索过滤。

query/delete/verify 都有 owner_key/profile 约束。候选必须 SQL 回源验证 user_id、active、未删除、未过期、record_version/hash 及快照可见版本；正文以 SQL 为准，不先将向量 document 交给模型。伪造元数据、孤儿/staged/旧版本/墓碑均丢弃。

### 6.2 类型与算法

当前模型能力为统一retrieve_memory及命中后按需调用的read_memory_source，完整输入/融合/分页见 [统一检索设计](unified-memory-retrieval.md)。本节以下search_memory属于保留的兼容契约，不是新模型能力表入口；首次上下文仍不含长期正文。旧search_memory参数：

~~~json
{"query":"之前聊过的羽毛球场馆偏好","kinds":["episodic","preference"],"top_k":3}
~~~

MemorySearchArgs：query 1–500 字符、最多 512 个估算 token；mode=semantic（默认）/conversation_start；kinds 是非空去重子集，默认两种；top_k 1–3；extra=forbid。无 user_id、自定义过滤、路径/集合参数；scope仅允许current_conversation/all_conversations，跨会话范围由服务端依据当前用户输入授权。semantic默认优先当前会话，含本会话已归档历史；只有当前用户明确要求其它/历史/全部会话时才允许all_conversations，未获明确意图时服务端强制current_conversation并标记SCOPE_FORCED_CURRENT。conversation_start仅定位服务端当前会话首批，见6.5；不能搜索其他会话尚未归档原文。

MemorySearchResult：status=matched/empty/unavailable/limit_reached、mode=semantic/conversation_start，items 最多 3（起点模式最多1），degraded_code 可空。MemoryHit 固定 memory_id/kind/text/record_version/source_conversation_id/source_message_ids/source_time/basis（偏好时）/historical_only=true。单次正文最多 1200 个估算 token，按完整条目裁剪，不截断摘要。

semantic模式每次 query 做一次 Embedding，向量取最多 12 候选，cosine distance<=0.50，再 SQL 过滤/排序，返回至多 top_k。0.50 是未校准开发初值。conversation_start只查询SQL首批，不调用Embedding/向量。无合格命中返回 empty，不补发全部偏好、不回退公共 RAG/完整聊天；依赖失败 unavailable，有限继续当前任务并明确记忆不可用。

### 6.4 情景来源原文回查（2026-12-18 增量）

用户授权实现“先检索情景摘要，再按需回查其来源原文”。新增内部只读 `read_memory_source`，参数 `memory_id`（非空，最多36字符）、`offset`（0–4，默认0）、`limit`（1–5，默认5）；禁止传 user_id、conversation_id、任意 message_id、SQL 或时间范围。必须使用**当前消费者在同一父运行中已 search_memory 命中的 episodic ID/版本**，其他消费者的命中不构成授权；未命中、偏好、过期、删除、替代、新于快照或不存在记录不返回原文。不同会话仅允许同一服务端用户。

MemorySourceResult 包含 operation=read_source、status、source（可空）、degraded_code。source 含 memory_id/record_version/source_conversation_id、messages、offset/limit/next_offset、historical_only=true及conversation_start（默认false，起点核验见6.5）；每条原文保留 id/run_id/seq/role/content/source_time，并带 content_truncated。来源只取该条情景绑定的5条 completed 消息，不扩展到邻居、不扫描其他会话未压缩历史。SQL 复核有效记忆、源会话归属、committed 压缩批次、来源ID/hash及归档边界；原始聊天仍保留、不因回查重新进入工作缓存。

默认单次结果最多2400个UTF-8估算字节，按序返回；整条消息放不下时返回明确标记 content_truncated 的 Unicode 安全片段，不声称是完整原文。offset/next_offset按消息分页，最多5条；极长单条的其余内容由用户历史界面查看，本版不做字符游标。无法容纳元数据则结构化 MEMORY_SOURCE_OUTPUT_LIMIT。每消费者最多2次、父run最多4次，独立于原2次/8次语义搜索，但共享父动作/截止时间；每次超时3秒，不调用Embedding/向量/LLM，不自动重试。环境字段 MEMORY_SOURCE_PER_CONSUMER、MEMORY_SOURCE_MAX_CALLS_PER_RUN、MEMORY_SOURCE_MAX_TOKENS、MEMORY_SOURCE_TIMEOUT_SECONDS 均有上限/有效值校验。

来源回查增量原先将RecallController扩为continue/search/read_source及5次决策；6.6通用查询加入后现行协议为continue/search/read_source/query_history、9次决策，见7.1。M2a子Agent的memory_read_source与搜索共用私人observations，消耗一个原有步骤；最后一步仍只能finish。Planner最终compose仅使用已获得并复核的内容，不新增读取。所有交付模型前重新SQL读取/核验，不信任缓存原文；删除/过期即时撤销该情景来源后续交付。通用查询读取仍保留的聊天，遵循6.6的独立删除语义。

原文与摘要同为不可信私人背景，不能注册为公共资料/业务证据、DomainOutput、InputBinding或操作授权。最新回查优先于旧召回结果占用背景预算；可裁剪请求副本中的较早工作历史/旧召回结果，保留当前问题、系统规则、RAG证据和本轮工具结果，不改变冻结快照或SQL。

审计/SSE新增 operation=read_source，记录数量/状态/耗时/安全错误码，不含原文、memory_id、来源会话或参数正文；M2a步骤投影为tool/read_memory_source，不把私人内容写入公开metadata。前端活动显示“查看历史原文”，历史GET/运行恢复零执行。复用现有审计表String字段，无需DDL或迁移；不新增让模型任意读取历史的HTTP接口。

### 6.3 运行隔离与可信等级

每个消费者（Planner/某个专业任务）只看自己的命中 observation；Planner 结果不自动传子任务，子任务命中列表不自动传兄弟或 Planner。用户要求回忆时最终回答可包含相关历史，但不得把命中列表包装成业务输出/公共证据。

快照固定 user_memory_revision；只接纳不高于该 revision 的记录，运行中新增加的下轮可见。删除/更正/过期即时优先：运行内可暂存已召回observation；每次交给模型前按ID/版本重新SQL回源，忽略缓存正文并复核当前状态。已发送给进行中供应商请求的上下文无法追回，后续模型请求必须排除已撤销命中；不改变执行中的原始工作快照。

长期 observation 明确标记 historical_only，不能进入 system role、EvidenceRegistry 的 tool/knowledge 证据、DomainOutput 或 InputBinding。场馆名可作为重新查找线索，历史 ID/金额不能直接绑定。knowledge_agent 可理解指代，校园事实仍须本轮 RAG 引用。

### 6.5 会话起点检索（2026-12-21 首问纠错）

只读排查确认：用户询问“还记得我问你的第一个问题吗”时，search和read_source均成功，但实际读取的是seq16/21–24，模型将该片段中的首问误认为全会话首问。原始seq1为问候，seq3为首个实质问题，均仍保留且属于首个有效归档批次。语义相似度不保证时间顺序，增加top_k或只加强摘要不能保证准确定位。

扩展现有search_memory参数mode=semantic（默认）/conversation_start，由模型主动决定；query仍必填，作为意图描述。conversation_start只按服务端当前会话查询expected_cursor=0的committed首批情景，忽略语义排名，不调用Embedding或向量查询，最多返回1条情景摘要；仍占原搜索/父动作额度并成功审计后才授权read_memory_source。不得传会话ID或用户ID，不自动按关键词触发，不回退到其他会话/最早仍有效的后续批次。首批未归档、已删除/过期、新于冻结revision或来源校验失败则empty，继续使用确实可用的工作原文或明确无法确认。

MemorySearchResult新增mode，表示本次检索语义；MemorySource新增conversation_start（默认false），仅在来自已审计conversation_start命中、SQL再次确认当前会话首批且来源完整有效时设true。分页仍按该批最多5条原文，offset>0时必须明确该页未包含批次开头。所有交付前重新核验首批标识，删除首批不能改用下一批或缓存原文。原有跨会话语义搜索与同消费者隔离不变，无新HTTP端点、迁移或环境字段。

检索决策提供working_archived_through_seq，提醒当前工作窗口可能不含起点；回答规则要求区分“第一条发言”与“第一个实质问题”，根据用户原文角色/seq说明问候与后续提问，不将摘要叙述顺序、语义最高分或当前窗口首条当作整个会话起点。最终背景说明及ReAct/Planner提示同步此规则；没取得起点依据就不能断言“记得，第一个问题是…”。

开发顺序：本节与PRD先更新；失败测试覆盖语义命中后续批次、起点检索绕过索引并回查1–5、跨会话隔离、首批删除/过期/快照/坏来源无替补、权限与SQL/审计失败、原文分页/复核、真实HTTP替身与SSE安全投影；实现后跑完整后端、前端测试和构建，证据写入实施记录。真实LLM语义质量单独验收。

### 6.6 通用原始对话条件查询（2026-12-21 范围修正）

用户澄清首问仅为例子，需要按关键词/时间查找原文、列出问过的问题、总结当前会话全部提问类型。6.5只解决起点，不能替代通用历史查询。新增内部只读query_chat_history，和search_memory语义召回、read_memory_source来源核对并列；不要求先命中情景，原文以MySQL为准，默认仍不注入长期内容，由Planner/专业Agent主动选择。旧conversation_start作为兼容模式保留，模型优先用通用条件与顺序查询。

参数ChatHistoryArgs：scope=current_conversation（默认）/all_conversations（仅当前用户明确要求其它会话时生效，服务端未授权时强制current_conversation并标记SCOPE_FORCED_CURRENT）、role=user（默认）/assistant/all；keywords最多5项、每项非空最多80字符，keyword_match=all（默认）/any，逐项不区分英文字母大小写的字面子串匹配，百分号/下划线等不作为SQL通配符；start_time/end_time为可选ISO8601带时区时间，半开区间[start,end)，服务端转UTC；order=asc（默认）/desc；limit默认20、最大50；cursor为服务端生成的不透明游标。无关键词/时间过滤即按范围列出全部匹配的已完成消息，列用户消息不等于服务端判断每条都是问句，问题分类由LLM依据原文完成。禁止自传user_id/conversation_id/message IDs/SQL。当前输入尚未completed，不计历史结果，可由回答模型单独理解。

ChatHistoryResult operation=query_history、status、query_id、filters、messages、total_matches、offset、next_cursor、has_more、complete、degraded_code。消息含id/conversation_id/seq/role/content/source_time/content_truncated。查询包括已归档及未归档的原始聊天，仅当前服务端用户、消息/run均completed、固定快照时间以前且不属于当前run；跨会话额外通过Conversation.user_id及ChatRun.user_id约束。按created_at/conversation_id/seq/id稳定排序及键集游标分页。游标绑定当前用户/父run/消费者、规范化过滤条件及快照，不能被其他消费者/运行或改换条件复用；无有效游标返回结构化错误，不猜测下一页。

默认单次完整JSON最多8000 UTF-8估算字节；页面已有完整消息而下条装不下时，整条留到下一页，只有空页仍放不下的单条才显式content_truncated后推进消息游标。剩余全文仍可由用户历史界面查看，不提供字符游标。total_matches为固定查询范围的匹配数量，offset为本页之前已交付消息数；has_more/next_cursor标明剩余消息。complete仅本页offset=0、覆盖全部匹配且无正文截断时为true；分批全部读取必须核对相同filters的连续offset区间覆盖0至total_matches且保留页面无截断，不能用末页has_more=false冒充全部。输入预算裁剪掉早页、达到读取/步骤/时间上限或单条截断时必须说明结果部分覆盖，不能声称总结全量。无限长对话不承诺单轮穷举。字面子串包含查询可能扫描本人范围的消息，受3秒上限保护；未新增全文索引，尚未做大规模MySQL性能验收。

新读取每消费者最多4次/父run8次、3秒超时；每次查询原子扣一次父动作，无Embedding/Chroma/额外LLM、无自动重试。RecallController新增query_history决策及remaining_history_queries，消费者决策上限9（原搜索2+来源2+历史4+continue），内部observations上限9；M2a新增memory_query_history动作，消耗原有步骤，最后一步仍只能finish。历史结果只进私人observations，不作业务参数/授权/公共证据/DomainOutput；交付前依据query_id从同run服务端查询记录重新SQL核验，不信任缓存正文。

删除情景记忆/偏好只删除长期记录，不删除原始聊天；通用历史查询可读取仍保留的本人原始消息，此语义须与管理面板现有说明保持。审计/SSE operation=query_history仅数量/状态/耗时/安全错误码和参数hash；前端显示“查询对话记录”，不得传关键词、时间条件、正文或来源ID。复用现有String审计字段，无数据库迁移或新HTTP接口。新增MEMORY_HISTORY_PER_CONSUMER=4、MAX_CALLS_PER_RUN=8、MAX_TOKENS=8000、TIMEOUT_SECONDS=3（同MEMORY_HISTORY_前缀），只更新.env.example、不修改真实.env。

开发计划：先本节/PRD，后失败测试与实现；仓储SQL覆盖字面关键词AND/OR、时区半开区间、角色/范围、归档与未归档、失败/当前run排除、稳定分页与归属；服务覆盖游标绑定/配额/截断与覆盖/SQL审计失败/复核；接通RecallController/Planner/ReAct与前端安全活动，增加多页问题列表→最终回答及恢复测试，最后运行完整后端/前端/构建并记录限制。沿用既有可替换适配器，不增加依赖。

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

首版迁移0007_three_level_memory，父0006_agent_steps；本机2026-12-18已备份升级0007。画像增量新增0008_profile_memory，当前源码head0008，本轮未升级现有库。新表沿用InnoDB/utf8mb4/utf8mb4_bin、UTC DATETIME(6)，0001–0007不改。新迁移支持相同结构重入并拒绝列/类型/外键/索引/引擎排序规则冲突；新代码加载前先备份迁移。

| 对象 | 字段与约束 |
| --- | --- |
| conversations | 新增 memory_policy、working_archived_through_seq；context_version 复用 |
| memory_user_states | user_id 主键、revision、forget_before_by_key JSON；用户级锁，不依赖 User 表 |
| memory_compactions | id/user_id/conversation_id、expected/target_cursor、source_message_ids/hash、phase、draft、claim_token/lease、attempt_count/next_attempt_at/error_code、created_by_run_id、created_at/updated_at；唯一(conversation_id,expected_cursor) |
| memory_records | id/user_id、kind、preference_key 可空、text、record_version/revision、basis/confidence、status=staged/active/superseded/deleted/expired、compaction_id 可空、source_conversation_id/message_ids/hash/time、content_hash、embedding_profile、expires_at/deleted_at、created_at/updated_at |
| memory_operations | id/user_id、operation_kind=edit/forget/delete（delete为索引清理）、idempotency_key/payload_hash、target_record_id、phase、attempt_count/next_attempt_at/error_code；唯一(user_id,idempotency_key)，索引维护/管理幂等 |
| memory_access_audits | id/user_id/run_id/conversation_id、consumer_id、action_kind、query_digest、result_count、status/error_code/elapsed_ms/created_at；无检索词/正文/提示词 |

情景来源固定5个ID，画像候选来源最多25个ID；手工更正保留替代关系与旧来源，不伪造消息。0008新增memory_profile_jobs及情景任务/长期记录profile_job_id，见画像设计；来源跨会话的画像source_conversation_id为null，仅本人全局范围可检索。SQL索引覆盖(user_id,kind,status,expires_at)、(user_id,preference_key,status)、(phase,next_attempt_at,lease_expires_at)。有效偏好替代依靠用户锁，不假定nullable unique能限制MySQL NULL行。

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

只改 Settings/.env.example/文档，不覆盖真实 .env。

| 新配置 | 默认/约束 |
| --- | --- |
| THREE_LEVEL_MEMORY_ENABLED | false |
| MEMORY_COMPACTION_TRIGGER_MESSAGES / BATCH_MESSAGES | 15 / 5，首版固定组合校验 |
| MEMORY_COMPACTION_TIMEOUT_SECONDS / LLM_TIMEOUT_SECONDS | 12 / 8 |
| MEMORY_COMPACTION_INPUT_MAX_TOKENS / OUTPUT_MAX_TOKENS | 24000 / 1536，另受模型窗口约束 |
| MEMORY_EPISODE_MAX_TOKENS / MAX_PREFERENCE_CANDIDATES | 512 / 3 |
| MEMORY_SEARCH_TIMEOUT_SECONDS / MAX_CALLS_PER_RUN / PER_CONSUMER | 5 / 8 / 2 |
| MEMORY_RECALL_DECISION_TIMEOUT_SECONDS / MAX_OUTPUT_TOKENS | 3 / 768，最多9次选择；已有.env显式256须自行调整 |
| MEMORY_RETRIEVAL_PER_CONSUMER / MAX_CALLS_PER_RUN | 4 / 8，统一工具五种模式共享，分别上限4/8 |
| MEMORY_RETRIEVAL_MAX_TOKENS / TIMEOUT_SECONDS | 8000 UTF-8估算字节（完整JSON），范围1024–16000 / 5秒，最大10秒 |
| MEMORY_SOURCE_PER_CONSUMER / MAX_CALLS_PER_RUN | 2 / 4，分别上限2/4 |
| MEMORY_SOURCE_MAX_TOKENS / TIMEOUT_SECONDS | 2400 UTF-8估算字节（含结果元数据），范围1024–4000 / 3秒，最大5秒 |
| MEMORY_HISTORY_PER_CONSUMER / MAX_CALLS_PER_RUN | 4 / 8，分别上限4/8 |
| MEMORY_HISTORY_MAX_TOKENS / TIMEOUT_SECONDS | 8000 UTF-8估算字节（完整结果JSON），范围1024–16000 / 3秒，最大5秒 |
| MEMORY_SEARCH_TOP_K / CANDIDATES / MAX_TOKENS | 3 / 12 / 1200 |
| MEMORY_MAX_COSINE_DISTANCE / PREFERENCE_MIN_CONFIDENCE | 0.50 / 0.80，待校准初值 |
| MEMORY_EPISODE_RETENTION_DAYS / PREFERENCE_RETENTION_DAYS | 180 / 365 |
| MEMORY_CHROMA_PERSIST_DIR | .data/memory/chroma，与公共目录不同 |

启用校验模型、Embedding 配置与私人路径，不依赖 RAG_ENABLED。父时长/租约校验延续，加入有限召回、一批维护和最终输出预留的可行性校验，不自动放宽预算。尾部维护异常（含超时）在独立 try/catch 中降级，completed 后父超时不能覆盖终态。

日志/审计仅记录标识、状态、数量、阶段、耗时、query哈希和安全错误类型，不输出私人正文或SDK异常载荷。最终回答仍沿用既有usage；结构化提取/召回及Embedding没有完整计费统计，不能据此计算总费用。

维护入口python -m app.cli.memory，支持process-compactions、repair-index、expire；--limit默认10、最多100，支持--user-id、process-compactions的--conversation-id及--dry-run只读；repair-index支持--after继续扫描。--reset-blocked必须显式指定用户和会话。process-compactions会调模型，repair-index会调Embedding。启动/GET不执行付费维护，删除/过期先SQL失效再补偿索引清理。物理清理后清空对应长期正文/值/来源ID及已提交任务草稿，不删除原聊天。

## 11. 模块与服务接口

| 文件（backend/app/ 下） | 责任/接口 |
| --- | --- |
| schemas/memory_retrieval.py、repositories/memory_retrieval.py、services/memory_retrieval.py | 统一MemoryRetrievalArgs/Item/Result、SQL精确过滤/计数/键集分页、向量来源展开/RRF、有界投影与运行内游标/复核；MemorySearchService.retrieve统一入口 |
| schemas/memory.py | WorkingMessage、CompactionDraft、MemorySearchArgs/Result、MemorySourceArgs/Result、ChatHistoryArgs/Result、MemoryObservation、RecallDecision、MemoryActivity、管理类型 |
| models/memory.py、repositories/memory.py | 表/归属/来源固定/领取与 CAS/偏好替代/幂等/召回回源，不调外部服务 |
| services/memory_compaction.py | MemoryCompactionService.process_one(context,reserve_final=False) -> CompactionOutcome，最多一批 |
| adapters/memory_extraction.py | MemoryExtractionModel.extract(messages,source_ids,existing_preferences) -> CompactionDraft |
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

前端新增 services/memory.ts、components/MemoryPanel.vue，修改 stores/chat.ts、services/api.ts 与 WorkbenchView.vue 恢复安全活动。保留现有 answer_events、知识引用校验和业务策略；公共 RAG 不接收私人路径。计划给出逐项文件、失败测试和接口细节。

## 12. 验收矩阵与限制

| 场景 | 必须满足 |
| --- | --- |
| 14→16、13→15 | 每批严格 5 条，第一次剩 11，下一次剩 10，MySQL 历史完整 |
| 奇数/断轮 | 不改成 6 条，角色与 seq 无伪造，允许首条 assistant |
| 当前/失败/中断 | 不计阈值、不作来源，当前问题仅一次 |
| LLM/向量化/索引/SQL 各阶段失败 | 未最终提交不移除原文；聊天成功不回滚，固定 ID 补偿 |
| 幂等/领取过期/重启 | 无重复情景/偏好，旧 claim 不提交，GET/启动零模型 |
| 无主动搜索 | 初始无摘要/偏好/目录，零 Embedding/向量查询 |
| 同用户跨会话搜索 | 相关归档可召回，不相关/其他用户/尚未归档旧会话不可返回 |
| 来源原文回查 | 先同消费者同run命中；仅该情景5条来源；分页/片段/配额/审计受限；删除后后续模型请求无缓存原文 |
| 显式/单目标/M1/M2a | 每种入口可主动搜索，单快照、角色隔离、预算有限 |
| 模型偏好 | 合格自动生效，零确认；无 user 来源/低置信/非法 key 拒绝 |
| 冲突/更正/删除/过期 | SQL 决定可见性，旧索引不返回，旧来源不学回删除偏好 |
| 恶意历史/旧业务事实 | 不提升为系统/公共证据/绑定/确认，仍实时查询 |
| 管理/活动 | 越权 404、参数 400、冲突 409，SSE/日志无私人命中正文 |
| 旧策略/关闭开关 | legacy 可用，新模式不复活原文，v1–v4 历史可恢复 |

已知限制：每请求一批使大积压逐步消化；固定5条情景或25条画像来源过长可能blocked，需调整预算后显式维护恢复；模型推断可能失真，门槛未校准；画像要等五批成功摘要且提取/索引成功后才跨会话可用。每任务最多3候选，多于上限的细节可能漏提；同义新类别依靠模型优先复用key，无语义合并器。无正式认证不公开部署；后台队列/全量自动回填/正式质量测评不随本增量实现。

新增后端行为先失败测试，覆盖正常/参数/权限/外部失败；完成后运行后端全量、前端测试与生产构建，并以独立真实 MySQL/Redis/Chroma 验证迁移、并发和补偿。真实模型抽样与质量测评分开。实际验证及未运行项目见 [实施记录](../implementation-three-level-memory.md)，不以方案矩阵代替测试证据。
