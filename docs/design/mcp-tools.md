# MCP 网关、四领域 Server 与知识库管理代理

四领域与工具网关已实现，MCP_ENABLED 默认 false。平台内 ToolGateway 管准入、预算、审计，领域 Server 最终授权；使用官方 mcp==1.30.0 Streamable HTTP。静态注册表共十项工具：场馆4、账单2、知识2、论文2。私人记忆仍为平台内部能力。

源码启动、服务凭据、重启及容器边界见 [运行手册](../deployment.md)。代码入口 tool_registry/tool_gateway/mcp_client/mcp_context 和 mcp_servers/；学术结果另见 [学术契约](academic-agent.md)。

## 2. 拓扑与资源所有权

```mermaid
flowchart TD
    UI[Vue 工作台] --> API[FastAPI 聊天服务]
    API --> AG[Planner 与五专业 Agent]
    AG --> GW[ToolGateway]
    GW --> CM[MCP Client 连接管理]
    CM --> V[venue_server]
    CM --> B[billing_server]
    CM --> K[knowledge_server]
    CM --> P[academic_server]
    V --> VS[场馆查询与预约预览服务]
    B --> BS[账单查询与账单预览服务]
    K --> RAG[RagService、导入与公共索引]
    API -->|受保护的管理上传| K
    P --> PS[论文服务与 arXiv 适配器]
    UI --> CONFIRM[原有 HTTP 明确确认]
    CONFIRM --> WF[BusinessWorkflowService]
```

| 进程 | 领域职责 | 资源所有权 |
| --- | --- | --- |
| FastAPI | 聊天、路由、Planner、Agent、网关、HTTP 表单/确认 | 聊天模型、私人记忆、平台审计、Client 生命周期 |
| venue_server | 场馆工具与预约预览 | 自己的轻量 SQL 连接池，复用场馆/工作流服务 |
| billing_server | 账单工具与账单预览 | 自己的轻量 SQL 连接池，复用账单/工作流服务 |
| knowledge_server | 公共资料导入、发布、检索和来源读取 | 公共 MySQL 知识表、Chroma、Embedding、BM25、重排实例及 RAG 仓储 |
| academic_server | 论文检索与摘要 | 上游 HTTP 连接、论文缓存、共享上游限流 |

四个 Server 不调用 create_app，不导入会在模块底部构造 FastAPI 的 main.py；各自用无副作用的工厂装配最少依赖。共用 MySQL 不表示可以任意跨域读写；领域方法和 SQL 归属检查继续限制访问。暂不拆数据库、不复制业务表、不引入全套 Compose 前置依赖。

MCP 关闭时原进程内路径保持；启用后，所有公共在线检索均走 knowledge_server，包括显式 knowledge、单目标、M1 和 M2a。后端不得同时初始化同目录公共 Chroma/本地重排实例；公共 chunk 原文接口通过受控内部读取接口访问 knowledge_server，HTTP 路径和权限语义保持。私人 Chroma 仍由记忆模块管理，目录独立。MCP 模式下工作台上传已经通过平台的受保护内部导入接口交给 knowledge_server；`KNOWLEDGE_UPLOAD_UNAVAILABLE` 只表示导入服务未启动或不可用。knowledge_server 是公共索引的唯一写入者和检索者，平台只做代理、鉴权和状态投影。

### 2.1 知识库导入与检索的统一边界

文档解析、切片、Embedding、SQL 版本发布和 Chroma 写入必须在 knowledge_server 内完成。平台 FastAPI 保留浏览器可访问的 `POST /api/v1/knowledge/documents/upload` 与 `GET /api/v1/knowledge/documents`，但 MCP 开启时不再直接访问公共知识库仓储或向量目录，而是通过受保护的内部管理 HTTP 接口转发：

