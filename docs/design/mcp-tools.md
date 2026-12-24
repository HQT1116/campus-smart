# MCP 工具与四领域 Server 设计

日期：2026-12-21。状态：**四领域Server、应用内网关及学术增量已实现，默认关闭**。官方mcp==1.30.0在隔离Python环境验证；具体启动、测试与限制见 [实施记录](../implementation-mcp.md)。真实arXiv/模型语义、浏览器和Linux镜像未验。

用户确认：按场馆、账单、知识库、论文检索拆为四个 MCP Server；平台保留一个应用内 ToolGateway；新增 academic_agent，首版只做论文检索、摘要阅读和基于摘要的对比。论文采用 arXiv 作为首个适配器。学术契约见 [学术 Agent](academic-agent.md)，执行入口见 [总计划](../superpowers/plans/2026-12-21-mcp-tools.md)。

## 1. 目标、范围与取舍

将现有服务通过真实 MCP 协议提供给平台 Agent，支持工具发现、严格调用和结构化结果，延续身份、资源权限、审计、预算、取消、预览与恢复。领域逻辑留在服务层，MCP 层负责协议与上下文转换。

首批九项工具：场馆四项、账单两项、公共知识库一项、论文两项。私人 retrieve_memory/read_memory_source 继续为应用内能力；记忆质量/规模优化、PDF 全文下载解析、公开 MCP、动态工具准入、M2b 和真实支付不在本阶段。前端按钮确认继续调用现有 HTTP 业务工作流。

方案比较：合并校园 Server 能少启动进程，但领域依赖和故障相互影响；每工具一进程增加运维成本；采用**每领域一个 Server、四个独立入口与进程**，仍在同一仓库共用基础设施和已有 MySQL/Redis。ToolGateway 是后端服务对象，不增加独立网关进程。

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
    K --> RAG[RagService 与公共索引]
    P --> PS[论文服务与 arXiv 适配器]
    UI --> CONFIRM[原有 HTTP 明确确认]
    CONFIRM --> WF[BusinessWorkflowService]
