# 三级记忆开发计划

**2026-12-21收尾状态：本计划对应的初始实现及后续统一检索范围已完成，用户决定保持当前能力；随后 MCP 工具已完成实现，当前入口见 MCP 实施记录和总计划。** 当前入口以 [统一检索设计](../../design/unified-memory-retrieval.md) 和 [已完成计划](2026-12-21-unified-memory-retrieval.md) 为准，源码head及上次核实本机库均0007。下方search_memory/2次配额、0006运行库、测试数量和原始任务清单属于2026-12-17历史阶段，不代表当前待办或运行快照。最新核查/限制见 [收尾核查](../../audit-memory-handoff-2026-12-21.md)，MCP准备见 [下一会话计划](2026-12-21-mcp-tools-next-session.md)。

2026-12-18后续核查：本机已3批成功提交、3条情景实际入私人Chroma；长历史检索决策容量、错误分类、正文核验及当前输入保护已按修订方案补回归修复。后端603 passed、前端46 passed、构建通过；本机真实模型主动召回和质量校准仍未验收，见 [专项核查](../../audit-three-level-memory-2026-12-18.md)。下方2026-12-17执行映射中的迁移/启用动作边界仅描述编码阶段。

> **For agentic workers:** 使用 superpowers:executing-plans 按任务顺序在当前会话执行。用户未授权子代理，不使用 subagent-driven-development；本计划不授权提交、推送、调用付费模型或升级当前开发库。

**Goal:** 实现 15 条触发、最早 5 条情景归档、模型自动偏好，以及 Planner/四专业 Agent 主动检索长期记忆。

**Architecture:** MySQL 管理来源/状态/权限，私人 Chroma 存摘要与向量，Redis 只缓存工作原文。以 SQL 持久化阶段与固定 ID 处理补偿；各消费者初始只获工作快照，主动调用 search_memory 才获得历史 observation。

**Tech Stack:** 现有 Python/FastAPI/Pydantic/SQLAlchemy/Alembic/MySQL/Redis/Chroma、可替换 LLM/Embedding、Vue 3/TypeScript，沿用现有测试框架，不新增编排或队列框架。

**Spec:** [三级记忆技术方案](../../design/three-level-memory.md)。开始编码前必须同时阅读此方案、AGENTS.md、HANDOFF.md；遇冲突先修订方案，不能只在代码里改变约定。

## Global Constraints

- 一条是单条 user/assistant completed 消息；>=15 触发，每批严格最早 5 条。允许奇数和跨问答边界，不删除 MySQL 原始历史。
- 新模式无默认摘要/画像注入。只有模型主动搜索才访问长期记忆，Planner 与每个专业消费者独立观察。
- 偏好自动总结、生效，无确认问题；白名单、用户来源、置信度、冲突和遗忘规则按 Spec。
- 成功写入私人索引并最终 SQL 提交后才推进工作边界。失败不撤销成功回答，不丢原文。
- 每个聊天请求至多处理一批压缩。搜索每 run 最多 8 次、每消费者 2 次；模型/动作/时间预算不可重置。
- 身份由服务端提供；向量用户过滤后再 SQL 回源校验，私人索引与公共 RAG 目录/集合隔离。
- 不改变实时业务校验、可信绑定、预览、独立 HTTP 明确确认、幂等与部分成功规则。
- 新增后端行为先失败测试；完成时必须后端全量、前端测试与构建。迁移只新增版本，0001–0006 不修改。
- 保留当前全部未提交改动与真实 .env。仅改本阶段涉及内容，不 reset/clean、不自动提交或推送。

## 执行准备与任务依赖

2026-12-17历史执行记录：计划已执行，映射见末尾；正文逐项条目保留原始意图，不把组合场景全部标成通过。当时编码前源码/开发库均0006，编码后源码head0007、开发库尚为0006；当阶段未改.env/升级现有库/调用付费模型/重启/提交，新API曾经Context7核对。后续2026-12-18已授权迁移本机库到0007，当前收尾以开头及HANDOFF为准。

任务依赖：1→2→3→4→5→6→7→8→9。依赖按顺序执行，不并行写同一服务；每任务先跑 RED，再实现并跑 GREEN。任务 3 可验证只归档情景且偏好列表为空的完整流程；任务 4 才增加自动偏好策略。最终功能以任务 9 验收为准。

Windows 从仓库根运行后端单测示例：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests/test_memory_policy.py -q
~~~

