# 三级记忆技术方案

更新日期：2026-12-17。状态：**用户已确定核心行为，技术方案与开发计划已编写，代码尚未实现**。本文件是后续开发依据；步骤见 [开发计划](../superpowers/plans/2026-12-17-three-level-memory.md)，运行基线见 [交接](../HANDOFF.md)。本轮只修改文档，无迁移、真实配置修改或模型调用。

## 1. 用户要求与精确定义

用户确定：对话达到 15 条，自动提取较早 5 条，经 LLM 摘要存进向量库，再从工作记忆删除这 5 条；偏好由模型总结，无需询问用户；Planner 和各专业 Agent 只能初始看到未压缩原文，长期记忆必须主动检索。其余技术选择由开发者决定，先方案与计划，后续依此编码。

开发和测试统一采用以下口径：

- 一“条”是单条 user 或 assistant 消息，不是一轮。只统计 run=completed 且消息=completed 的原文，当前进行中和 failed/interrupted 轮次不计。判断 >=15；每轮新增两条，可能 14→16 才触发。
- 按 seq 升序严格取最早 5 条，允许截在问答中间，不改为 5 轮或 6 条；剩余原文保留角色/顺序，不补造配对、不恢复已压缩内容。
- 删除指推进工作边界并失效缓存，MySQL 原始历史仍保留供查看/审计；普通上下文读取不得越过边界。
- 情景和偏好都属于长期记忆，无默认摘要/画像注入，无服务端预先语义检索。系统可介绍检索能力，但不附长期正文或目录。
- 每批压缩的同一次 LLM 调用同时提取偏好，避免逐轮额外调用；不足阈值的偏好仅在工作原文，暂不保证跨会话可用。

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
    B --> C[LLM 摘要与偏好]
    C --> D[SQL staged]
    D --> E[Embedding 与私人索引写入核验]
    E --> F[SQL 激活与推进工作边界]
    F --> G[刷新 Redis 工作原文]
    H[下一轮未压缩原文快照] --> I[Planner / 专业 Agent]
    I -->|主动 search_memory| J[私人向量检索]
    J --> K[SQL 用户/状态/版本回查]
    K --> I
~~~

记忆只提供历史背景，不能成为系统指令、工具授权、当前业务事实、可信参数绑定或确认。校园事实仍查询公共 RAG；业务仍实时查询、先预览、独立 HTTP 确认、幂等写入。

## 3. 工作记忆、缓存与路由

conversations 新增 memory_policy（legacy_v1/three_level_v1，迁移默认 legacy_v1）、working_archived_through_seq（默认 0）。原 summary_* 字段保留。

- THREE_LEVEL_MEMORY_ENABLED=true 时在接受聊天 POST 的事务中切换会话策略，并为已有 >=15 条的积压幂等创建任务；GET/独立路由不切换。新模式从归档边界 0 读取 completed 原文，不继承旧摘要，不从摘要生成情景。
- 旧长会话不自动全量回填；每次继续聊天最多处理一批，积压可由有界维护命令显式处理。
- 新 PreparedMemory.rows 仅来自工作边界之后的原文，summary_text 固定为空。当前问题单独追加一次。取消新模式 pairs() 限制，允许奇数和首条 assistant，保留 role/seq；预算裁剪按最旧单条移除，不截断内容。预算裁剪不等于归档。
- legacy_v1 保留现有 12 条/6000 估算 token、完整轮次滚动摘要；新模式不同时运行旧策略。
- 已切换会话关闭开关时暂停压缩/搜索，但不回退工作边界、不注入旧摘要、不复活原文；长期数据不自动删除。

PreparedMemory 仍为冻结快照，增加 memory_policy、working_archived_through_seq、user_memory_revision、prepared_at；M1/M2a 父 run 仅准备一次，单 Agent 也在入口准备一次。快照不携带长期正文，用户身份来自 AgentContext。

Redis 新键 campus:{APP_ENV}:chat:v2:{user_id}:{conversation_id}:context，schema_version=2，保存策略、版本、工作边界、最多 16 条未压缩近期原文，TTL 1800 秒；可配置消息上限。验证 seq/角色/边界，不要求成对。新模式不读 v1；保留原子版本写入、有效命中续期。SQL 最终归档递增 context_version，缓存失败下次按版本回源；先验证归属再读缓存。

