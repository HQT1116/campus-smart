# 三级记忆实施记录

## 2026-12-21：每五次摘要提取开放类别画像

用户追加“每触发五次情景摘要提取一次画像，不限六类偏好”。先写 [画像技术方案](design/profile-memory-cadence.md) 和 [开发计划](superpowers/plans/2026-12-21-profile-memory-cadence.md)，新增失败测试复现每批画像及新类别拒绝后实现。当前情景模型仅输出EpisodeDraft；每用户跨会话五批committed摘要在用户锁下形成一个memory_profile_jobs，单独参考25条原文及既有画像输出ProfileDraft。回答保存后最多尝试一个任务，沿用父模型额度/截止时间及MEMORY_COMPACTION_*预算；失败不回滚情景、空结果也完成本组。领取/重试不计入摘要次数，草稿与索引可恢复，三次失败后blocked，历史成功摘要后续聊天/CLI可接续分组。

PreferenceKey开放1–64字符snake_case；六项内置值域保留，其他稳定偏好允许1–80字符短值。每任务最多3个候选，不限制全局类别总数。提示词禁止敏感画像和可执行指令；服务端限制类别名、长度、来源和置信度，不能把词法过滤当成完整语义识别。候选需要本组user来源；同值去重不建版本/向量，manual优先、explicit/inferred、来源时间及forget_before屏障保留，最终提交再次复核并清理失效向量。跨会话来源画像以null会话ID保存为全局记录，统一检索使用all_conversations；read_memory_source仍只展开情景。

新增repositories/memory_profiles.py、services/memory_profiles.py、adapters/profile_extraction.py和0008_profile_memory迁移。迁移创建一张画像任务表，为memory_compactions/memory_records加profile_job_id；可识别相同已建结构并拒绝冲突，0001–0007不改。管理API沿用现有路由支持开放key；前端显示新key、可更正/删除，profile活动仅状态/数量/耗时/安全错误，初始上下文仍不注入画像。

验证先后记录：首批新增测试5 failed/4 passed，证实新行为尚不存在；定向实现后补齐旧每批画像测试/迁移版本假设，最终聊天集成3 passed。完整后端第一轮728 passed/8 skipped/12 warnings（231.32秒）；随后补充真实本地Chroma、连续失败/取消/来源变化等，专项23 passed/1 skipped/6 warnings。最后普通book_name偏好被敏感类别过滤误拒，失败测试复现后修正，画像专项21 passed。最终全量结果在本节后续记录，不把首次失败隐去。

最终全量：**734 passed、8 skipped、13 warnings，238.19秒**，覆盖最后校验修正与全部新增测试。跳过为未配置独立MySQL/Redis测试连接7项和Windows符号链接1项；警告为既有Embedding负面序列化1项及Chroma旧配置12项。前端**52项通过**；vue-tsc/Vite构建通过（6.59秒，保留既有大chunk提示）；Compose config -q、git diff --check与本轮17份Markdown本地链接通过；源码alembic heads为0008_profile_memory。真实Chroma使用临时独立目录和Embedding替身，验证画像正文/索引、本人召回和其他用户不可见。没有付费LLM/Embedding供应商、独立真实MySQL/Redis新验收或浏览器端到端；MySQL离线SQL与SQLite迁移往返/重入经过测试，不能当成MySQL实机新迁移验收。

最终后端命令（仓库根）：

~~~powershell
$env:PYTHONUTF8='1'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/profile-full-final
~~~

**运行库本轮未迁移。** 本机库最后核实0007，加载本版前须备份当前数据并升级到0008，关闭三级记忆开关也需要新增ORM关联列。仓库根命令如下；不要stamp或覆盖旧库。迁移本身不会提取画像或调用模型。

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini current
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini upgrade head
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini current
~~~

无新增必填env字段；间隔固定五批。沿用THREE_LEVEL_MEMORY_ENABLED、LLM_*、EMBEDDING_*、私人Chroma与MEMORY_COMPACTION_*，MEMORY_MAX_PREFERENCE_CANDIDATES=3只限制单次候选数。25条完整请求超过预算会延期/最终blocked，需调整模型预算后显式恢复，不静默少读来源。需停止同目录Chroma占用进程再独立维护：

~~~powershell
# backend目录；dry-run只读、零模型/Embedding/索引
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory process-profiles --user-id demo-user --limit 1 --dry-run
# 非dry-run会调用已配置模型/Embedding；reset-blocked只重置指定用户画像
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory process-profiles --user-id demo-user --limit 1
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory process-profiles --user-id demo-user --limit 1 --reset-blocked
~~~

可在工作台“我的长期记忆”中查看/编辑/删除画像，也可GET /api/v1/memories?kind=preference。第五批形成任务不保证必有画像；无稳定新增信息时返回空、时间/模型额度不足时延期。新类别以key显示，不自动翻译类别名。原有暂存变更保留，无提交/推送、真实.env/现有库/索引写入或服务重启。MCP 已在后续增量实现，检索质量/规模优化暂缓。下方均为此前阶段证据。当前 MCP 状态见 implementation-mcp.md。

首次实现：2026-12-17；最近更新：2026-12-21。按 [技术方案](design/three-level-memory.md) 和 [开发计划](superpowers/plans/2026-12-17-three-level-memory.md) 实现；用户追加“画像可以为空，与已有偏好一致不必重复写入”已纳入模型提示、服务端去重和回归。

## 2026-12-21 阶段收尾与MCP交接

用户选择记忆保持当前实现，随后已完成四领域 MCP 与 academic Agent。本节只记录记忆阶段收尾，不新增/修改应用行为；对照表、修正和已知限制见 [收尾核查](audit-memory-handoff-2026-12-21.md)，当前 MCP 实现、计划与验证见 [MCP实施记录](implementation-mcp.md) 和 [总计划](superpowers/plans/2026-12-21-mcp-tools.md)。通用检索质量/性能优化暂缓，不作为 MCP 前置任务。

本轮重新运行完整后端命令（PYTHONUTF8=1，D:/condaenv/campus-smart/python.exe -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/handoff-final-20261221），**711 passed、8 skipped、12 warnings，207.29秒**；frontend分别npm test（**50 passed**）及npm run build（vue-tsc/Vite通过，既有大chunk提示）。docker compose config -q及backend目录alembic heads通过；这是记忆阶段历史验证，当前源码 head 已由后续画像增量更新为 0008_profile_memory。8项跳过/12项警告原因与下节相同；最新文档链接/diff核对见收尾核查。本轮未重新连接现有MySQL/Redis、修改真实.env/数据/索引、重启、调用付费模型或提交，实际模型质量/浏览器/规模性能未新增验收。