应用代码使用新库 API 前，先按当前工具规则通过 Context7 核对该库当前文档；本计划不提供未经核实的 Chroma/Alembic API 调用片段。迁移编号在编码前核查；如已有新 head，更新 Spec 和计划再新增。

## 文件分工

| 新增文件 | 责任 |
| --- | --- |
| backend/app/schemas/memory.py | 所有记忆入参、状态、草稿、命中、活动和管理类型 |
| backend/app/models/memory.py | 5 张记忆表 |
| backend/app/repositories/memory.py | SQL 来源/领取/CAS/索引回源/偏好锁/管理幂等/审计 |
| backend/app/services/memory_policy.py | 纯函数选择最早 5 条、新模式裁剪，无外部 I/O |
| backend/app/services/memory_compaction.py | 有界压缩与跨存储阶段推进 |
| backend/app/adapters/memory_extraction.py | 结构化摘要/偏好模型 |
| backend/app/adapters/private_memory.py | 独立私人向量协议与 Chroma 实现 |
| backend/app/services/memory_preferences.py | 候选接纳与冲突排序，供压缩/管理共用 |
| backend/app/services/memory_search.py | 受控长期检索与 SQL 校验 |
| backend/app/adapters/memory_recall.py、services/memory_recall.py | 主动选择协议与有限召回控制 |
| backend/app/services/memory_management.py、api/memory.py | 管理查询/更正/删除 |
| backend/app/cli/memory.py | 显式有界补偿/重建/过期 |
| frontend/src/services/memory.ts、components/MemoryPanel.vue | 类型/API、可管理记忆 UI |

修改现有模块：models/chat.py、repositories/chat.py、services/memory.py、adapters/memory.py、services/intent.py、schemas/orchestration.py、services/chat.py、services/run_budget.py、main.py、core/config.py；Planner/专业接入修改 services/planner.py、services/planner_loop_orchestration.py、services/react_runtime.py、services/agents/{general,knowledge,business}.py、services/agent.py、adapters/agent_runtime.py、schemas/{agent_runtime,planner_loop,planner_public}.py；前端修改 services/api.ts、stores/chat.ts、views/WorkbenchView.vue。

### Task 1：类型、选择规则与默认配置

**Files:** 创建 schemas/memory.py、services/memory_policy.py；修改 core/config.py、.env.example；创建 backend/tests/test_memory_policy.py、test_memory_contracts.py。

**Interfaces:**

- WorkingMessage：id/run_id/seq/role/content/source_time，只代表已校验 completed 原文。
- select_compaction_batch(rows: list[WorkingMessage]) -> tuple[WorkingMessage,...]：len<15 返回空，否则最早 5；排序/唯一 ID 校验；不补齐消息对。
- CompactionDraft、PreferenceCandidate、MemorySearchArgs/Hit/Result、RecallRequest/Decision、CompactionOutcome、MemoryActivity、MemoryEditRequest、MemoryDeleteRequest 在此定义；所有字段按 Spec，extra=forbid。
- RecallDecision 为判别联合 ContinueRecall(kind=continue)、SearchRecall(kind=search,arguments=MemorySearchArgs)；RecallRequest 含 agent_id、message、history、observations、remaining_searches、可选execution_state（M2a的结构化目标/报告），不含 user_id 或自动长期正文。

- [ ] 写参数化失败测试，明确 14、15、16 条和角色边界：

~~~python
import pytest
from app.schemas.memory import WorkingMessage
from app.services.memory_policy import select_compaction_batch

@pytest.mark.parametrize('count,expected', [(14, []), (15, [1,2,3,4,5]), (16, [1,2,3,4,5])])
def test_batch_is_exactly_five_messages(count, expected):
    rows = [WorkingMessage(id=f'm{i}', run_id=f'r{(i+1)//2}', seq=i,
        role='user' if i%2 else 'assistant', content=str(i),
        source_time='2026-12-17T00:00:00Z') for i in range(1,count+1)]
    selected = select_compaction_batch(rows)
    assert [x.seq for x in selected] == expected
    if selected:
        assert rows[5].role == 'assistant'
~~~

- [ ] 运行该文件，确认因缺类型/规则失败；补充乱序、重复 ID、非法角色、NaN confidence、extra user_id、top_k=4、非法 preference_key、固定 15/5 配置失败测试。
- [ ] 实现纯选择规则与严格类型；添加 Spec §10 配置，旧配置默认值保持。实现示意：