IntentRoutingService 对新模式仅取未压缩原文最近最多 8 条，不读旧 summary、不搜索长期、不触发维护。指代不清可澄清；独立路由始终零记忆写操作。

## 4. 压缩状态机、触发和恢复

### 4.1 触发与预算

成功终态事务内统计未压缩 completed 消息，>=15 则幂等创建 pending；提交后、done 前有界尝试处理。下一聊天准备快照前可处理遗留任务。**每个聊天请求最多执行一批压缩**，若前置已用额度，尾部只创建 pending。积压可暂时 >=15，不无限循环。

全流程最多 12 秒，LLM 最多 8 秒，Embedding/向量使用剩余时间；一次结构化调用生成情景和最多 3 个偏好。LLM 输出最多 1536 个供应商 token，情景最多 512 个估算 token。固定 5 条来源与 Schema/规则必须整体放入输入预算，否则 MEMORY_COMPACTION_INPUT_LIMIT，保留原文，不截断来源或减批。

所有维护受父截止时间/模型额度约束，M2a 仍最多 40 次模型/16 次动作；为最终输出和维护预留额度，不足则 deferred。Embedding 独立统计并受同一截止时间约束。已 completed 回答绝不因记忆失败变 failed。

### 4.2 提交顺序

memory_compactions.phase 为 pending→extracted→indexed→committed，失败保留最近成功阶段并保存 error_code、attempt_count、next_attempt_at。claim_token/lease_expires_at 领取，租约 30 秒；最多 3 次处理尝试，后两次至少间隔 10 秒、60 秒，耗尽 blocked；显式 CLI 可重置。SDK 无自动重试。

1. SQL 锁会话，固定最早 5 条来源 ID/hash、expected_cursor、target_cursor；唯一键去重，领取后释放事务。
2. LLM 输出 CompactionDraft，校验来源、非空摘要、长度、偏好；草稿和 staged 记录落库 extracted。补偿复用草稿，不重复总结。
3. Embedding 后以固定 memory_id/version upsert 私人 documents/向量/元数据，核验 ID、hash、版本、维度，保存 indexed。
4. SQL 事务复核 claim/租约、用户、来源/hash、工作边界和偏好冲突，激活记录、替代旧偏好、推进边界、递增 context_version/用户 revision，提交 committed。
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

CompactionDraft 包含 summary、source_message_ids、preferences。候选含 preference_key/value/basis（explicit/inferred）/confidence/source_message_ids。服务端填写用户、ID、状态、时间和模型版本；拒绝模型身份字段、代码、Skill、推理链。

只摘要本批，不累加旧摘要。历史助手回答仍是历史说法，不升级为已验证校园事实；预览保留待确认语义。

| 偏好 key | 值域 |
| --- | --- |
| response_language | zh / en |
| answer_length | concise / normal / detailed |
| answer_format | prose / bullets / table |
| preferred_sport | 1–40 字符 |
| preferred_venue_name | 1–80 字符名称，不是可信 venue_id |
| preferred_time_of_day | morning / afternoon / evening |

候选须引用本批至少一条 user 消息，拒绝只来自助手的推断；confidence>=0.80 自动生效，允许 inferred，不询问用户。门槛是未校准开发值。身份/学号/联系方式/健康财务画像/密钥/任意自由指令不作偏好，摘要省略凭据和无关敏感细节。

同用户同 key 只有一个 active：manual 编辑优先 explicit，explicit 优先 inferred，同级按来源时间再按 seq/ID 排序，不按后台处理时间。替代与激活同事务。删除偏好记录 forget_before，旧来源不得重新学回，新表达可重建。情景默认保留 180 天，偏好 365 天，过期直接不召回，后续清理索引。支持查看/主动更正/删除，自动提取不依赖确认；偏好也需主动搜索。

## 6. 私人索引与搜索协议

### 6.1 隔离与回源

新增 PrivateMemoryVectorStore 协议及 ChromaPrivateMemoryStore 实现，与公共 ChromaVectorStore 分开。默认目录 .data/memory/chroma，启动校验解析后路径不得等于公共 .data/rag/chroma；集合 private-memory-v1-{embedding_profile_hash}。允许复用现有 Embedding 适配器与配置，不复用公共集合或公共 BM25。