## 2026-12-21 统一记忆检索工具

用户希望由模型选择检索方式或混合检索，自行填写改写、关键词、时间、数量和字段；匹配过多时返回有界结果并提示继续。已先编写 [统一技术设计](design/unified-memory-retrieval.md)、[执行计划](superpowers/plans/2026-12-21-unified-memory-retrieval.md) 并更新PRD/三级记忆指向，再按失败测试推进实现。旧query_chat_history/search解析兼容，新模型能力表统一展示retrieve_memory和来源读取。

新增schemas/memory_retrieval.py、repositories/memory_retrieval.py、services/memory_retrieval.py。模型选择semantic/keyword/time/hybrid/list，以及episodic/preference/chat_message目标；自行生成query/rewritten_query、keywords及all/any、带时区起止时间或时间点/窗口、当前/本人全部会话、角色、顺序、limit、return_fields及cursor。字面关键词转义%/_，时间左闭右开并UTC规范化；未知字段/身份、无效组合和超界参数由Pydantic拒绝。

keyword/time/list在SQL精确过滤并计数，以稳定键集分页，包含归档和未归档本人已完成原文，不调用Embedding/Chroma。semantic沿用情景/偏好向量，并可展开经过来源hash校验的情景原文；未建立逐消息向量或回填。hybrid组合向量与最多100个关键词SQL候选，以RRF(k=60)去重排序；时间/范围/角色在两路交付前硬过滤，关键词是其中一个召回分支。向量失败时混合模式明确退为关键词分支；SQL或审计失败不能交付私人正文。

统一结果提供items.fields投影、total_matches（精确SQL模式）或candidate_count（有限相关候选）、每页query_id、分页链retrieval_id、offset/next_cursor/has_more及complete/partial/notices。匹配过多/省略正文/片段/候选范围/向量降级均显式标记；单条超预算才Unicode安全截断，已有完整条目时下一条留到下一页。相关候选即使末页也不声称全量；全量问题汇总优先list+chat_message+user，并核对当前实际保留的同链页面连续覆盖0至total且正文完整。

MemorySearchService.retrieve接入RecallController及专业ReAct memory_retrieve，覆盖Planner、单目标、M1与M2a私人上下文。模型取得服务端current_time及Asia/Shanghai用于相对时间解析，工具只接受绝对时间。交付前从SQL重建并核对来源/状态/版本，不信任缓存投影；游标绑定用户/当前会话/父run/消费者/条件和快照，分页不重新Embedding。情景命中可授予同消费者来源读取。统一额度耗尽不重新展示旧搜索能力。新配额每次原子扣一次父动作，翻页同样计费，ReAct步骤和最后finish限制保留。

新增Settings/.env.example/可选Compose映射，未配置时使用默认值：

| 配置 | 默认及约束 |
| --- | --- |
| MEMORY_RETRIEVAL_PER_CONSUMER | 4，范围1–4；另受专业步骤限制 |
| MEMORY_RETRIEVAL_MAX_CALLS_PER_RUN | 8，范围1–8；另受父动作限制 |
| MEMORY_RETRIEVAL_MAX_TOKENS | 8000，范围1024–16000；完整结果JSON的UTF-8估算字节 |
| MEMORY_RETRIEVAL_TIMEOUT_SECONDS | 5秒，大于0、最大10秒 |
| MEMORY_RECALL_MAX_OUTPUT_TOKENS | 默认从256调为768，为生成多字段参数留出输出预算 |

已有.env若显式设召回输出256仍覆盖默认，建议自行调到768；真实.env未自动修改。旧MEMORY_SEARCH_*/MEMORY_HISTORY_*只约束兼容调用。SSE/历史/GET仅retrieve状态、数量、耗时、安全错误码；前端显示“检索记忆”，严格拒绝正文、过滤参数、ID、评分与游标，恢复不重执行。

新增test_memory_retrieval.py共33项，覆盖参数错误、权限先于依赖、三目标/本人跨会话、字面关键词/时间点、精确总数/分页与绑定、改写Embedding、RRF去重及硬过滤、来源展开、字段/字节预算、并发配额/取消、向量降级与SQL/审计失败、缓存篡改和原文状态撤销。包含真实HTTP结构化模型协议替身、Recall/ReAct及ASGI长对话：22条用户发言（1问候+21问题）、至少30条归档原文，两页查询将全部用户原文送入实际回答提示；验证安全SSE与GET零重执行。前端增加retrieve解码/拒绝私密字段/实际组件渲染测试。

小窗口适配器测试先暴露新增Schema及时间字段挤占4096预算的问题，压缩说明和Schema后通过；维持服务端完整类型/权限约束。新增默认输出额度测试先因256失败，再上调768。决策请求可以仅在副本省略大页正文，保留分页元数据并标记BODY_OMITTED，不修改原始观测和最终回答依据。定向检索+适配器最终55 passed；此前一次全量709 passed，最终代码包含后续小窗口/输出额度调整，完整复验如下。

最终命令（仓库根；前端两项在frontend执行）：

~~~powershell
$env:PYTHONUTF8='1'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/unified-final
docker compose config -q
git -c core.safecrlf=false diff --check
~~~

结果：**后端711 passed、8 skipped、12 warnings，202.50秒；前端npm test 50 passed；npm run build的vue-tsc/Vite构建通过。Compose配置、diff及15份文档本地链接检查通过。** 8项跳过为未配置独立TEST_MYSQL_URL/TEST_REDIS_URL/TEST_MYSQL_MIGRATION_URL（7）和Windows符号链接权限（1）；警告为既有非法Embedding负面测试Pydantic提示（1）与Chroma旧Embedding配置弃用提示（11）。前端保留既有大chunk提示。最终全量后只同步文档和验证记录。