~~~python
def select_compaction_batch(rows):
    ordered = sorted(rows, key=lambda row: row.seq)
    if len({row.id for row in ordered}) != len(ordered):
        raise ValueError('Duplicate source message')
    return tuple(ordered[:5]) if len(ordered) >= 15 else ()
~~~

- [ ] 运行两个文件确认通过；不要为纯类型任务连接外部服务。

### Task 2：SQL 来源、工作策略和迁移

**Files:** 创建 models/memory.py、repositories/memory.py、migrations/versions/0007_three_level_memory.py；修改 models/chat.py、repositories/chat.py、migrations/env.py；创建 backend/tests/test_memory_repository.py、test_memory_migration.py、test_memory_mysql.py。

**Interfaces:** MemoryRepository(database,chat_repo,settings) 提供：

- enqueue_if_due(session, user_id, conversation_id, run_id) -> str|None，供聊天成功事务调用。
- claim(user_id, conversation_id, owner_token) -> CompactionClaim|None；claim 含固定来源/游标/阶段/草稿，不泄露其他用户。
- save_extracted(claim,draft)；mark_indexed(claim)；commit_archive(claim) -> bool；record_failure(claim,code)；均条件匹配 claim_token/租约。
- working_messages(user_id,conversation_id,limit,oldest=False) -> list[WorkingMessage]，过滤 run/消息状态和工作边界。
- CompactionClaim 在 schemas/memory.py 定义，所有 source IDs 指向同用户同会话；用户 revision 修改持有 memory_user_states 行锁。

- [ ] 编码前运行只读 heads/current，核实父版本；当前开发库的 current 不可用时先检查连接配置，不修改库绕过。迁移测试使用临时 SQLite，真实 MySQL 测试仅显式 TEST_MYSQL_URL 的独立测试库。
- [ ] 先写迁移/仓储失败测试：从 0006 带旧消息升级后，原数据/hash/summary 不变；新字段 legacy_v1/0；其他用户 claim/working_messages 返回 404；失败 run 排除；唯一来源任务/过期 claim/CAS 失效。
- [ ] 运行上述定向测试观察失败后，按 Spec §8 建表/索引/FK，MySQL 表选项与既有一致；新增有界 SQL 查询，事务外不得持有 session 去调模型。
- [ ] 在 chat finish 的 SQL 事务中接入 enqueue_if_due，记忆开关关闭与 legacy 不创建任务；开始聊天 POST 时按 Spec 切换策略。不在 GET/独立路由里迁移会话策略。
- [ ] 测试同会话双领取只有一方成功；不同用户并发偏好替代以用户锁串行；回收后旧 token 不可提交。新增 DDL 若存在已部分执行结构，按 0006 经验做结构核验/可重入，禁止 stamp/关闭外键绕过。
- [ ] 运行 test_memory_repository.py、test_memory_migration.py、既有 test_migrations.py；真实 MySQL 另列结果，不把 skipped 当通过。

### Task 3：情景压缩、索引写入和工作边界

**Files:** 创建 adapters/memory_extraction.py、adapters/private_memory.py、services/memory_compaction.py；修改 services/memory.py、adapters/memory.py、schemas/orchestration.py、services/intent.py、services/chat.py、services/run_budget.py、main.py；创建 backend/tests/test_memory_compaction.py、test_private_memory.py、test_working_memory_v2.py。

**Interfaces:**

- MemoryExtractionModel.extract(messages: list[WorkingMessage],source_ids: tuple[str,...]) -> CompactionDraft；默认适配现有 model.structured_json，复用调用计数，不能调用旧纯文本 summarize 后无校验解析。
- PrivateMemoryVectorStore.upsert(records,vectors)、verify(records)、query(owner_key,profile,vector,kinds,limit)、delete(owner_key,ids)，均异步；参数只由服务端生成。
- MemoryCompactionService.process_one(context: AgentContext) -> CompactionOutcome；依赖 MemoryRepository/extraction/embedding/private_vector/settings，额度来自 current_budget；同请求已处理则 deferred。
- MemoryService.prepare/build/build_knowledge/retrieval_history 保留可选 prepared/task 参数，新策略只用未压缩原文，旧策略原样；PreparedMemory 新字段有兼容默认值。