- `POST /api/v1/internal/knowledge/documents/import`：接收平台转发的 multipart 文件、`source_key`、`title`、可选 `source_url` 和 `Idempotency-Key`，复用 knowledge_server 内的 `IngestionService`，返回文档/版本状态。
- `GET /api/v1/internal/knowledge/documents`：返回知识库 revision 和文档状态列表，供平台工作台投影。
- 这些接口使用独立服务凭据、回环 Host/Origin 校验、请求大小限制和幂等导入键与元数据；它们不是 MCP `tools/list` 中的模型工具，不允许 Agent 调用，也不把文件内容编码进 JSON-RPC。
- 平台先完成用户上下文、元数据、扩展名和大小校验，再将有界读取的文件bytes转发给 knowledge_server。服务端再次校验文件、幂等键和导入参数，并在自己的临时目录执行解析；日志只保留 request_id、导入 ID、状态、耗时和错误类型。
- 导入是写操作，网络失败后不能无条件重放。相同 `Idempotency-Key` 必须查询并复用已提交状态；`source_key` 的内容哈希和 pipeline 指纹继续承担版本去重。
- `staging/processing/indexing/failed/retired` 版本不得进入 `knowledge_search`；只有 `enabled + active + ready` 的版本在索引核验成功后发布，并递增 revision。发布后 knowledge_server 使基于revision的检索快照和BM25缓存更新，后续 `knowledge_search` 在同一服务内读取新 revision。
- 本地 CLI 仍可用于离线重建，但不能和运行中的 knowledge_server 并发写同一公共索引；后续应改为调用同一导入服务或取得显式维护租约。

## 3. 网关、Client、Server 与服务层

| 能力 | ToolGateway | MCP Client | Server / 领域服务 |
| --- | --- | --- | --- |
| 准入 | 本地契约、Agent/任务子集、绑定和开关 | 只连接配置端点 | 只注册本领域固定工具，限制服务调用权限 |
| 身份 | 从服务端上下文签发调用票据 | 传递服务凭据和隔离票据 | 验证凭据/票据、SQL 活动运行和资源归属 |
| 参数/结果 | 认可的 Schema、绑定、投影与字节上限 | 序列化与协议结果转换 | 再校验 Schema、领域规则和最终权限 |
| 预算 | 父 run 动作、只读尝试、预览额度、deadline | 不自行重试 | 执行时间、并发、上游频率限制 |
| 缓存 | 工具发现；结果命中仍扣预算并审计 | 不缓存结果 | 各领域拥有结果缓存及失效规则 |
| 审计 | 一次调用一条 tool_calls，统一 SSE 和终态 | 安全连接状态 | 执行日志；预览和 business_events 同事务保存 |
| 失败 | 分类、恢复和部分成功 | 协议错误转受控异常 | 安全错误；不把技术失败伪装成空结果 |

允许集合为本地契约、当前 Agent、purpose、运行状态和 Server 许可的交集。Server 不能只因请求来自网关就跳过资源检查；网关不能凭远端 readOnlyHint/idempotentHint 决定权限和重试。

## 4. 工具契约与发现

| server_id | 模型工具 | 参数与结果 | 副作用 |
| --- | --- | --- | --- |
| venue | list_venues | EmptyArguments → VenueResult | 只读 |
| venue | check_availability | AvailabilityArguments → AvailabilityResult | 只读 |
| venue | list_reservations | 空参数 → 本人预约，按可信 projection_mode 保留旧/运行时投影 | 只读 |
| venue | preview_reservation | ReservationSlots → ClarificationResult 或 BusinessPreviewResult | 保存草稿/预览 |
| billing | list_bills | 空参数 → 本人账单，按可信 projection_mode 保留旧/运行时投影 | 只读 |
| billing | preview_bill | BillSlots → ClarificationResult 或 BusinessPreviewResult | 保存草稿/预览 |
| knowledge | knowledge_search | KnowledgeSearchArgs → KnowledgeSearchResult | 只读，可能调用改写模型 |
| knowledge | knowledge_read | KnowledgeReadArgs → KnowledgeReadResult | 只读，邻块/章节/文档/目录 |
| academic | search_papers | PaperSearchArgs → PaperSearchResult | 只读外部访问 |
| academic | get_paper | PaperGetArgs → PaperGetResult | 只读外部访问 |

六项业务工具复用现有 Schema 和服务。运行时账单金额仍为整数 amount_cents、列表保留 complete；旧 tools 保留 amount 和列表语义，不能默默换金额单位。projection_mode=legacy_v1/runtime_v1 来自票据，模型不能指定。输入 extra=forbid，拒绝身份、URL、SQL、代码及未注册参数。