向量元数据：memory_id、record_version、kind、owner_key、content_hash、embedding_profile；documents 保存摘要或规范化偏好文本，不保存原始 5 条聊天。owner_key 是服务端按 APP_ENV/user_id 生成的稳定哈希，仅用于检索过滤。

query/delete/verify 都有 owner_key/profile 约束。候选必须 SQL 回源验证 user_id、active、未删除、未过期、record_version/hash 及快照可见版本；正文以 SQL 为准，不先将向量 document 交给模型。伪造元数据、孤儿/staged/旧版本/墓碑均丢弃。

### 6.2 类型与算法

模型唯一长期工具为只读 search_memory：

~~~json
{"query":"之前聊过的羽毛球场馆偏好","kinds":["episodic","preference"],"top_k":3}
~~~

MemorySearchArgs：query 1–500 字符、最多 512 个估算 token；kinds 是非空去重子集，默认两种；top_k 1–3；extra=forbid。无 user_id、自定义过滤、路径/集合、会话授权参数。跨会话范围固定当前用户，含本会话已归档历史；不能搜索其他会话尚未归档原文。

MemorySearchResult：status=matched/empty/unavailable/limit_reached，items 最多 3，degraded_code 可空。MemoryHit 固定 memory_id/kind/text/record_version/source_conversation_id/source_message_ids/source_time/basis（偏好时）/historical_only=true。单次正文最多 1200 个估算 token，按完整条目裁剪，不截断摘要。

每次 query 做一次 Embedding，向量取最多 12 候选，cosine distance<=0.50，再 SQL 过滤/排序，返回至多 top_k。0.50 是未校准开发初值。无合格命中返回 empty，不补发全部偏好、不回退公共 RAG/完整聊天；依赖失败 unavailable，有限继续当前任务并明确记忆不可用。

### 6.3 运行隔离与可信等级

每个消费者（Planner/某个专业任务）只看自己的命中 observation；Planner 结果不自动传子任务，子任务命中列表不自动传兄弟或 Planner。用户要求回忆时最终回答可包含相关历史，但不得把命中列表包装成业务输出/公共证据。

快照固定 user_memory_revision；只接纳不高于该 revision 的记录，运行中新增加的下轮可见。删除/更正/过期即时优先：命中缓存只复用 ID/版本，每次交给模型前仍 SQL 复核。已发送给进行中供应商请求的上下文无法追回，后续模型请求必须排除已撤销命中；不改变执行中的原始工作快照。

长期 observation 明确标记 historical_only，不能进入 system role、EvidenceRegistry 的 tool/knowledge 证据、DomainOutput 或 InputBinding。场馆名可作为重新查找线索，历史 ID/金额不能直接绑定。knowledge_agent 可理解指代，校园事实仍须本轮 RAG 引用。

## 7. Planner、专业 Agent 与模式接入

### 7.1 显式模式、单目标与 M1

新增 MemoryRecallController。在原回答/公共检索/业务循环前，给同一角色模型结构化选择 continue 或 search（携带 MemorySearchArgs）；输入只有工作原文、当前任务、已主动获得的 observation 和能力说明；M2a 复评还可见已有结构化目标/任务结果，这些属于本轮执行状态。continue 不访问索引；search 后再次交给同一角色，最多 2 次搜索/3 次决策，最后一次只能 continue，继续搜索视为 limit_reached。它是同一角色的主动选择，无关键词强制召回。

chat 的 GeneralAgent、knowledge 的 KnowledgeAgent、tools 的 AgentService 均接入；auto 单目标走相同入口。无需回忆时零 Embedding/向量请求。M1 在 Planner.plan 前调用该控制器，随后仍一次任务规划；每个子任务有自己的入口，保持既有并发/部分成功/确定性汇总。v1–v3 metadata 不变。

主动选择模型超时、结构解析错误或服务不可用时，记录 MEMORY_RECALL_UNAVAILABLE 安全活动，本次不召回，继续原任务；不重复选择、不补造长期事实。若当前任务明确依赖历史而未召回，回答说明无法找到/读取历史或请求用户补充。非法 MemorySearchArgs 作为结构化 observation 返回，不执行向量查询；业务权限、SQL 归属或原任务依赖故障仍按原流程处理，不能因记忆降级掩盖越权。未授权身份和上下文预算错误不吞掉。