- [ ] 写失败测试：16 条成功后 cursor=5、可见 11 条、MySQL 仍 16；第 6 条 assistant 仍被保留；第二次达到 15 再推进 5；初始模型请求无旧摘要/长期正文。
- [ ] 增加模型/Embedding/向量/最终 SQL 分阶段故障替身：未 committed 前 cursor 不动；已 extracted 不再次调用 LLM；向量已写但超时补偿先 verify；重复 process_one 不重复记录；超长固定 5 条 blocked、不少取。
- [ ] 实现状态推进，索引写入示意，精确类型以 Task 1 协议为准：

~~~python
draft = claim.draft or await extraction.extract(list(claim.messages), claim.source_ids)
await repo.save_extracted(claim, draft)
records = await repo.staged_records(claim)
vectors = await embedding.embed([row.text for row in records])
await private_vector.upsert(records, vectors)
await private_vector.verify(records)
await repo.mark_indexed(claim)
committed = await repo.commit_archive(claim)
~~~

此任务补齐 staged_records(claim) -> tuple[MemoryRecordSnapshot,...]，在 Task 1 类型文件定义快照，repo.save_extracted 创建稳定 ID；重入先按持久化阶段分支，以上只表示首次路径，不能每次盲目执行全流程。

- [ ] 实现 Redis v2 校验/版本比较、新策略逐条裁剪、summary_text 为空、只读路由过滤；测试旧 v1 故障回退与 legacy 用例仍通过。
- [ ] ChatService 在成功提交后独立有界 try/catch 处理，尾部父超时/断线不覆盖 completed；前置和尾部共享一次压缩额度，GET/启动零模型。main 注入独立向量与模型，RAG 关闭时记忆依赖仍可独立配置，shutdown 正确关闭共享/独立客户端且不重复关闭。
- [ ] 把父RunBudgetState建立提升到ChatService外层，覆盖路由、前置维护、执行与尾部；编排复用同一预算。测试搜索只扣一次父动作、模型传输只扣一次LLM，不因嵌套控制器重复扣减或重置。
- [ ] 运行三个新测试文件及 test_memory.py、test_multi_memory.py、test_intent.py、test_chat.py，确认缓存/旧行为无回归。

### Task 4：自动偏好、冲突和遗忘

**Files:** 创建 services/memory_preferences.py、backend/tests/test_memory_preferences.py；修改 repositories/memory.py、services/memory_compaction.py、adapters/memory_extraction.py。

**Interfaces:** accept_candidate(candidate: PreferenceCandidate,messages: tuple[WorkingMessage,...],min_confidence: float) -> bool；preference_rank(basis: str,source_time: str,source_seq: int,source_id: str) -> tuple，用于稳定比较。MemoryRepository.stage_preferences(claim,candidates)、activate_preferences(session,claim)；可见版本更新与归档同事务。

- [ ] 先写纯规则失败测试：

~~~python
from app.services.memory_preferences import preference_rank

def test_manual_edit_wins_over_new_inference():
    manual = preference_rank('manual','2026-12-01T00:00:00Z',1,'m1')
    inferred = preference_rank('inferred','2026-12-17T00:00:00Z',2,'m2')
    assert manual > inferred
~~~

- [ ] 测试 inferred 合格自动生效且不产生确认问题；来源仅 assistant、错误消息 ID、confidence<0.80、非法 key 不接纳；多 key 不互相覆盖，同级按来源时间，不按处理时间。
- [ ] 用户补充：无偏好时空列表；已有相同key/规范化值不重复写入、不新增版本/向量；模型提取可比较现有偏好，最终提交再次去重应对并发。
- [ ] 实现白名单/来源/置信度/排序；删除前来源不能越过 forget_before；并发 manual 编辑使自动候选最终失败时只清理 staged，不覆盖用户版。
- [ ] 测试偏好索引成功后才激活，旧版 superseded；旧向量残留 SQL 过滤；180/365 天过期以可注入时钟验证；完整摘要仍保留待确认/失败限定。
- [ ] 运行偏好和压缩仓储用例，确认一次压缩仍只有一个模型提取请求，未增加单独偏好请求。

### Task 5：受控长期检索、权限和预算

**Files:** 创建 services/memory_search.py、backend/tests/test_memory_search.py；修改 repositories/memory.py、adapters/private_memory.py、services/run_budget.py。

**Interfaces:** MemorySearchService.search(context: AgentContext,consumer_id: str,args: MemorySearchArgs,prepared: PreparedMemory) -> MemorySearchResult。MemoryRepository.resolve_hits(user_id,candidates,max_revision,now) -> tuple[MemoryHit,...]；RunBudgetState.reserve_memory_search(consumer_id) 原子扣父动作与单消费者/整轮额度，失败无部分扣费状态。