KnowledgeSearchArgs 包含 query（1–1000字符）、可选 document_id 和 context_budget（1–24000）；实际预算由网关收紧。KnowledgeSearchResult 包含 status、knowledge_base_revision、knowledge_base_id、sources、被选中的 items（含 content/位置/哈希）、degraded_steps、needs_clarification。每条 source 匹配实际交付 item；网关按完整模型预算选证据，不把仅有 ID 的结果当可读证据。不传整库、本机路径、凭据或无关候选。

本地注册表保存 server_id、remote_name、input/output 类型、contract_version、effects=read/preview、超时与结果上限。连接时 initialize → tools/list，匹配本地清单并校验规范化 Schema；忽略描述/标题等非结构变化。关键字段缺失、类型/限制改变或同名歧义时停用对应工具；远端多出的工具不开放。模型只得到本地描述和过滤后的 Schema。

tools/list 的服务权限与 tools/call 的执行权限分离。已校验发现结果缓存300秒，重连/版本变化重新校验；过期不绕过准入。日志/SSE不输出远端描述。

十项 ToolContract均已提供严格输入/输出类型，按本地能力与配置开放；远端新工具或不兼容Schema不能进入模型能力集合。

## 5. 传输、内部身份与并发隔离

使用官方 Python mcp SDK，Server 和 Client 锁定同一经过 Python 3.11/现有依赖验证的发布版本；已通过官方文档和隔离兼容检查，requirements锁定mcp==1.30.0。采用 Streamable HTTP，仅回环地址；各 Server 独立服务凭据，无浏览器直连入口。对外部署另做正式身份和协议授权，不直接开放本机内部认证。

默认地址：venue=127.0.0.1:8101/api/v1/mcp，billing=8102，knowledge=8103，academic=8104，可由管理员环境配置覆盖；模型/消息不能指定端点。MCP JSON-RPC 保留协议格式，不套 REST success envelope；应用 HTTP/SSE 沿用原 /api/v1 和结构化错误。

每次调用使用 invocation_ticket：

1. 网关验证任务/绑定，预占唯一动作额度并保存 running 审计，再向 Redis 写入短期票据。绑定 tool_call_id、server_id、工具、契约版本、规范化实际参数摘要、可信 user/conversation/run/task/step、projection_mode、截止时间和许可集合。
2. 默认 TTL45秒，实际期限=min(票据期限、父运行剩余时间、工具超时)。票据只经调用专用 X-Campus-Invocation 请求头传输，不进入模型 arguments、结果、SSE或日志。
3. Server先校验服务身份，再原子将票据 issued→claimed，检查接收域、工具、参数摘要和有效期。重复领取返回 MCP_INVOCATION_REPLAY，不执行。Redis不可用或票据不匹配拒绝执行。
4. 场馆/账单/知识库 Server 通过共享 SQL 检查运行、会话、任务/步骤归属；预览提交事务内再次检查。返回前复核可交付状态。身份取平台可信上下文，模型无法覆盖。
5. 学术票据只含执行关联、参数摘要、期限和许可，不含用户原始身份、私人记忆或对话。网关最终复核运行。

票据只在实际tools/call时领取，initialize/tools/list仅校验服务身份，不能提前消耗调用票据。Server同时限制请求体为65536字节并验证Host/Origin，内部端点不开放浏览器CORS；回环绑定不替代服务认证。

连接管理按 Server 管理配置和健康状态，首版每调用建立隔离的协议会话，有界并发、调用后关闭；工具发现单独会话。禁止修改共享 Client 的默认用户头或跨用户复用可变 Session 状态；session_id不能当认证。SDK/HTTP层关闭动作自动重试。

knowledge_search 改写上下文由网关从冻结 PreparedMemory 生成，随私密票据记录保存：最多8条 completed消息、4000 UTF-8字节，按完整消息移除最旧内容，绑定本次运行。首版票据保存有界role/content投影，没有单独的快照版本字段；输入来自已冻结PreparedMemory，非模型参数。仅knowledge_server可读，过期清除，不经模型参数/审计正文，不包含系统规则或长期召回。改写模型调用由平台先预占同一父run模型额度，票据授权最多一次；Server不重复扣费，无历史不改写。

