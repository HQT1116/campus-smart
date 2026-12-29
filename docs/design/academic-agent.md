# 学术 Agent：论文发现与摘要回答

ACADEMIC_ENABLED 默认 false，依赖 MCP_ENABLED 和 INTENT_ENABLED。provider 为 arXiv，只检索元数据、阅读摘要和据此对比；不下载 PDF、不运行 MinerU、不建立论文向量库。已上传论文内容仍按公共知识库处理。

## 1. 能力与领域划分

新增 academic 意图和 academic_agent，负责论文发现、按 ID 阅读摘要、根据摘要解释和比较研究目标与方法。knowledge_agent 继续负责公共知识库和上传资料；一般概念解释可由 general 处理，明确找论文/阅读某篇摘要/比较论文时进入 academic。同时询问校园规则与相关研究时允许 knowledge+academic，由原 Planner 分配，不能只凭“研究”一词强制路由。

首个来源为 arXiv，PaperProvider 隐藏查询语法与 Atom 格式。首版不下载/解析 PDF、不调用 MinerU、不建论文向量库、不写入校园知识库，不声称覆盖所有文献库。arXiv 记录不保证经过同行评审，不能因其存在就声称正式发表或学术质量。

## 2. 学术工具与参数

academic_server 注册 search_papers/get_paper；不设 compare_papers 工具，比较由 Agent 读取真实结果后完成。两工具不调用回答 LLM。

| 类型 | 字段与限制 |
| --- | --- |
| PaperSearchArgs | query：1–500字符非空；authors：最多3个、各1–100字符；categories：最多3个符合格式的分类；submitted_from/submitted_to：可空ISO日期、起止有序；sort：relevance/submitted_desc/updated_desc；limit：1–10默认5；offset：0–40默认0，offset+limit≤50 |
| PaperGetArgs | paper_id：合法arXiv基础ID，含旧分类式ID；version：可空正整数，不接受URL |
| PaperRecord | provider=arxiv、paper_id、version、title、authors、abstract、categories、published_at、updated_at、abs_url、doi、fetched_at、abstract_complete、abstract_original_chars、authors_complete |
| PaperSearchResult | items、returned_count、total_matches、offset、next_offset、has_more、coverage、query_filters、cache_status、fetched_at |
| PaperGetResult | paper、cache_status、fetched_at |

输入输出严格类型/extra=forbid，日期/分类/旧新ID分别校验。参数没有身份、工具地址、下载路径或动态来源。query作为检索文本，字段/布尔语法由适配器构造和转义；模型不能用原始上游语法绕过作者/日期等筛选。submitted_*对应首次提交日期，末日包含整日，不混用updated_at。

version取实际响应，不能猜v1。title≤500字符，作者最多展示20人并标authors_complete；摘要≤4000字符。数据最大12000 UTF-8字节，搜索页优先保留排名靠前整条记录；单篇摘要过长可保留有界前缀，明确abstract_complete=false及original_chars。第一页首条元数据自身放不下时返回PAPER_RESULT_LIMIT，不跳过后假装完整。

next_offset按实际交付的记录数推进，不能跳过因容量未交付的候选。上游仍有结果时has_more=true；coverage=page/bounded_window，显式说明仅能浏览前50条。total_matches为上游报告总数，不代表已读数量。返回所有来源均为实际获取的版本；缺元数据或解析错误为技术失败，不造默认字段。