- [ ] 写失败测试：无 active/相关命中 empty；用户 A 向量即便伪造 user B 的 ID 也不得返回正文；staged/superseded/deleted/expired/hash/profile 不符全部丢弃；revision 超过快照排除。
- [ ] 断言向量 query 总含服务端 owner_key/profile/kinds；model args 中 user_id 解析失败。SQL 权限失败先于 Embedding。非法参数沿用本项目 HTTP 400 约定，不新增全局 422 行为。
- [ ] 实现一次 query Embedding、最多 12 候选、距离门槛、SQL 回源、最多 3 条/1200 估算 token；日志仅 digest 和状态，不能输出 SDK 私人载荷。
- [ ] 测试 unavailable 降级、第三次消费者搜索阻断、第九次 run 搜索阻断、并发额度准确；相同候选缓存交付前重新 SQL 校验，删除后不返回旧缓存正文。
- [ ] 测试记忆不进入 EvidenceRegistry/DomainOutput/InputBinding，历史 ID/金额不得生成预览授权；运行 search/private_vector 定向用例。

### Task 6：主动选择与全入口接入

**Files:** 创建 adapters/memory_recall.py、services/memory_recall.py、backend/tests/test_memory_recall.py、test_memory_agents.py；修改 Spec §11 中 Planner/专业文件、schemas/agent_runtime.py、services/run_budget.py、main.py。

**Interfaces:** MemoryRecallModel.decide(request: RecallRequest) -> RecallDecision；MemoryRecallController.collect(context,consumer_id,prepared) -> tuple[MemorySearchResult,...]。M2a MemorySearchAction/MemoryObservationData 与 MemorySearchResult 共用类型。消费者 ID 使用 planner、general_agent:single、knowledge_agent:single、venue_agent:single、billing_agent:single 或 agent_id:tN；复评不创建新 planner ID。

- [ ] 先写 continue 分支失败测试：初始 request 无长期正文、search 方法调用数为 0、无 Embedding；模型 search 才执行，返回 observation 后同角色可继续选择。
- [ ] 测试第三次决策只能 continue、每消费者整轮最多3次选择、同 run 多次 collect 不重置额度、Planner 已达两次搜索直接进入规划；不同角色不看其他命中；每次新模型请求过滤已删除 observation。
- [ ] 测试召回选择超时/解析失败生成MEMORY_RECALL_UNAVAILABLE后继续原任务，零补造记忆；权限和原任务外部失败仍结构化失败，不被召回降级吞掉。PlannerRequest/PlannerLoopRequest/CompositionRequest新增仅内部memory_observations字段，公开metadata与证据仍无正文。
- [ ] 实现控制器有限循环：

~~~python
for _ in range(3):
    request = await self.build_request(context, consumer_id, prepared)
    decision = await self.model.decide(request)
    if decision.kind == 'continue':
        break
    if request.remaining_searches == 0:
        break
    result = await self.search.search(context, consumer_id, decision.arguments, prepared)
    await self.remember_observation(context, consumer_id, result)
~~~

build_request 和 remember_observation 是本任务定义的控制器内部方法，状态存 run 作用域且不跨用户。模型调用/缓存交付/末步限制仍须在请求前扣预算和复核，不能把示意循环当作绕过上限的实现。

- [ ] 接入显式 chat/knowledge/tools、auto 单目标、M1 Planner/子任务；旧工具系统提示词重写时保留历史 observation 的低信任标识，不能将其拼成 system 指令。General 的自动偏好召回也必须由模型发起。
- [ ] 接入 M2a Planner review 前的 controller 和 ReAct memory_search 动作；搜索占原任务步数，最后一步仍 finish；compose 不再搜索。只读历史不能满足实时证据或预览条件。
- [ ] 对四专业、显式三模式、M1、M2a 参数化验证，运行新测试及既有 test_multi_*、test_planner_*、test_react_runtime.py、test_auto_*；保留部分成功、停止与旧 metadata 恢复。

### Task 7：管理 API 与显式维护

**Files:** 创建 services/memory_management.py、api/memory.py、cli/memory.py、backend/tests/test_memory_api.py、test_memory_maintenance.py；修改 main.py、repositories/memory.py。