knowledge_server 提供内部 POST /api/v1/internal/knowledge/chunks/read（chunk_id），仅接受 source_read专用票据及服务凭据，SQL复核启用/版本后返回原公共片段视图。浏览器仍访问现有 GET /api/v1/knowledge/chunks/{chunk_id}，后端鉴别用户后代转；内部读取不注册为模型工具、不触发检索/Embedding、不重放历史。

source_read票据绑定已鉴别用户、chunk_id、operation和期限，不要求存在活动聊天run，满足从历史来源读取原文的现有交互；不能拿它执行knowledge_search。读取仍由SQL确认资料启用状态，不因历史引用存在而绕过禁用规则。

## 6. 预算、超时、重试与取消

RunBudgetState 是唯一父run动作额度事实源。网关引入 GatewayCallContext，显式携带budget和action_reserved标识；迁移后每动作只能在一个位置扣费。memory继续原路径，不因MCP增加额度。缓存命中仍算一次动作。

| 项目 | 首版契约 |
| --- | --- |
| M2a | 沿用最多3批、8任务、每批4、并发2、父动作16、模型40、每任务4步含finish |
| 业务工具 | TOOL_TIMEOUT_SECONDS当前默认5秒；TOOL_RESULT_MAX_BYTES默认12000 |
| 知识库 | 单调用15秒，内部RAG沿用默认12秒；每任务最多2次检索 |
| 学术 | 单调用20秒、每任务最多3工具动作；Agent60秒并受父期限约束 |
| 连接 | 初始化/发现3秒，包含在本次调用期限内 |
| 并发 | 每Server每后端最多2进行中调用；每Server进程入口最多8，排队计时、超额快速失败 |
| 只读尝试 | M2a同一规范化请求合计最多2次，服务端临时故障可在 deadline 内指数退避；每次物理尝试都扣 ReadAttemptLedger，成功读不重放 |
| 预览 | 父run每业务种类一次prepare，预占后不退款，无自动重试 |

HTTP连接、写入及连接池等待分别受连接配置限制；响应读取由父运行/工具绝对期限约束，不能把3秒连接限制误用为工具响应读取限制。读操作只在临时故障时自动退避；参数、权限、身份、审计、容量和写入错误不自动重放，但以结构化错误观测回到 Agent。

只读键不含 task/step，不得换任务绕过。父预算覆盖所有聊天路径，同一请求最多两次物理执行，不仅 M2a。无父账本时临时读故障最多按配置尝试3次；有父账本时取更严格的2次限制；参数、权限、身份、容量和审计故障不自动重试。退避耗尽后将安全错误观测交回 Agent，允许改参或说明具体原因。取消时关闭调用并发送SDK支持的取消信号，Server合作终止；远程取消不代表已提交SQL回滚。网关审计结算受独立5秒期限保护，连续多次取消仍等待同一结算任务，不把取消传入SQL清理。预览提交则保留恢复，不继续后续动作。提交前检查票据期限/取消及SQL状态；响应丢失先读SQL工具关联，禁止重新prepare。

论文上游统一使用Redis共享限流：最多1进行中请求，两次请求起始间隔至少3秒，所有实例使用同一上游限流命名空间；锁含租约/持有者校验。等待受deadline限制；Redis不可用时上游访问失败，不退化为每进程各限流。

首版不增加复杂熔断框架。某一Server不可用只影响其能力；无静默进程内回退或跨Agent改派，M2a保留其他成功任务。

## 7. 缓存与一致性

| 数据 | 归属 | TTL / 失效 |
| --- | --- | --- |
| 批准的工具发现 | 网关 | 300秒，端点/版本变化失效 |
| arXiv搜索页 | academic_server | 900秒，键含来源、契约/规范化版本、查询/筛选/排序/分页 |
| 指定版本论文 | academic_server | 86400秒，绑定实际ID和版本 |
| 未指定版本论文 | academic_server | 900秒，不能长期缓存冒充最新 |
| 论文空结果 | academic_server | 60秒，与技术错误分开 |
| 知识库检索 | knowledge_server | 首版关闭；以后须绑定revision、检索配置及可见范围 |
| 场馆可用性、本人预约/账单 | 领域Server | 首版实时查询 |
| 草稿、预览、确认 | SQL工作流 | 按有效期/幂等恢复，不用通用缓存代替 |

