# 统一记忆检索工具设计

状态：2026-12-21代码已实现；本方案先于代码编写，实际验证及限制见 [实施记录](../implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)。取代模型侧多个搜索入口，保留旧接口解析兼容。本设计沿用三级记忆15/5压缩和主动召回，不自动注入长期内容。

2026-12-21用户决定保持当前实现，结束本阶段并在新会话推进MCP工具。本方案所列功能完成不代表通用检索质量/性能达标；改进项保留在下方“已知限制”，不作为MCP开发前置任务。本次交接对照见 [核查记录](../audit-memory-handoff-2026-12-21.md)。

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

- 原文无独立向量索引；摘要省略的细节可能无法通过语义召回。情景来源展开保留批次内顺序，没有逐条原文相关性重排。偏好按 [画像聚合设计](profile-memory-cadence.md) 每五批摘要提取，支持开放类别和受限短值；跨会话来源画像为全局记录，仅all_conversations可见。
- 关键词使用SQL字面子串，未加入中文全文索引/BM25或重排。向量候选按用户/profile/kind及可用的source_conversation_id前置过滤，时间等仍在候选取回后SQL过滤；旧索引没有来源会话元数据时仍由SQL最终过滤，12候选上限可能导致漏召回；长期记录按单个source_time过滤，不按来源经历时间跨度。
- 相关性模式的翻页只遍历当前有界候选。游标只在同父run和消费者内有效，不提供跨运行续查。返回字段投影约束交付内容，不代表数据库只读取所选列。
- 超长单消息只返回前缀片段，分页进入下一消息，无消息内部续读、命中位置片段或相邻上下文扩展；可能未展示位于消息后部的关键词。完整性提示避免将片段称为全文，不能补足缺失阅读能力。
- 全量汇总仍依赖模型实际保留的连续完整页面；默认每消费者4次且ReAct默认4步含finish，没有跨页中间归纳/持久聚合。超范围允许说明部分结果，不保证任意长历史全量分析。
- 语义与关键词分支当前串行；来源按情景读取，多页及交付前复核可能重复计数/查询。没有规模性能基准、召回率/排序质量及真实模型选参/时间理解验收，0.50阈值未校准。

这些是当前实现边界和候选后续工作，用户已选择暂不扩展，不应在MCP会话自动实施。

## 开发与验收

先本设计/PRD，再逐项失败测试：输入模式约束/时间点/字段白名单；SQL三种模式精确计数及权限/稳定分页；向量+关键词RRF去重、硬过滤、来源展开、候选上限及降级；配额/游标绑定/投影/预算/失败/复核；结构化模型生成参数→统一服务→实际回答、ReAct、SSE恢复。测试同时明确不访问非选检索依赖、不新增来源回填。最后完整后端、前端测试/构建、Compose配置与文档核查。