**Interfaces:** MemoryManagementService.list(user_id,kind,cursor,limit)、get(user_id,memory_id)、update_preference(user_id,key,request,idempotency_key)、delete(user_id,memory_id,request,idempotency_key)。所有返回值使用 schemas/memory.py 管理响应；router 获取服务端用户，不接收身份字段。CLI 注入相同服务，不复制领域逻辑。

- [ ] 先写 HTTP 失败测试：列表分页、详情来源、manual 更正、删除；跨用户 404；错误 key/值/limit/expected_version 400；版本/同键不同载荷 409；向量故障 503 且旧偏好有效。
- [ ] 实现管理幂等 operation 与 SQL tombstone，删除旧向量失败仍不可召回；同键重放零重复写。更正记录 index-ready 后替代，不自动确认弹窗，不改业务确认 API。
- [ ] 实现维护 process-compactions、repair-index、expire，用户/会话过滤、batch_limit 默认 10/上限 100、dry-run 零外部请求；租约恢复和 blocked 显式重置有审计。
- [ ] 测试 repair-index 用 SQL 正文和当前版本重建，删除/staged 不复活，expire 先失效后清理；物理删除清空长期正文而不删原聊天，forget_before 保留。
- [ ] 运行 API/maintenance 与 search 回归；API GET/应用启动必须零模型/Embedding/压缩执行。

### Task 8：安全活动、工作台管理与错误显示

**Files:** 新建 frontend/src/services/memory.ts、components/MemoryPanel.vue、frontend/tests/memory.test.ts；修改 backend/app/schemas/chat.py、schemas/agent.py、api/chat.py、repositories/chat.py、services/chat.py、schemas/planner_public.py、repositories/agent_steps.py；修改 frontend/src/services/api.ts、stores/chat.ts、views/WorkbenchView.vue；新增 backend/tests/test_memory_activity.py。

**Interfaces:** MemoryActivity 完全按 Spec §9；SSE memory_status 与 JSON type 同名，消息/run 字段 memory_activity 缺省空数组。内部 memory_search step 公开映射 tool/search_memory，不将私人 observation 放 metadata v4。前端 listMemories/getMemory/updatePreference/deleteMemory 与 MemoryActivity 解码定义在 memory.ts。

- [ ] 先写后端投影失败测试：query/私人命中/claim/source IDs 不在 SSE 或活动；恢复 GET 不触发模型；旧 metadata v1–v4 仍解码；search step 映射后前端既有 v4 校验通过。
- [ ] 实现安全活动持久化与统一投影，前端按 activity_id 去重，不修改业务 tools 白名单以容纳私人调用；搜索走独立记忆服务。
- [ ] 写前端失败测试覆盖打开面板加载、偏好编辑保存、删除、源会话跳转、400/404/409/503 展示、断线后活动恢复和同 ID 去重。自动提取无确认弹窗；按当前 component-render.test.ts 的渲染方式测试关键点击，不只用源码字符串断言。
- [ ] 实现折叠面板和 API 类型，正文用户展开才显示；删长期记忆与删聊天的区别写在管理操作旁。临时 API 失败不清空已有回答或伪装保存成功。
- [ ] 运行 backend/tests/test_memory_activity.py、frontend 下 npm test、npm run build；解决类型和交互错误后进入整体验收。

### Task 9：全链路验收与运行交接

**Files:** 创建 backend/tests/test_three_level_memory_integration.py、docs/implementation-three-level-memory.md；修改 README.md、docs/{HANDOFF,ROADMAP,PRD,README,deployment,documentation-audit}.md、docs/design/{chat-and-memory,api-and-domain-model,three-level-memory}.md、智能客服.md。

- [ ] 先用隔离 Alembic SQLite + ASGI SSE + HTTP 模型/Embedding 替身 + 私人向量替身写失败场景：达到阈值→只归档 5 条→新会话主动搜索→自动偏好→更正/删除→旧命中失效。create_app 增加可选 memory_extraction_model、memory_recall_model、private_memory_vector 注入，生产默认仍为真实适配器。
- [ ] 集成覆盖模型继续无搜索、两消费者并行、部分成功、阶段故障/取消/租约/幂等恢复、公共 RAG 隔离、GET 零执行。验证预算上限、当前问题一次、原历史完整、没有重复摘要或未经确认的业务结果。
- [ ] 在独立真实 MySQL/Redis/Chroma 环境验证新迁移升级/部分 DDL 重入/行锁、缓存 v2 版本与 TTL、私人集合过滤/documents/向量写后核验与删除残留过滤；不得使用现有业务库生成测试数据。真实集成缺依赖时清楚列为未测。
- [ ] 运行最终门槛并记录实际结果：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q
~~~