公开论文可跨用户共享缓存，键不含私人身份/完整对话；查询也按环境隔离，不对浏览器暴露Redis。只缓存成功/空结果，不缓存错误、票据、授权结论或确认。缓存故障且共享限流正常时允许实时查询；提供cache_status/fetched_at，不做过期数据兜底。命中仍验证票据/权限/期限，计预算和审计，并做同一Schema/容量检查。

## 8. 结果、错误、审计与预览恢复

成功使用outputSchema约束的structuredContent，逻辑内容={contract_version:1,data:工具输出}；兼容content只放同一投影。Client只接受本地验证后的结构化结果；缺字段/未知版本/非有限数值/非法引用返回MCP_RESULT_INVALID。

协议响应含重复content最大65536字节；业务data沿用12000，知识库data最大32768并再按RAG预算选证据，学术data最大12000。仅省略整条未选结果，或按学术契约标记摘要截断，不能静默截断JSON/业务字段。M2a单观测12288、累计49152字节，证据上限沿用原限制；超限返回容量错误。

协议无效请求保留JSON-RPC错误；执行失败使用工具错误通道及安全结构{code,message,request_id}，isError=true不能当成功。网关映射AppError，保留TOOL_NOT_ALLOWED、TOOL_ARGUMENTS_INVALID、TOOL_TIMEOUT等语义；新增MCP_SERVER_UNAVAILABLE、MCP_CONTRACT_MISMATCH、MCP_CONTEXT_INVALID、MCP_INVOCATION_REPLAY、MCP_RESULT_INVALID、MCP_RESULT_LIMIT。权限/身份/审计/SQL状态失败为fatal；普通依赖/超时才允许有限只读重试。

网关一条tool_calls贯穿一次调用，先running再终态；参数摘要只有认可字段名/字节数，结果摘要仅数量、server_id、contract_version、cache_status、安全错误类别及必要preview_id。票据、凭据、原问题、参数值、摘要/账单正文不记录。Server日志按tool_call_id/request_id关联，不新增第二条平台tool_calls；business_events仍同事务提交。

跨进程预览传递准确tool_call_id到可信RuntimeToolContext的新内部子类型。工作流在保存预览的同一事务中锁审计行，验证owner/run/task/step/tool_name/running，写入preview_id/preview_committed；旧路径也适配显式关联，不能仅按step_no查找或响应后才关联。结算失败仍从SQL恢复，票据丢失不影响SQL权威状态。

现有tool_calls/agent_steps字符串列与JSON足够记录本阶段，MCP工具传输本身未新增表或迁移。如新增约束需迁移，先证明必要性、只新增Alembic、不改旧迁移。当前源码 head 为 0009_knowledge_import；运行库须单独核对。MCP 传输复用既有表，在线导入收据由 0009 提供。

## 9. 学术接入与版本兼容

academic_agent仅使用论文两工具；Planner无执行权。显式tools仍为六业务工具，chat/knowledge含义保持，学术首版通过auto进入，不增加answer_mode。

MCP业务迁移保留metadata v1–v4和SSE字段，Server信息仅在安全审计JSON。知识库沿用retrieval_result，不广播正文。学术启用metadata v5，分别表达single、independent_parallel、planner_loop；旧数据由原解码器读取，细节见学术设计。

增加academic不自动提高预算。M1仍最多4独立任务，五目标明确needs_split、零执行；M2a在最多3批/8任务内跨批覆盖第五目标，每批仍4任务。五类路由新增schema_version=2，原四类版本1保持严格解码。

## 10. 配置、模块与生命周期

已新增MCP_ENABLED=false、ACADEMIC_ENABLED=false；ACADEMIC_ENABLED要求MCP_ENABLED和INTENT_ENABLED。关闭时仍可恢复新历史，但不执行已禁用能力。