### 7.2 M2a Planner

每次规划/复评前使用 Planner 自己的 MemoryRecallController，整轮最多 2 次搜索，复评不重置额度；已有 observation 可保留且交付前复核。PlannerLoopDecision 不增加假业务任务。最终 compose 可看 Planner 自己已检索内容及已提交报告，不开启新搜索。

Plan 请求增加内部 memory_observations，compose 请求只携带 Planner 自己的安全历史 observation；它们不存进公开 metadata。单 Agent 的同类 observation 在 system 之后以明确标识的 user 数据块加入，与近期原文/当前问题共用总预算。RAG 改写仅当前 knowledge 消费者可见自己的 observation。M2a 的普通模型动作/检索失败规则不因新增记忆改变。

### 7.3 M2a 专业 Agent

AgentAction 联合增加 MemorySearchAction(kind=memory_search,arguments=MemorySearchArgs)，四专业均可调用。公共 retrieve 仍仅 knowledge_agent 可用；新增 MemoryObservationData 及内部 ActionObservation kind。搜索占用现有一个 ReAct 决策与父动作额度，不增加任务步数，最后一步仍只能 finish。

每任务最多 2 次 memory_search；knowledge 最多 2 次公共检索独立计数，但共享父预算。TaskReport 不保存原始 memory observations，不将它们注册为可信 outputs/evidence_refs。

### 7.4 预算与防循环

整轮最多 8 次搜索、每消费者最多 2 次，空/失败也占额。相同 query/kinds/top_k/用户快照可复用候选 ID，但仍需显式动作、权限复核、额度与审计。失败本轮无自动重试，可在剩余额度内由模型发出不同查询。模型选择调用计入父 LLM 次数，搜索计入父动作数，Embedding 单列。

父 RunBudgetState 在 ChatService 接受运行后、路由/前置维护之前建立，贯穿整个请求直到尾部维护结束；M1/M2a 复用 current_budget，不另建/重置。长期搜索仅由 reserve_memory_search 原子扣一次父动作，M2a 的通用动作预留对该分支不重复扣。提取调用只在传输适配器计一次模型额度，不能控制器与传输层各扣一次。父截止时间仍以原 run 起点计算。

非 M2a 也使用 RunBudgetState：单目标最多 12 次模型/8 次动作，M1 最多 40 次模型/16 次动作，同时保留原本较小的业务工具子额度。剩余时间不足最终输出预留时结束召回，不能无限搜索；全局上限不能被独立控制器重置。每次规划前若已搜两次，直接继续规划，不再额外发 continue 选择请求。每个消费者整个父 run 至多 3 次选择请求，跨复评累计；选择 continue 只结束当次召回阶段，下一次复评可在剩余额度内再选择。

## 8. 数据模型与迁移

迁移暂定 0007_three_level_memory，父版本 0006_agent_steps；本轮仅核对源码迁移链。编码前再核对 alembic heads/current 后定编号，本轮不连接或升级本机库。新表沿用 InnoDB/utf8mb4/utf8mb4_bin、UTC DATETIME(6)，隔离 SQLite 测试；0001–0006 不变。

| 对象 | 字段与约束 |
| --- | --- |
| conversations | 新增 memory_policy、working_archived_through_seq；context_version 复用 |
| memory_user_states | user_id 主键、revision、forget_before_by_key JSON；用户级锁，不依赖 User 表 |
| memory_compactions | id/user_id/conversation_id、expected/target_cursor、source_message_ids/hash、phase、draft、claim_token/lease、attempt_count/next_attempt_at/error_code、created_by_run_id、created_at/updated_at；唯一(conversation_id,expected_cursor) |
| memory_records | id/user_id、kind、preference_key 可空、text、record_version/revision、basis/confidence、status=staged/active/superseded/deleted、compaction_id 可空、source_conversation_id/message_ids/hash/time、content_hash、embedding_profile、expires_at/deleted_at、created_at/updated_at |
| memory_operations | id/user_id、operation_kind=delete/preference_edit/reindex、idempotency_key/payload_hash、target_record_id、phase、attempt_count/next_attempt_at/error_code；唯一(user_id,idempotency_key)，索引维护/管理写入补偿 |
| memory_access_audits | id/user_id/run_id/conversation_id、consumer_id、action_kind、query_digest/参数字段名、result_count、status/error_code/elapsed_ms/created_at；无检索词/正文/提示词 |