本轮（统一记忆检索阶段）无新增依赖/HTTP/数据库结构；当时 Alembic head 为 0007。后续画像增量已将源码 head 更新为 0008_profile_memory；未修改真实.env、现有数据库/索引、重启后端、重建容器或调用付费LLM/Embedding。模型替身证明参数和数据链路，不证明真实LLM决策/分类质量；未新增真实MySQL性能、浏览器端到端或无限长会话全量覆盖承诺。字面SQL查询可能扫描本人消息，受工具超时限制；步骤/额度/上下文有限，不能覆盖时必须说明部分范围。语义仅既有情景/偏好向量与情景来源展开，未归档原文可用关键词/时间/list读取。

## 2026-12-21 通用关键词、时间及批量原始历史查询

用户澄清“首问只是例子”，实际需要关键词/时间匹配、列出问过的问题及总结当前会话全部问题类型。已先更新PRD与 [技术方案6.6](design/three-level-memory.md#66-通用原始对话条件查询2026-12-21-范围修正)，再新增失败测试和实现。原先conversation_start作为兼容保留，模型优先按通用条件/顺序查询，不把关键词强制规则或语义top-k当作全量查询。

新增ChatHistoryArgs/ChatHistoryResult、MemoryRepository.history_page、ChatHistoryService及MemorySearchService.query_history。按服务端用户及会话授权，SQL同时校验Conversation/ChatRun归属、消息/run completed、固定快照及排除当前run；含归档与未归档聊天。关键词最多5项，每项最多80字符，字面子串all/any匹配，英文字母不区分大小写且百分号/下划线转义；时间须带时区并转UTC，区间左闭右开。默认当前会话、role=user、asc、每页20条（最大50）；scope=all_conversations仅在当前用户明确要求其它/历史/全部会话时生效，否则服务端强制current_conversation并标记SCOPE_FORCED_CURRENT；仍只返回本人数据。按时间/会话/seq/id键集分页，游标绑定当前用户/会话/父run/消费者/规范化条件及快照，无任意SQL/身份/消息ID参数。

结果提供total_matches/offset/next_cursor/has_more/complete，按完整JSON的UTF-8估算字节限额返回；页面有完整内容时下条放不下留到下页，仅空页仍放不下的单条才明确标记content_truncated。complete只表示从offset0开始的单页完整覆盖；多页须保留页面同条件、连续覆盖0至total且无截断，末页has_more=false不足以证明全量。裁剪早页、超配额、极长消息都须说明局部范围。用户消息包含问候等，LLM须依据原文识别问题，不能把用户消息数称为问题数。

RecallController新增query_history及剩余额度，最多9次选择（搜索2+来源2+条件4+continue）；Planner与四专业均可主动查询，M2a为memory_query_history动作，受原有步骤限制且最后一步只能finish。私人结果不进入可信证据/DomainOutput/绑定/确认，交付前按同run服务端query_id重新SQL核验，不信任缓存正文。每页原子扣一次父动作；无Embedding/Chroma/额外LLM依赖，无自动重试。审计仅hash/状态/数量等，前端query_history活动显示“查询对话记录”，SSE和GET恢复不含条件、原文或游标。

新增环境字段都有默认值，无需额外填写；Settings、.env.example及可选Compose映射已同步：

| 字段 | 默认值 | 约束 |
| --- | --- | --- |
| MEMORY_HISTORY_PER_CONSUMER | 4 | 1–4，另受专业步骤限制 |
| MEMORY_HISTORY_MAX_CALLS_PER_RUN | 8 | 1–8，另受父动作/时间限制 |
| MEMORY_HISTORY_MAX_TOKENS | 8000 | 1024–16000，完整结果JSON UTF-8估算字节 |
| MEMORY_HISTORY_TIMEOUT_SECONDS | 3 | 大于0、最大5秒 |

测试新增test_chat_history_query.py的29项：关键词AND/OR/字面通配符、带时区半开时间、角色/降序、已归档与未归档分页、当前run/失败/晚完成排除、本人跨会话与越权、游标过滤/消费者/run绑定、参数拒绝、SQL/审计失败、正文预算/分页边界、全局并发配额、取消传播、复核撤销及防缓存正文篡改；覆盖RecallController多页读取、真实HTTP模型协议替身、ReAct调用和ASGI长对话。长对话用22条用户发言（1问候+21问题），归档至少30条原始消息，验证两次批量查询将全部22条用户原文带入实际回答提示，SSE活动不含正文，GET恢复不重执行。模型替身只验证链路与提示词覆盖，不作为真实LLM分类质量证据。

全量首轮673通过、8跳过，1项既有小预算ReAct测试失败：新增Schema占用空间，最新来源被裁掉。修复为更紧凑的动作说明及按角色/可用能力/最后一步构建Schema，服务端权限和类型检查仍保留；针对性20项通过。第二次全量675通过、8跳过、12警告（211.62秒）。随后补上大查询页超出检索决策预算的失败测试：仅决策副本省略messages、保留分页元数据并标记MEMORY_HISTORY_CONTENT_OMITTED，服务端及最终回答原始观测不受影响；适配器20项通过。最终全量复验记录于下方。

最终复验命令（仓库根；前端两项在frontend执行）：

~~~powershell
$env:PYTHONUTF8='1'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/history-final-03
docker compose config -q
git -c core.safecrlf=false diff --check
~~~

结果：**后端676 passed、8 skipped、12 warnings，192.60秒；前端npm test 49 passed；npm run build类型检查/Vite生产构建通过；Compose配置、diff及11份文档本地链接检查通过。** 前端保留既有大chunk提示；8项跳过为独立TEST_MYSQL_URL/TEST_REDIS_URL/TEST_MYSQL_MIGRATION_URL未配置（7）与Windows符号链接权限（1）。12项警告为非法Embedding负面测试Pydantic提示（1）与Chroma旧Embedding配置弃用提示（11）。最终功能代码之后仅补验证记录，无新增实现改动。

本轮未修改真实.env、运行现有数据库迁移、重启后端、重建容器或调用付费LLM/Embedding。无需新迁移，head仍0007。未验真实LLM动作/分类质量、浏览器点击或大规模MySQL扫描性能；字面子串查询可能扫描本人消息，受3秒上限保护，无新增全文索引。无限长会话不保证单轮全量覆盖，按分页和上下文实际范围说明。

## 2026-12-21 长对话首问定位修复

用户报告长对话询问首问却答错。只读核对本人会话的SQL原文、压缩状态和最新运行审计：search成功1条、read_source成功5条，后续一次选择降级；通过已知本人情景ID/合法分页参数与审计摘要对应，确认实际回查来源seq16/21/22/23/24，而不是首批。最终回答把这段的AI岗位问题说成全会话首问。源seq1为问候、seq3为Python归并排序问题，两者仍保留在首个active情景中。因此根因是语义相关检索没有顺序定位能力，回答又缺少首问范围核验；不能归因为原文丢失、未向量化或read_source未执行。

先更新 [方案6.5](design/three-level-memory.md#65-会话起点检索2026-12-21-首问纠错) 和PRD，再写12项失败回归。扩展MemorySearchArgs.mode=semantic（默认）/conversation_start：模型主动选起点模式时，仅由服务端当前会话定位expected_cursor=0的committed首批情景，复用source_messages的归属、有效版本/revision/profile、来源hash、消息/run状态和归档边界验证；不按向量相关性排名，无Embedding/Chroma查询，仍扣原搜索及父动作额度。首批未归档、删除/过期/损坏/新于快照时empty，不以后一批或其他会话代替。成功审计后才允许同消费者回查，无新HTTP/环境字段/迁移。

MemorySearchResult携带mode，MemorySource携带conversation_start；起点回查标记须来自同消费者的已审计起点命中，读取及每次复核再查SQL首批，不能信任缓存标记/正文。RecallRequest提供working_archived_through_seq。检索、ReAct、Planner和最终回答上下文均说明：semantic只表示相关，不证明最早；起点原文offset=0才包含批次开头，按role/seq区分第一条问候与首个实质问题，分页不当成开头，缺少依据就明确无法确认。为保持小窗口兼容，将Recall Schema的展示裁剪为无title/default的紧凑形式，服务端Pydantic约束和必需输入错误不变。

只读真实数据验证新仓储路径：命中1个起点情景、完整来源seq1–5；默认2400字节结果为2398字节，交付seq1/2/3/4，包含两条user消息seq1/3；长assistant seq4标记content_truncated，next_offset=4。本次只读核验不新增运行/审计、不重新压缩、不写SQL/向量、不调用LLM/Embedding。2026-12-21真实.env已为15/5，直接Settings()校验通过，之前触发值冲突已消除；未修改真实.env或重启服务。运行进程需加载新代码后才能使用新能力，真实LLM是否选择正确动作及最终语义质量尚待独立验收。

新增测试文件test_memory_conversation_start.py：故意令语义检索将后批排第一，验证起点仍返回1–5且无向量访问；首批删除/过期/revision/hash/内容/任务阶段损坏不返回后批；当前会话及消费者隔离、越权先于配额、SQL/审计失败无原文授权、分页/删除后复核撤销；真实HTTP模型替身选择start→read→continue；ASGI长对话实际提示词包含问候及归并排序原文，SSE活动无正文，GET恢复不重执行。12项初始失败；实现后相关59项通过，后补聊天链路1项通过。完整验证结果见本节后续记录。

首轮全量643通过、8跳过，唯一失败为既有test_tools安全活动断言的随机误报：测试在整个JSON搜索短账单ID“b-a”，本次随机工具调用UUID恰好包含“b-a”，公开事件实际没有账单数据。已改为限定事件字段白名单，并检查除随机tool_call_id外的全部载荷不含私人内容/账单ID；未改业务工具实现。随后重跑完整后端，前端npm test为48通过、npm run build类型检查/Vite通过（既有大chunk提示）。后端复验命令（仓库根）：

~~~powershell
$env:PYTHONUTF8='1'
$env:MEMORY_COMPACTION_TRIGGER_MESSAGES='15'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/start-final-2
git -c core.safecrlf=false diff --check
~~~

最终结果：**后端644 passed、8 skipped、12 warnings，180.17秒；前端48 passed；类型检查/生产构建通过；diff及7份相关文档本地链接检查通过。** 跳过为未配置TEST_MYSQL_URL（1）、TEST_REDIS_URL（2）、TEST_MYSQL_MIGRATION_URL（4）和Windows符号链接（1）；警告为既有非法Embedding测试Pydantic提示（1）及Chroma embedding配置弃用提示（11）。未重新执行独立MySQL/Redis集成、真实LLM决策/语义质量或浏览器端到端；真实SQL只读核验与模型替身链路结果分开记录。

下方2026-12-20及以前为对应历史阶段；配置与当前能力以本节和交接为准。

## 2026-12-20 Agent主动回查情景来源原文

按用户要求先补 [技术方案6.4](design/three-level-memory.md#64-情景来源原文回查2026-12-18-增量) 和 [增量开发计划](superpowers/plans/2026-12-18-memory-source-read.md)，再以失败测试推进实现。Planner及四专业Agent默认仍只见工作记忆；主动search_memory命中情景后，可再决定read_memory_source，读取该条情景绑定的5条已归档原文。只允许同消费者同父run已有成功审计的episodic命中ID/版本，不接受任意会话/消息/用户参数，不能从偏好回查原文或扫描未归档历史。

MemoryRepository.source_messages核验用户、有效状态/到期时间、版本/快照revision/embedding_profile、源会话归属、committed压缩来源ID/hash、消息和运行completed状态、归档边界；每次再次交付模型前从SQL重新读取，不信任缓存正文。删除/过期后后续请求立即失去原文。SQL只读不移动游标、不刷新工作缓存、不调用Embedding/Chroma/LLM。读取结果单独存于MemoryObservation，不生成可信Evidence/DomainOutput/InputBinding或业务授权，原业务预览/确认规则保持。

新增MemorySourceArgs、SourceMessage、MemorySourceResult和memory_read_source ReAct动作；RecallController提供continue/search/read_source三种决策，整个父run每消费者最多5次，搜索耗尽后仍可按剩余额度读取已命中来源。M2a来源读取消耗一个原有步骤，最后一步仍只能finish；每次读取由RunBudgetState原子扣一个父动作，搜索和读取均无重复扣额。单目标/M1/M2a及Planner复评复用现有父截止时间和配额。

默认按消息offset分页，每页最多5条，完整结果（含元数据）最多2400 UTF-8估算字节；单条过长时Unicode安全截取并标记content_truncated=true，不声称完整原文。next_offset为下一消息位置，极长单条剩余内容需在用户历史界面查看，不支持字符游标。预算不足先在请求副本裁剪最旧工作历史，再裁剪较早召回背景，尽量保留最新回查；系统规则、当前问题、任务状态、RAG证据和本轮工具调用/结果保持完整。新增预算失败测试复现并修复业务最终回答优先丢弃原文、M1 Planner及结构化ReAct请求被旧历史挤满的问题，超长必需内容仍返回原有结构化限制错误。

审计新增read_source，仅保存参数摘要hash、数量、状态、耗时和安全错误码；SSE/历史/run恢复仅公开安全活动。前端显示“查看历史原文”，解码拒绝原文、memory_id、检索词等额外字段；恢复GET不重新执行回查。无需新HTTP端点、表、依赖或迁移，数据库head仍0007。技术方案、PRD、API/聊天/工作台/Agent设计和交接已同步。

新增环境变量均有默认值，已列入.env.example，无需为了回查额外填写：

| 字段 | 默认值 | 约束 |
| --- | --- | --- |
| MEMORY_SOURCE_PER_CONSUMER | 2 | 1–2 |
| MEMORY_SOURCE_MAX_CALLS_PER_RUN | 4 | 1–4 |
| MEMORY_SOURCE_MAX_TOKENS | 2400 | 1024–4000，UTF-8估算字节，包含结果元数据 |
| MEMORY_SOURCE_TIMEOUT_SECONDS | 3 | 大于0、最大5秒 |

**2026-12-20历史启动阻塞（12-21已消除）：** 当时真实.env的MEMORY_COMPACTION_TRIGGER_MESSAGES=5，与Settings固定15/5校验冲突，导入app.main会失败；须改为15，BATCH_MESSAGES保持5，再让后端加载新代码。该限制沿用现有规则，本次未新增或放宽。完整测试仅在测试进程临时设置触发值15，未修改真实.env；未代为重启、迁移现有库或调用付费模型。12-21只读检查已为15/5，直接Settings校验通过。

后端验证（仓库根目录）：

~~~powershell
$env:PYTHONUTF8='1'
$env:MEMORY_COMPACTION_TRIGGER_MESSAGES='15'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/source-final
git -c core.safecrlf=false diff --check
~~~

前端在frontend目录分别运行npm test、npm run build。结果：**后端631 passed、8 skipped、12 warnings，180.20秒；前端48 passed；vue-tsc/Vite生产构建通过；diff检查通过。** 8项跳过分别为未配置TEST_MYSQL_URL（1）、TEST_REDIS_URL（2）、TEST_MYSQL_MIGRATION_URL（4）及Windows符号链接（1）。12项warning为既有非法Embedding响应测试的Pydantic序列化提示（1）及Chroma legacy embedding config弃用提示（11）；构建保留大chunk提示。

新增回归覆盖正常5条来源、参数/身份错误、消费者隔离、全局/局部配额、删除/过期/损坏来源/归档边界、超长Unicode分页与片段、数据库/审计失败、超时/取消、控制器真实HTTP替身、ReAct公开步骤、M1和专业模型预算、业务最终回答，以及ASGI聊天→提示词原文交付→SSE→历史/运行恢复。测试使用独立临时SQL库、HTTP模型替身和可替换依赖；未重新执行真实MySQL/Redis集成验收、浏览器端到端或真实LLM语义质量测评。此前2026-12-18的Chroma落库证据为当时只读核查，不作为本次真实模型回查成功证据。

以下2026-12-18及更早段落为对应阶段历史记录；配置、计数与修复结果以本节为最新状态。

2026-12-18最新状态：用户启用后，本机已有3批成功压缩、3条有效情景存入SQL及私人Chroma，管理GET可见；此前pending/提取失败是下面对应阶段的历史快照。此次核查修复长历史检索决策预算、错误分类、写后正文核验和当前输入边界，完整实测及验证见 [专项核查](audit-three-level-memory-2026-12-18.md)。真实模型主动召回尚无本机成功证据。

## 2026-12-18 本机开发库迁移

用户授权后，本机开发库已从0006_agent_steps迁移到 **0007_three_level_memory (head)**；alembic current与heads均返回该版本。迁移前无pending/running聊天任务，先执行mysqldump一致性整库备份（含存储程序、事件、触发器），再执行项目Alembic upgrade head。没有修改真实.env、重启服务、批量回填历史或调用付费模型。下方2026-12-17“开发库仍0006/未升级”描述编码阶段历史。

备份目录：.data/migrations/20261218-001530-before-0007/，database.sql为141907字节，SHA256：2b551c35051d763f363f1df5b946c8684bffbcc2faf37acb73f23648c1eda452。manifest.json保存迁移前后原字段行数/hash、备份完成标记/hash及.env前后hash；备份完整性已检查，未执行整库恢复演练。该目录受Git忽略，不包含可提交的密钥材料。

核对结果：15张原业务数据表的行数和原字段数据hash均未变，alembic_version按迁移更新；新建5张记忆表，均为空；原会话memory_policy=legacy_v1、working_archived_through_seq=0。真实.env前后hash一致。迁移只改结构，不生成摘要/画像。

当前LLM与Embedding配置齐全，临时以THREE_LEVEL_MEMORY_ENABLED=true加载Settings的校验通过，现有300秒超时/330秒租约可沿用。用户在.env加入THREE_LEVEL_MEMORY_ENABLED=true并重启后端即可启用；私人目录默认.data/memory/chroma，其余15/5、超时、条数、保留期均可沿用默认值，不需要修改旧MEMORY_SUMMARY_*触发配置。

迁移当时只读检查8000端口的OpenAPI尚无/api/v1/memories路由，直接GET返回404，说明当时进程尚未加载新增记忆路由；此为迁移时历史状态。本轮未代替用户重启，最新配置/问题见下节。

启用后在工作台右侧“我的长期记忆”展开列表。传入当前会话时，列表显示该会话的“较早经历”情景摘要，以及跨会话共享的用户画像“偏好”；切换会话会重新加载情景摘要并清理旧会话的选中项。点击“较早经历”看完整情景摘要，点击“偏好”看自动总结值、来源时间/对话；偏好支持编辑，两类都支持删除。窗口宽度不超过1200px时现有布局隐藏右侧栏，可放宽窗口或用API查看：GET /api/v1/memories?conversation_id=<CONVERSATION_ID>、?kind=episodic、?kind=preference及/{memory_id}。接口按当前服务端用户隔离，GET不调用模型；初始列表为空正常，继续聊天达到归档条件后才产生记录。

## 2026-12-18 多轮校园服务上下文修复

用户反馈几轮后出现“校园服务查询上下文过长”。本机只读检查：THREE_LEVEL_MEMORY_ENABLED=true，CHAT_INPUT_TOKEN_BUDGET实际生效8192；最近两次run错误均为AGENT_CONTEXT_LIMIT。六工具Schema序列化3221字节，系统规则1138字节，最小工具请求已占约4458字节。MemoryService只按文本计数裁剪，而AgentService随后增加工具Schema、日期/范围、调用参数/结果，超限直接报错，导致正常多轮无法继续。

同会话three_level_v1的SQL归档边界仍为0，共18条completed消息、15048字节正文。压缩任务已经触发，phase=pending、attempt_count=2、error_code=MEMORY_EXTRACTION_INVALID；这说明提取校验未通过，并非15/5阈值未触发。记录不能进一步区分结构化解析、结束原因、摘要长度或来源校验；此阶段未保存/打印原始提示词和私人正文，未调用真实模型复现或修改记忆校验规则。真实失败原因仍待定位，原文未丢失；后续追查见下节，不能预先归因为供应商质量问题。

先更新设计，再写失败测试，观察5项原始预算场景失败后实现。AgentService按每次实际完整JSON组装请求：先去掉可选召回背景，再裁剪最旧历史；three_level_v1按单条、legacy按问答对；系统规则、当前问题、任务范围、本轮所有工具调用和结果完整保留。工具决策不接收私人召回，最终回答刷新权限/版本后再次核算；用户本轮文本即使与内部背景前缀相同也不能误删。只修改请求副本，不改SQL原文、冻结快照、Redis缓存和压缩边界；必需部分过大仍报原结构化错误，已保存预览不重试。

新增10项回归含实际HTTP模型适配器→工具→SSE→SQL集成：预置18条较长工作历史且压缩失败，继续查询可完成，完整SQL历史仍保留；包含真实工具定义、结果增长、任务范围、旧问答配对/新单条裁剪、最终召回JSON转义开销、当前输入保护和已保存预览。验证命令：

~~~powershell
$env:PYTHONUTF8='1'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/agent-context-final
git -c core.safecrlf=false diff --check
~~~

frontend目录分别运行npm test与npm run build。结果：后端 **573 passed、8 skipped、8 warnings，155.95秒**；前端 **46 passed**；vue-tsc/Vite构建通过，保留既有大chunk提示；diff检查通过。8项跳过是未设置测试MySQL/Redis连接及Windows符号链接限制，8项warning为既有非法Embedding测试序列化和Chroma弃用提示。本次仅只读查询现有MySQL，测试在独立C盘临时库运行，没有重跑真实MySQL/Redis迁移、修改真实.env、重启服务或调用付费模型。源码修复需由运行后端加载后生效。

## 2026-12-18 摘要提取约束与诊断修正

用户追问摘要提取失败原因，只读复核旧任务仍为pending、attempt_count=2、draft未保存；两次耗时6672/3953毫秒，统一MEMORY_EXTRACTION_INVALID。没有持久化原始响应，不能还原究竟是JSON/Schema、finish_reason、摘要长度或source IDs。

确认一处代码缺陷：CompactionDraft.summary Schema允许4000字符，但MemoryCompactionService按Utf8TokenCounter限制512字节；提示词未提供该字节限制。离线用180个汉字得到540字节，Schema通过而服务拒绝；这是可复现的失败路径，不等于证明旧任务正是因此失败。

修正MemoryExtractionModel发给模型的动态summary字符上限与UTF-8字节说明，默认建议128个中文字符以内，source_message_ids约束为本批5个完整ID，preferences仍允许为空。服务层继续严格复核真实字节数、来源和非空摘要，无截断/放松校验/额外模型重试。共享JSON/LLM边界只增加固定reason分类，记忆适配器映射为具体安全错误码；摘要/来源校验也分别记录。旧API主体字段保持，错误details只可能包含固定reason，不包含模型输出、字段值、Pydantic错误正文或SDK异常。既有error_code列可保存新码，无迁移。

新增测试覆盖非默认256字节限制的完整模型请求、截断/非法结束、Markdown围栏/重复JSON键、Schema、完整响应上限、传输输入预算，以及摘要超长/来源不匹配/适配器Schema错误时SQL和安全活动留存具体错误且原文、归档边界不变。9项初始失败确认旧缺陷，修复后定向14项通过；后补输入预算和适配器Schema错误，首轮全量584 passed。复查共享解析器发现UTF-8大小检查移出原try后，非法Unicode会泄漏UnicodeEncodeError；先补失败测试，再将其转为既有AppError与固定json_invalid原因，定向28项通过。

本次未调用真实LLM/Embedding、未手动重试任务、未修改.env、未重启服务。需要运行后端加载新代码后，下次符合条件的压缩才能获得具体失败码；旧统一错误无法反向细分。如果后续仍失败，应先依据新码定位，不应直接增加预算或忽略校验。

最终验证：仓库根运行 `D:/condaenv/campus-smart/python.exe -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/extraction-final-02`（PYTHONUTF8=1），**585 passed、8 skipped、8 warnings，149.00秒**；frontend分别npm test（**46 passed**）与npm run build（vue-tsc/Vite通过，既有大chunk提示）；git -c core.safecrlf=false diff --check通过。跳过/警告原因与前节一致，未重跑真实MySQL/Redis测试或新迁移。

## 交付范围

- 工作记忆按单条completed的user/assistant消息计数，达到或超过15条创建任务，严格取最早5条。16条归档后剩11条，首条assistant合法。SQL原始聊天保留，工作读取使用独立游标，不再注入旧摘要。
- 同次LLM结构化提取情景和可选偏好。空列表有效；规范化后相同key/value不新增偏好记录、版本或Embedding。候选须有本批用户来源、白名单值域和置信度，manual优先explicit优先inferred；同级较新来源获胜。
- pending→extracted→indexed→committed状态和固定记录ID使失败可恢复。向量写入核验、最终SQL事务成功后才推进工作边界；外部失败不撤销completed回答。每个聊天请求最多一批，积压下一批仍持久化。
- Planner、四专业Agent及显式chat/knowledge/tools、auto单目标、M1、M2a均接入主动召回。初始只传工作原文；RecallController由模型选择continue/search，ReAct支持memory_search。消费者独立观察；无搜索分支零Embedding/向量查询。搜索每消费者2次、整轮8次，并计入父动作/模型/时间预算。
- SQL负责归属、有效状态、版本、hash、Embedding profile及快照revision复核；私人Chroma目录/集合与公共RAG隔离。后续交付模型前重新SQL取正文，删除、更正或过期优先于旧命中。私人背景不进入可信业务输出、证据或参数绑定；业务仍实时查询、先预览、独立HTTP明确确认。
- 本人长期记忆列表/详情、偏好更正和删除，带版本和UUID幂等键。索引未就绪时旧偏好继续有效；删除先SQL失效，维护命令再清理向量。前端折叠面板、错误显示、安全活动SSE/GET恢复均已实现，自动提取无确认弹窗。
- 新增0007迁移、Redis v2缓存、维护CLI、配置样例和Compose独立memory_data卷；保留legacy策略与metadata v1–v4。

## 实际代码接口

| 入口 | 责任 |
| --- | --- |
| backend/app/repositories/memory.py | 来源固定、领取/租约、SQL阶段、画像冲突、幂等、权限复核、审计与清理队列 |
| backend/app/services/memory_compaction.py | process_one(context,reserve_final=False)，有界处理一批；回答前保留最终输出时间和模型额度 |
| backend/app/adapters/memory_extraction.py | extract(messages,source_ids,existing_preferences)，允许空偏好并比较当前画像 |
| backend/app/adapters/private_memory.py | PrivateMemoryVectorStore，封装私人Chroma；upsert/query/verify/delete |
| backend/app/services/memory_search.py | MemorySearchService与RecallController.recall；运行内observations交付前重新SQL取正文 |
| backend/app/services/memory_management.py、api/memories.py | 管理读写、版本/幂等约束；身份来自服务端 |
| backend/app/cli/memory.py | process-compactions、repair-index、expire；有界显式维护，无常驻队列 |
| frontend/src/components/MemoryPanel.vue、MemoryActivity.vue | 折叠管理、安全活动；状态逻辑在services/memory.ts |

管理端点为GET /api/v1/memories（kind、page>=1、page_size=1–100）、GET /api/v1/memories/{memory_id}、PATCH /api/v1/memories/preferences/{preference_key}及DELETE /api/v1/memories/{memory_id}。PATCH正文value/expected_version，DELETE正文expected_version；二者带UUID Idempotency-Key。参数400、越权/不存在404、版本/幂等冲突409、依赖失败503。记忆开关关闭时管理端点返回MEMORY_DISABLED。memory_status与消息/run的memory_activity仅含状态、数量、耗时和安全错误，不含query或命中正文。

实现整理：RecallController与搜索服务放在同一memory_search.py，管理路由实际为memories.py；不另建memory_recall服务文件或ChromaPrivateMemoryStore类。公共RAG改写继续只用工作历史；私人召回只提供当前消费者的回答背景。没有query结果缓存；运行内已召回对象可暂存，但交付时忽略其正文并重新SQL读取。计划中的额外文件名/示意接口以此表为准。

## 测试证据与修复

新行为按失败测试→实现→定向通过推进，测试使用独立SQLite/Alembic、ASGI SSE、真实SDK的HTTP MockTransport、可注入提取/召回/Embedding/向量替身。没有付费供应商调用。

| 方案场景 | 本轮证据 |
| --- | --- |
| 14/15/16边界、空偏好、身份额外字段、规范化 | test_memory_policy.py |
| 固定最早5条、双领取、越权、迁移保留legacy、结构重入/冲突 | test_memory_repository.py |
| 索引前不归档、Embedding失败后复用草稿、16→11、相同偏好仅1版本/1次向量化、40条积压逐批推进、回答预算预留 | test_memory_compaction.py |
| 新快照无旧摘要、奇数首条assistant、当前问题一次、v2边界/版本拒绝 | test_working_memory_v2.py |
| 私人过滤/维度校验、模型continue零索引访问、搜索额度和越权前置 | test_private_memory.py、test_memory_search.py |
| typed memory_search、仅私人observation、公开步骤无正文、不能变DomainOutput | test_memory_actions.py |
| 手动更正去重/幂等、外部失败保留旧版、删除/越权、过期先失效、清理正文/草稿不删聊天 | test_memory_management.py、test_memory_maintenance.py |
| 真实SDK结构化提取/continue及父模型计数 | test_memory_adapters.py |
| SSE压缩→跨会话主动召回→自动偏好→删除后旧向量不可见、GET零执行、管理400/404/409/503 | test_three_level_memory_integration.py |
| UI加载/编辑失败重试复用key、删除、活动拒绝正文、SSE去重与GET恢复、组件实际编译渲染 | frontend/tests/memory.test.ts、component-render.test.ts |

SQLite通过后，真实MySQL测试发现REPEATABLE READ下先做普通读取会固定旧快照，并发首次画像更正可能双成功。最初两组测试均失败；修复为用户状态安全创建后加锁刷新，画像/版本查询使用锁定当前读，最终更正复核前驱记录；冲突候选持久化blocked并清理。修复后正常迁移与部分DDL重入两组均通过。该修复不能仅凭SQLite通过证明正确。

最后补充预算测试先因缺少reserve_final参数失败，实现后通过。长积压与清理草稿测试同时补齐。真实Chroma补测发现首次集合不存在被当作依赖失败；先观察失败，再仅对NotFoundError返回空候选，其他错误仍结构化降级，定向实测通过。Windows D盘SQLite频繁提交明显慢于C盘，会触发与业务无关的超时；最终全量统一使用C盘独立临时目录，未放宽产品超时。

## 最终验证

在仓库根目录执行：

~~~powershell
$env:PYTHONUTF8='1'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/full-final-03
docker compose config -q
git -c core.safecrlf=false diff --check
~~~

在frontend目录分别执行npm test、npm run build。结果：

| 检查 | 实际结果 |
| --- | --- |
| 后端全量 | **563 passed、8 skipped、8 warnings，153.41秒** |
| 前端测试 | **46 passed，0 skipped** |
| vue-tsc与Vite生产构建 | 通过；保留既有大chunk提示 |
| Compose配置 | config -q通过；未构建新镜像/启动栈 |
| 独立真实MySQL记忆 | **2 passed，257.13秒**；正常/部分DDL重入、压缩、并发首次手动更正、downgrade/upgrade |
| 独立真实MySQL既有迁移 | **2 passed**，与下方Redis/Chroma共4项通过 |
| 真实Redis v2 | **1 passed**；奇数消息、游标、版本、TTL/CAS |
| 真实持久化Chroma | **1 passed**；documents、owner过滤、错误owner删除无效、正确删除 |

独立真实依赖通过安全配置读取注入TEST_MYSQL_MIGRATION_URL/TEST_REDIS_URL，连接信息未打印。MySQL使用随机campus_memory_*_test/campus_migration_*_test临时库，finally删除；结束后只读核对残留临时schema数量为0，没有向现有开发schema写测试数据。首次旧实现组合运行结果2 failed/4 passed（452.20秒），随后修复记忆并单独重跑为2 passed；不能把最初失败隐去或说组合首跑全通过。

全量8项跳过：旧TEST_MYSQL_URL与TEST_REDIS_URL各1项；新Redis1项、记忆MySQL参数化2项、迁移MySQL参数化2项；Windows主机不支持符号链接1项。后五项真实依赖另行执行通过；旧通用外部集成2项本轮未另行运行。8条warnings为既有非法Embedding响应序列化和Chroma配置弃用提示，不影响结果。

## 启用与维护

**历史阶段记录（2026-12-18）：代码和本机开发库均为 0007_three_level_memory。** 当前源码已增加 0008_profile_memory，现有库仍需按部署文档备份并迁移；下列步骤保留为通用维护流程。

1. 为目标库做备份及manifest/恢复检查，暂停该库写入；核对连接目标和alembic current。
2. 从仓库根运行下列迁移，成功后核对current为当前源码head（0008_profile_memory）；容器按运行手册使用新构建镜像执行，不能用旧镜像跑新迁移。
3. 配置LLM_*和EMBEDDING_*，THREE_LEVEL_MEMORY_ENABLED=true；私人MEMORY_CHROMA_PERSIST_DIR与公共CHROMA_PERSIST_DIR不同。记忆独立于RAG_ENABLED，不要求同时开启公共资料检索。
4. 启动本版后端/前端，新接受聊天POST时切换会话；GET不切换、不压缩、不回填。旧长会话每请求一批，积压可显式维护。关闭开关暂停搜索/压缩，不回退新模式游标、不恢复旧摘要；保留历史结构并完成0008_profile_memory迁移和兼容代码。不要直接降级有真实记忆数据的库。

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini current
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini upgrade head
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini current
~~~

维护CLI在backend工作目录运行；--limit默认10、范围1–100。dry-run只读、零模型/Embedding/索引；process-compactions实际处理会调用模型，repair-index缺索引时调用Embedding。--reset-blocked只允许显式指定用户/会话。每次扫描每个会话最多一批，重复运行逐步消化；没有后台自动队列。

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory process-compactions --limit 10 --dry-run
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory process-compactions --limit 10 --user-id <USER_ID> --conversation-id <CONVERSATION_ID>
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory repair-index --limit 10 --dry-run
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory expire --limit 10 --dry-run
~~~

删除/过期先SQL失效，再由非dry-run维护清理索引和长期记录正文/值/来源ID、已提交压缩任务草稿，原始聊天不删除。模型费用和原始聊天留存策略不因删除一条长期记录自动改变。

## 已知限制与未验收项

- 未调用真实LLM/Embedding供应商做语义质量抽样；摘要忠实度、偏好准确率、检索相关性及0.50距离/0.80置信度门槛尚未校准。当前是功能和依赖验证。
- 没有本轮浏览器点击端到端、进程强杀重启、全阶段故障/全部角色组合的真实供应商矩阵或新Docker镜像交付验收。继承回归覆盖部分成功、业务确认、预算与恢复，但不把它们说成新增记忆的完整实机矩阵。
- 固定5条过长会blocked，不能偷偷缩小批次；改预算/模型后由显式维护恢复。维护每请求一批，可能暂时超过15条；上下文仍受近期窗口和token预算裁剪。
- 已发送给供应商的上下文无法撤回；删除后的后续请求重新复核。自动偏好只在达到压缩条件时跨会话可用。
- 结构化提取/召回与Embedding尚无完整费用统计；最终回答usage不代表整轮费用。任务步骤和安全活动是两个视图，可能各展示一次搜索状态。
- 无正式认证；当前开发演示身份不适合公开部署。后台队列、自动全量历史回填、动态Skill和M2b均不在此记忆增量；MCP 已在后续增量实现，当前限制见 MCP 实施记录。

## 2026-12-22 会话范围优先策略

用户要求检索记忆时优先当前会话，只有用户明确要求其它会话内容时才扩大范围。新增 `backend/app/services/memory_scope.py` 作为服务端范围授权边界：`current_conversation` 默认保持不变；模型即使提交 `all_conversations`，若当前用户消息没有明确提到其它/历史/全部会话（或英文等价表达），服务端也会强制降级到当前会话，并返回 `SCOPE_FORCED_CURRENT` 提示。该校正同时覆盖统一 `retrieve_memory`、兼容 `search_memory` 和 `query_chat_history`。

统一检索的语义分支和旧语义搜索在可用时把 `source_conversation_id` 作为向量过滤条件，并始终在 SQL 侧再次核验；旧索引缺少该元数据时仍以 SQL 过滤为最终权威，不会用其它会话结果替代当前会话。私人向量索引元数据新增来源会话字段，旧记录会在维护/重建时被重新核验。新增回归覆盖无明确意图强制当前、明确其它会话允许跨会话、旧适配器兼容与全套统一检索。

## 2026-12-22 右侧长期记忆面板会话隔离

右侧面板之前调用无会话范围的 `GET /memories`，因此所有会话的情景摘要会与用户画像一起显示，切换会话也不会变化。现已增加可选 `conversation_id` 查询参数：带会话时，仓储先校验会话属于当前用户，再返回该会话的情景摘要和全局偏好画像；不带会话时前端只请求偏好画像。`WorkbenchView` 将当前 `conversationId` 传给面板，面板切换时重新加载第一页并清理旧详情。