```

| 进程 | 领域职责 | 资源所有权 |
| --- | --- | --- |
| FastAPI | 聊天、路由、Planner、Agent、网关、HTTP 表单/确认 | 聊天模型、私人记忆、平台审计、Client 生命周期 |
| venue_server | 场馆工具与预约预览 | 自己的轻量 SQL 连接池，复用场馆/工作流服务 |
| billing_server | 账单工具与账单预览 | 自己的轻量 SQL 连接池，复用账单/工作流服务 |
| knowledge_server | 公共资料检索 | 公共 Chroma、Embedding、BM25、重排实例及 RAG 仓储 |
| academic_server | 论文检索与摘要 | 上游 HTTP 连接、论文缓存、共享上游限流 |

四个 Server 不调用 create_app，不导入会在模块底部构造 FastAPI 的 main.py；各自用无副作用的工厂装配最少依赖。共用 MySQL 不表示可以任意跨域读写；领域方法和 SQL 归属检查继续限制访问。暂不拆数据库、不复制业务表、不引入全套 Compose 前置依赖。

MCP 关闭时原进程内路径保持；启用后，所有公共在线检索均走 knowledge_server，包括显式 knowledge、单目标、M1 和 M2a。后端不得同时初始化同目录公共 Chroma/本地重排实例；公共 chunk 原文接口通过受控内部读取接口访问 knowledge_server，HTTP 路径和权限语义保持。私人 Chroma 仍由记忆模块管理，目录独立。维护 CLI 占用公共目录前停止 knowledge_server。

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
| academic | search_papers | PaperSearchArgs → PaperSearchResult | 只读外部访问 |
| academic | get_paper | PaperGetArgs → PaperGetResult | 只读外部访问 |

六项业务工具复用现有 Schema 和服务。运行时账单金额仍为整数 amount_cents、列表保留 complete；旧 tools 保留 amount 和列表语义，不能默默换金额单位。projection_mode=legacy_v1/runtime_v1 来自票据，模型不能指定。输入 extra=forbid，拒绝身份、URL、SQL、代码及未注册参数。

KnowledgeSearchArgs 仅 query（1–1000字符）和可选 context_budget（1–现有 RAG 上限）；实际预算由网关收紧。KnowledgeSearchResult 包含 status、knowledge_base_revision、knowledge_base_id、sources、被选中的 items（含 content/位置/哈希）、degraded_steps、needs_clarification。每条 source 匹配实际交付 item；网关按完整模型预算选证据，不把仅有 ID 的结果当可读证据。不传整库、本机路径、凭据或无关候选。

本地注册表保存 server_id、remote_name、input/output 类型、contract_version、effects=read/preview、超时与结果上限。连接时 initialize → tools/list，匹配本地清单并校验规范化 Schema；忽略描述/标题等非结构变化。关键字段缺失、类型/限制改变或同名歧义时停用对应工具；远端多出的工具不开放。模型只得到本地描述和过滤后的 Schema。

tools/list 的服务权限与 tools/call 的执行权限分离。已校验发现结果缓存300秒，重连/版本变化重新校验；过期不绕过准入。日志/SSE不输出远端描述。

九项ToolContract均已提供严格输入/输出类型，按本地能力与配置开放；远端新工具或不兼容Schema不能进入模型能力集合。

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
| 只读尝试 | M2a同一请求合计最多2次，第二次由模型显式请求，成功读不重放 |
| 预览 | 父run每业务种类一次prepare，预占后不退款，无自动重试 |

HTTP连接、写入及连接池等待分别受连接配置限制；响应读取由父运行/工具绝对期限约束，不能把3秒连接限制误用为工具响应读取限制。超时不会自动重放工具调用。

只读键不含task/step，不得换任务绕过。旧显式/单目标工具循环保留不自动重试语义。取消时关闭调用并发送SDK支持的取消信号，Server合作终止；远程取消不代表已提交SQL回滚。网关审计结算受独立5秒期限保护，连续多次取消仍等待同一结算任务，不把取消传入SQL清理。预览提交则保留恢复，不继续后续动作。提交前检查票据期限/取消及SQL状态；响应丢失先读SQL工具关联，禁止重新prepare。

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

现有tool_calls/agent_steps字符串列与JSON足够记录本阶段，MCP本轮未新增表或迁移。如新增约束需迁移，先证明必要性、只新增Alembic、不改旧迁移。当前源码head0008_profile_memory，本机库仅历史核实0007；本轮不查询或迁移。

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

## 11. 验收与证据边界

| 检查 | 必须结果 |
| --- | --- |
| 真实协议发现/调用 | 四域工具集合准确，官方Client可解析结构化结果 |
| 准入/参数 | 未知工具、confirm_*、身份参数和不兼容Schema拒绝 |
| 身份/并发 | 错域/过期/重放票据失败，并发用户不串身份，私人资源隔离 |
| 缓存 | 命中仍鉴权/计预算/审计，失败不缓存 |
| 预算/失败 | 不重复扣动作，改写不脱离父模型预算，超时/取消可结算 |
| 写入恢复 | 预览响应丢失不重复prepare，准确关联SQL；模型不能确认 |
| RAG | 来源正文一致、历史不重检、chunk读取兼容、公共索引实例唯一 |
| 学术 | 路由/单目标/规划/部分成功/引用/恢复，摘要不足不编造全文结论 |
| 回归 | 后端全量、前端测试/构建及必要配置/迁移检查通过 |

真实SDK+隔离HTTP/MCP端+测试库+上游替身属于自动化证据；真实arXiv、模型语义、浏览器及并发验收分别记录。自动化、回环TCP和独立Redis验证见实施记录；真实上游/模型质量/浏览器/新镜像另列。

## 12. 官方依据

2026-12-21通过Context7查阅：[MCP工具](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)、[授权安全](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/security-considerations)、[Python SDK](https://github.com/modelcontextprotocol/python-sdk)、[arXiv手册](https://info.arxiv.org/help/api/user-manual.html)、[arXiv限制](https://info.arxiv.org/help/api/tou.html)。SDK导入名及支持协议以选定发布版为准，不将main示例视为已有依赖。