自动记录来源最多 5 个 ID，手工更正保留替代关系与旧来源，不伪造消息。SQL 索引覆盖(user_id,kind,status,expires_at)、(user_id,preference_key,status)、(phase,next_attempt_at,lease_expires_at)。有效偏好替代依靠用户锁，不假定 nullable unique 能限制 MySQL NULL 行。

运行活动的原始审计与压缩状态均保存在 SQL。记录 model_id/extraction_schema_version、源时间与向量 profile 供追溯。SQL/向量载荷摘要由服务端规范化后计算，不信任模型提供的 hash。

记忆表 ID 使用 UUID String(36)，user_id 为 String(64)，phase/status/kind/basis 用有长度上限的字符串并在服务层校验，正文用可容纳长文本类型，来源与草稿用 JSON。memory_compactions 与源 conversation/run 建归属一致的复合外键；memory_records.compaction_id 可空关联任务，手工记录无假任务，增加 supersedes_record_id 保存替代来源；memory_access_audits 关联当前运行，不把 planner 假扮 tN。删除/更正只改长期记录，首版不做源聊天硬删除。来源/正文哈希统一 SHA256 十六进制64字符。

领取、归档、新消息终态、手工管理的锁顺序统一为 conversation（需要时）→memory_user_states→任务/记录，不能持有用户锁再请求会话锁。索引成功但偏好候选在最终锁内输给并发新版本时，将该 staged 候选标记 superseded，情景和工作边界仍可提交，并登记孤儿向量清理；不因一个未胜出的偏好阻塞情景归档。

## 9. 管理 API、活动与前端

### 9.1 管理接口（待实现）

沿用 /api/v1、snake_case、当前成功封装与 code/message/request_id 错误。服务端注入身份，跨用户 ID 统一 404。

| 接口 | 契约 |
| --- | --- |
| GET /api/v1/memories?kind=&cursor=&limit=20 | limit 1–50，created_at/id 游标，仅当前有效记录；零模型/Embedding/补偿 |
| GET /api/v1/memories/{memory_id} | 文本、版本、来源、过期时间；来源可经已授权历史入口定位 |
| PATCH /api/v1/memories/preferences/{preference_key} | value、expected_version（0 表示首次），产生 manual 新版本 |
| DELETE /api/v1/memories/{memory_id} | expected_version；立即 SQL tombstone，返回 deleted=true/index_cleanup=pending或complete |

PATCH/DELETE 带 UUID Idempotency-Key；同键同载荷返回原结果，不同载荷 409，版本冲突 MEMORY_VERSION_CONFLICT，参数错误 MEMORY_ARGUMENT_INVALID（HTTP 400，沿用项目约定）。偏好更正索引就绪才替代旧版；索引失败 503、旧版仍有效，下次同键可恢复。用户主动保存/删除即授权，不弹自动学习确认；业务确认流程保持。

SQL tombstone 后旧向量不可召回，清理失败可补偿。删除不回退归档边界、不重注入原文；物理清理阶段清空该记忆正文，保留最小墓碑/审计。删除长期记录不等于删除 MySQL 原始聊天，界面须说明。首版不增加聊天删除接口。

### 9.2 安全活动与兼容

新增 SSE memory_status（JSON type 同名）与消息/运行安全字段 memory_activity，不修改 metadata v1–v4 固定键。MemoryActivity 固定 activity_id、operation=compact/search、consumer_id、status=running/succeeded/empty/deferred/failed/interrupted、result_count、elapsed_ms、error_code；不含 query、命中、偏好、来源会话、claim。