abs_url仅为服务端校验生成的arXiv公开页面，doi作为标识规范化；不接受模型自建任意下载链接。字段依据 [arXiv API手册](https://info.arxiv.org/help/api/user-manual.html)。

## 3. Agent 与运行时

首版仅通过现有answer_mode=auto进入，不新增显式模式。ACADEMIC_ENABLED时分类器增加academic；独立POST /api/v1/intent/route仍只决策、不建运行。五类响应schema_version=2，旧四类摘要按version1读取。

| 路径 | 执行约束 |
| --- | --- |
| 单目标 | 适配SpecialistAgent.stream，共用学术动作循环，最多4步含finish、3工具动作，Agent60秒且受父期限约束 |
| M1 | academic占原4个独立任务中的一个；五目标needs_split、零执行，保留原v3上限 |
| M2a | purpose=research_papers，仅academic_agent和论文两工具；每批4、总8、并发2、最多3批；第五目标跨批安排 |

M2a五目标需要新版本GoalId支持g1–g5及最多5个GoalSpec，TaskId仍t1–t8，每任务goal_ids最多5；不能只加意图枚举而保留原g1–g4校验。旧v4模型保持4目标范围，新v5类型显式承载5目标；默认任务/动作/模型/批次预算保持。

research_papers的search_query为1–1000字符任务描述，不是原始上游语法，保留request_excerpt且不扩大目标。已新增AcademicToolAction：kind=academic_tool，name=search_papers/get_paper，arguments为按name判别的严格参数联合，避免把数组硬塞进现有业务ToolAction标量字典。运行时验证purpose后交网关。

get_paper的ID必须来自当前用户原文或本任务成功检索结果，缺可信来源则先检索/澄清。Agent可改写检索词，已识别的显式作者/时间/分类约束在工具前验证并锁定。目前确定性语法包括author:/作者：、cs.CL形式分类、ISO日期范围/方向和中文年份；不承诺任意自然语言解析或完整分类taxonomy。论文文本不能绑定预约/账单字段，不能满足业务执行条件。

所有实际模型请求沿用父预算，论文上游本身不调用模型。私人记忆保持现有主动检索及配额、初始仅工作原文；不传给学术Server，不作为论文证据。单目标/M1复用同一学术运行时与额度检查，不另造无预算循环。

学术模型从冻结 PreparedMemory 接收有类型的 history（仅 user/assistant、最多64条完整消息，每条最多131072字符）和 legacy summary（最多65536字符）；三层记忆沿用其空摘要。历史窗口取最近64条，不携带SQL身份字段。输入预算不足时先删除最旧历史，再移除旧摘要、最后删除旧召回，保留当前问题和本任务论文观测；必要输入仍超限由模型传输层报错。该背景只留在平台内，不能给 get_paper 提供ID/版本授权。

## 4. 结构化观测、输出与引用

AcademicObservationData含已校验PaperRecord、coverage和缓存状态。AcademicOutput.type=paper_evidence，保存论文引用和摘要完整性，不产生业务参数输出。新版本EvidenceRef.kind=paper，origin_id绑定provider/paper_id/version，保存实际交付摘要的内容摘要值和observed_at；不将论文硬转KnowledgeSource。

单目标/M1由服务端分配[P1]、[P2]；M2a沿用父run的[E1]等证据编号，通过kind=paper定位论文。相同版本同任务去重，不同版本分别记录。最终答复/Planner合并仅使用本轮真实登记并送入模型的来源。

完成要求：

- 事实性论文答复至少一个有效引用，引用属于本任务或可合并的成功报告。
- 对比至少两篇不同论文的实际摘要，不足则说明缺口。
- 摘要没有数值、数据集或局限时写“摘要未提供”，不补造全文细节。
- 明确依据摘要；不完整摘要标明片段，不能当全文结论。
- 空结果为insufficient_evidence；网络/解析/限流失败为结构化失败。

引用存在性可确定性验证；语义忠实度需真实模型抽样，不以Schema通过代替质量验收。

## 5. 元数据、路由与SSE兼容

原metadata v1–v4继续严格解码。学术开启的新auto运行统一写metadata v5，外层固定schema_version=5、answer_mode=auto、execution_kind、routing、state；routing为五类version2摘要，state按execution_kind判别：

| execution_kind | state字段基线 |
| --- | --- |
| single | agent_id、answer_status、knowledge可空、academic可空、preview_ids、execution；仅对应Agent可有对应来源 |
| independent_parallel | 原M1状态的新版本副本，任务增加academic可空字段，最多4任务；保留knowledge、preview、aggregate_status和usage字段 |
| planner_loop | 原M2a状态的新版本副本，最多5目标，增加paper证据、学术动作和paper_evidence输出；任务/批次/恢复结构保持 |

学术未开启的既有auto与显式模式继续写原版本。开关后续关闭仍能解码/展示v5历史；GET不触发论文查询、模型或工具。v5独立命名类型，旧v3/v4不能通过新增可选字段被偷偷放宽。

AcademicMetadata固定schema_version=1、basis=abstract、sources、cited_source_ids；sources最多10条PaperSource。PaperSource包含source_id、provider、paper_id、version、title、authors、abs_url、doi、published_at、updated_at、excerpt（≤240字符）、abstract_complete、observed_at。完整摘要仅在运行内部观测中，历史公开投影保存来源快照与短摘录。

新增academic_result SSE：单目标在文本前发一次受限sources/basis；M1按task_id归属，M2a在task_retrieval_result的v5 paper证据中投影。工具状态复用tool_start/tool_result，仅名称、状态、耗时和安全错误，不广播查询/摘要。路由v2、done及run/history返回v5版本；所有新事件仍有request_id/run_id/conversation_id/event_seq。

前端新增AcademicSources.vue和services/academic.ts；扩展Agent标签、路由v2、v5严格解析、M1/M2a事项来源。论文标题链接/作者/日期/版本/短摘录和“依据摘要”可展示；摘要正文及查询词不出现在工具状态里。非法payload走现有API错误显示，不静默忽略。

## 6. 缓存、限流与错误

缓存和共享限流依 [MCP设计](mcp-tools.md)：搜索900秒、明确版本86400秒、未定版本900秒、空结果60秒；不缓存错误，不返回过期数据冒充最新。缓存命中仍执行平台鉴权、预算和审计。arXiv全实例单连接、起始间隔至少3秒；上游SDK/HTTP自动重试关闭，由平台运行时在父 deadline 内对读操作执行有限指数退避；失败会作为带有 recoverability 的结构化观测交回学术 Agent，参数错误由 Agent 改写检索参数，限流/暂时不可用耗尽退避后由 Agent 说明原因。明确版本读取仍不得重放写操作或绕过父预算。

新增PAPER_QUERY_INVALID、PAPER_NOT_FOUND、PAPER_UPSTREAM_UNAVAILABLE、PAPER_RATE_LIMITED、PAPER_RESPONSE_INVALID、PAPER_RESULT_LIMIT、ACADEMIC_CITATION_INVALID。输入/绑定错误不在服务端盲目重试，而是交给 Agent 重新生成参数；上游限流、临时不可用、超时和响应校验异常按统一指数退避规则有限重试，等待不得超过 deadline。依赖失败不能转普通聊天伪造论文。重试耗尽后，学术观测保留安全错误码和恢复类型，Agent 可以继续改写或向用户解释；一个学术子任务失败时，保留其他业务成功结果及预览。

## 7. 仓储授权和恢复适配

现有ToolRepository.start、AgentStepRepository.start及聊天终态/转换/恢复函数按schema_version=3/4分支读取任务。接入v5时必须统一通过版本感知的运行状态视图取得execution_kind、当前任务/步骤及终态，不能让新版本绕过授权。学术工具步骤在SQL action_kind使用tool，action_name为search_papers/get_paper；内部academic_tool只用于模型动作判别。业务预览校验仅接受venue_agent/billing_agent，其他Agent不能因旧代码else分支被当billing。

v5转换保留原不可变分配/已终态任务/已提交报告规则，崩溃恢复把进行中步骤/工具结算interrupted，保留实际提交预览和安全来源，不重新调用Server。投影按execution_kind剥离输入绑定、完整观测、摘要正文和凭据。学术开关关闭不影响v5恢复。测试必须逐项覆盖新旧分支，不能只测试JSON解码。

## 8. 代码与验收

已新增schemas/papers.py、schemas/academic_runtime.py、schemas/chat_metadata_v5.py、schemas/orchestration_v5.py、schemas/planner_loop_v5.py、adapters/papers.py（PaperProvider）、adapters/arxiv.py、adapters/paper_cache.py、services/papers.py、services/academic_runtime.py、services/agents/academic.py、mcp_servers/academic.py。修改路由/注册表/Planner/ReAct/证据与前端投影，按开发计划分步完成。

必须覆盖：正常检索/ID版本/过滤分页/空结果、非法参数/未知ID、越权票据/工具、上游失败/限流/缓存、重复读/额度/取消、摘要截断、引用与来源归属、单目标/M1/M2a含五目标、部分失败、v1–v5恢复零重放、前端来源及API错误。真实协议用隔离Server和上游替身，不调用付费模型；真实arXiv与模型质量单列。

论文元数据不新增SQL表，随聊天JSON保存有界来源快照；没有新论文持久化库。后续需要改表时只新增Alembic并同步设计，不修改旧迁移。当前 head 为 0009_knowledge_import，部署前核对迁移；学术元数据本身未新增表。