在 frontend 工作目录分别执行：

~~~powershell
npm test
npm run build
~~~

- [ ] 需要真实模型语义抽样时另列调用数/范围/费用授权，不因计划文字自动调用；正式记忆质量评测与距离/置信度校准单列，不把替身通过当真实语义达标。
- [ ] 更新实施记录：变更范围、命令/结果/跳过、故障修复、已知限制。仅在用户授权升级现有开发库时先备份、记录 manifest/哈希、验证恢复策略并迁移；本计划不执行该升级。
- [ ] 自检后交付：Spec §12 每行对应测试或明确未验收项；现有未提交改动完整保留，无真实密钥/.data 入 Git。用户未要求提交，保留可审查改动。

## 完成标准与当前状态

代码完成标准：所有新行为有失败测试历史、正常/参数/权限/外部失败覆盖，后端全量/前端测试/构建通过；独立真实依赖和真实模型未运行项单列，不能用“全通过”掩盖跳过。管理 API、活动安全、业务确认边界都属于本模块交付。

**本轮状态：Task 1–9代码和文档均已执行，自动化及独立真实依赖验证已完成。** 最新命令、结果和未验收项见 [实施记录](../../implementation-three-level-memory.md)。原始细项中未单独验证的组合场景继续作为覆盖目标，不以全部打勾代替证据。

## 执行映射（2026-12-17）

| 任务 | 实际产物与验证 | 状态 |
| --- | --- | --- |
| 1 类型/策略/配置 | schemas/memory.py、memory_policy.py、Settings/.env.example；test_memory_policy.py，允许空偏好、身份额外字段拒绝 | 已实现 |
| 2 SQL/迁移 | models/repositories/memory.py、0007、chat事务入队；test_memory_repository.py与真实MySQL正常/部分DDL重入两组 | 已实现；0001–0006未改 |
| 3 压缩/索引/工作边界 | memory_compaction、extraction/private适配器、Redis v2；test_memory_compaction.py/private_memory.py/working_memory_v2.py；含积压与预算预留 | 已实现 |
| 4 自动偏好 | memory_preferences、提取时比较现有画像、最终锁内再次去重；同偏好仅1版本/1次向量化，手动更正与删除/过期回归 | 已实现 |
| 5 检索/权限/预算 | memory_search与reserve_memory，SQL回源/版本/profile/revision过滤；test_memory_search.py、private_memory.py；新集合未创建返回empty | 已实现 |
| 6 主动选择/全入口 | RecallController位于memory_search.py；显式/单目标/M1/Planner接入，ReAct typed memory_search；test_memory_actions.py/adapters.py与ASGI跨会话测试 | 已实现；全角色真实供应商组合未验收 |
| 7 管理/维护 | memory_management、api/memories.py、cli/memory.py；test_memory_management.py/maintenance.py与ASGI管理400/404/409/503 | 已实现 |
| 8 活动/UI | memory_status、memory_activity安全投影；MemoryPanel/MemoryActivity、memory.ts与store恢复；前端状态/实际组件编译渲染回归 | 已实现；浏览器点击端到端未运行 |
| 9 验收/交接 | ASGI SSE+隔离Alembic、真实SDK HTTP替身、独立MySQL/Redis/Chroma；最终全量/前端/构建、实施记录/交接/部署/索引同步 | 已执行，实测结果与限制见实施记录 |

实际接口整理：CompactionClaim放在repositories/memory.py；RecallController.recall与MemorySearchService同文件；管理路由为api/memories.py；extract多传existing_preferences。偏好候选的同级冲突按来源时间、相同时间保留当前active，不另作seq/ID排序。snapshot采用已用的dataclass/dict边界，不引入没有调用者的新类型。测试按行为合并到上述文件，未照原稿额外创建contracts/migration/preferences/recall/agents/activity空文件；原稿的伪代码不是最终API。

未执行项：付费真实模型语义质量/门槛校准、本轮浏览器端到端、全部阶段强杀重启/全角色并发组合、新Docker镜像交付；结构化调用/Embedding完整成本统计后置。原始清单中这些细项保留为待覆盖目标。现有开发库迁移和实际开关启用不属于本轮已执行动作。