历史与快照从 SQL 审计/任务组装同一投影，旧记录缺字段视为空列表。M2a 内部 memory_search 的公开 StepSnapshot 映射 action_kind=tool/action_name=search_memory，保留原 v4 类型与状态；私人 observation 不投影。memory_status 覆盖 Planner/单目标活动；M2a 已在任务步骤展示的搜索不另显示第二条活动，memory_status 按 activity_id 更新对应记录。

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
| MEMORY_RECALL_DECISION_TIMEOUT_SECONDS / MAX_OUTPUT_TOKENS | 3 / 256，最多 3 次选择 |
| MEMORY_SEARCH_TOP_K / CANDIDATES / MAX_TOKENS | 3 / 12 / 1200 |
| MEMORY_MAX_COSINE_DISTANCE / PREFERENCE_MIN_CONFIDENCE | 0.50 / 0.80，待校准初值 |
| MEMORY_EPISODE_RETENTION_DAYS / PREFERENCE_RETENTION_DAYS | 180 / 365 |
| MEMORY_CHROMA_PERSIST_DIR | .data/memory/chroma，与公共目录不同 |

启用校验模型、Embedding 配置与私人路径，不依赖 RAG_ENABLED。父时长/租约校验延续，加入有限召回、一批维护和最终输出预留的可行性校验，不自动放宽预算。尾部维护异常（含超时）在独立 try/catch 中降级，completed 后父超时不能覆盖终态。

日志只记录 request/run/consumer/compaction ID、数量、版本、阶段、耗时、计数方法、usage、错误类型；私人适配器不输出 SDK 异常正文。审计仅字段名和 query 哈希，模型供应商 usage 与估算分开、Embedding 单列，不虚称完整计费统计。

维护入口 python -m app.cli.memory，支持 process-compactions、repair-index、expire；显式用户/会话与 batch_limit（默认 10、最多 100）、dry-run 只读。process-compactions 会调模型，repair-index 会调 Embedding，帮助文档明确。启动/GET 不执行付费维护，删除/过期先 SQL 失效再补偿索引清理。

## 11. 模块与服务接口

| 文件（backend/app/ 下） | 责任/接口 |
| --- | --- |
| schemas/memory.py | WorkingMessage、CompactionDraft、MemorySearchArgs/Result、RecallDecision、MemoryActivity、管理类型 |
| models/memory.py、repositories/memory.py | 表/归属/来源固定/领取与 CAS/偏好替代/幂等/召回回源，不调外部服务 |
| services/memory_compaction.py | MemoryCompactionService.process_one(context) -> CompactionOutcome，最多一批 |
| adapters/memory_extraction.py | MemoryExtractionModel.extract(messages,source_ids) -> CompactionDraft |
| adapters/private_memory.py | PrivateMemoryVectorStore.upsert/query/verify/delete 与 ChromaPrivateMemoryStore |
| services/memory_search.py | MemorySearchService.search(context,consumer_id,args,prepared) -> MemorySearchResult |
| services/memory_recall.py、adapters/memory_recall.py | MemoryRecallController.collect(context,consumer_id,prepared) -> tuple[MemorySearchResult,...]；MemoryRecallModel.decide(request) -> RecallDecision |
| services/memory_management.py、api/memory.py | list/get/update_preference/delete，服务端身份与管理幂等 |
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
| 显式/单目标/M1/M2a | 每种入口可主动搜索，单快照、角色隔离、预算有限 |
| 模型偏好 | 合格自动生效，零确认；无 user 来源/低置信/非法 key 拒绝 |
| 冲突/更正/删除/过期 | SQL 决定可见性，旧索引不返回，旧来源不学回删除偏好 |
| 恶意历史/旧业务事实 | 不提升为系统/公共证据/绑定/确认，仍实时查询 |
| 管理/活动 | 越权 404、参数 400、冲突 409，SSE/日志无私人命中正文 |
| 旧策略/关闭开关 | legacy 可用，新模式不复活原文，v1–v4 历史可恢复 |

已知限制：每请求一批使大积压逐步消化；固定 5 条过长可能 blocked，须显式维护调整模型预算后恢复；模型推断可能失真，门槛未校准；偏好达到压缩条件才跨会话可用；无正式认证不公开部署。后台队列/自动历史全量回填/正式质量测评不随首版实现。

新增后端行为先失败测试，覆盖正常/参数/权限/外部失败；完成后运行后端全量、前端测试与生产构建，并以独立真实 MySQL/Redis/Chroma 验证迁移、并发和补偿。真实模型抽样与质量测评分开。文档完成不代表代码或验收完成。