| 新配置 | 实际默认值 |
| --- | --- |
| MCP_VENUE_URL / MCP_BILLING_URL / MCP_KNOWLEDGE_URL / MCP_ACADEMIC_URL | 第5节端点 |
| MCP_*_SERVICE_TOKEN（四域） | 空；启用对应Server时必填，仅.env |
| MCP_CONNECT_TIMEOUT_SECONDS / MCP_DISCOVERY_TTL_SECONDS | 3 / 300 |
| MCP_TICKET_TTL_SECONDS / MCP_MAX_IN_FLIGHT_PER_SERVER | 45 / 2 |
| MCP_SERVER_MAX_IN_FLIGHT | 8 |
| MCP_WIRE_MAX_BYTES / MCP_KNOWLEDGE_TIMEOUT_SECONDS | 65536 / 15 |
| ACADEMIC_TOOL_TIMEOUT_SECONDS / ACADEMIC_TIMEOUT_SECONDS | 20 / 60 |
| ACADEMIC_MAX_TOOL_CALLS / ACADEMIC_RESULT_MAX_BYTES | 3 / 12000 |
| PAPER_SEARCH_CACHE_TTL_SECONDS / PAPER_VERSION_CACHE_TTL_SECONDS | 900 / 86400 |
| PAPER_EMPTY_CACHE_TTL_SECONDS / PAPER_LATEST_CACHE_TTL_SECONDS | 60 / 900 |
| ARXIV_MIN_INTERVAL_SECONDS / ARXIV_MAX_IN_FLIGHT | 3 / 1，不得放宽此基线 |

各独立入口默认绑定回环地址。已同步.env.example和部署文档，不改真实.env；后端不自动启动Server子进程。Server只加载领域依赖，不启动聊天恢复、记忆压缩或画像任务，不自动迁移数据库。后端保留原恢复循环；关闭先停止准入/取消，再关闭Client和各资源。

已新增：schemas/mcp.py、schemas/papers.py、adapters/mcp_client.py、adapters/mcp_context.py、services/tool_gateway.py、services/tool_registry.py、mcp_servers/{common,venue,billing,knowledge,academic}.py、cli/mcp.py，以及无副作用的领域工厂。论文模块另见学术设计。

## 知识补读与内部管理接口

knowledge_read 接受 anchor_chunk_id、mode=neighbors/section/document/outline、offset、limit=1..10、context_budget<=24000。锚点只允许启用的 ready 活动版本，同文档/版本返回经哈希校验的原文；结果含 items/outline/total/next_offset/has_more/truncated。章节和完整性见 [RAG](rag.md)。网关只对 knowledge_agent/retrieve_evidence 开放，不扩大 general 权限。

内部管理 HTTP 与 JSON-RPC 分开，均受回环 Host/Origin 校验和 knowledge 域服务凭据保护：

| 路径（前缀 /api/v1/internal/knowledge） | 权限/作用 |
| --- | --- |
| POST /documents/import | multipart 文件和元数据，必须 UUID Idempotency-Key；不使用工具 invocation 票据 |
| GET /documents | 状态投影，不返回正文/路径 |
| GET /imports/{idempotency_key} | 恢复同一导入收据，不重写文件 |
| GET /catalog | 活动版本标题/ID，供路由短缓存，不开放 Agent 管理权限 |
| POST /chunks/read | 历史来源回查，必须 source_read 专用一次性票据 |

平台先有界读取文件为 bytes，再 multipart 转发，并非端到端流式透传。默认20MiB、内部管理 timeout900秒，不会塞入65536字节 MCP 消息。Server 复用 KnowledgeUploadService/IngestionService，唯一拥有公共索引。相同 key 恢复相同载荷收据，不同载荷409。响应不明先 GET 同 key，不自动重发 POST；管理操作不注册为模型工具。

导入收据是公共库管理记录，未绑定用户级私人文档 ACL。上传限制需同时检查 RAG_UPLOAD_MAX_BYTES、MCP_KNOWLEDGE_IMPORT_MAX_BYTES 及 IngestionService 固定20MiB上限，单独调大代理值不能扩大实际能力。

## 验证边界

test_mcp_contracts、test_mcp_gateway、test_mcp_integration、test_mcp_knowledge_import、test_mcp_knowledge_lifecycle 覆盖两端契约、票据隔离/重复领取、新工具不授权、预览丢响应、历史来源、上传幂等及预算。Compose 未包含四 Server；源码协议回归不代表新增 Linux 镜像或公网部署已验收。
