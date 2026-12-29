# 公共知识库：导入、结构切片、检索与阅读

当前支持 UTF-8 Markdown/TXT 和 PDF；Word、网页抓取及论文全文下载未实现。工作台“知识库”统一上传，本地模式由平台执行，MCP 模式由 Knowledge Server 执行；Agent 只能查询已发布内容，不能管理资料。

安装、重启、原件重新导入见 [运行手册](../deployment.md)，跨进程认证见 [MCP](mcp-tools.md)，HTTP 总表见 [API](api-and-domain-model.md)。代码集中于 services/ingestion、document_chunking、rag、knowledge_reading 和 repositories/knowledge。

## 2. 架构与职责

```mermaid
flowchart TD
    FILE[维护者选择本地校园资料] --> IMPORT[IngestionService]
    IMPORT --> PARSER[DocumentParser / MinerUAdapter]
    PARSER --> SPLIT[清洗与结构化切片]
    SPLIT --> EMBED[EmbeddingAdapter 在线 API]
    IMPORT --> REPO[KnowledgeRepository]
    REPO --> SQL[(MySQL 文档、版本、片段与发布状态)]
    EMBED --> VECTOR[VectorStoreAdapter]
    VECTOR --> CHROMA[(本地 Chroma)]
    UI[Vue 工作台] --> CHAT[ChatService]
    CHAT --> MEMORY[MemoryService 历史与摘要]
    CHAT --> RAG[RagService]
    RAG --> RETRIEVE[Retriever]
    RETRIEVE --> REPO
    RETRIEVE --> EMBED
    RETRIEVE --> VECTOR
    RETRIEVE -.增强.-> HYBRID[BM25 / RRF / Reranker]
    RAG --> CONTEXT[AnswerContextBuilder]
    MEMORY --> CONTEXT
    CONTEXT --> LLM[现有 LLMAdapter]
    LLM --> CHAT
    CHAT --> RESULT[持久化回答与来源后发送 done]
```

| 组件 | 职责与边界 |
| --- | --- |
| IngestionService | 导入校验、版本登记、解析切片、索引写入、发布与失败清理 |
| DocumentParser | 输出统一正文块、标题层级和原文位置；文本与 MinerU 实现可替换 |
| Chunker | 按结构与长度切片，保留来源位置及前后片段关系 |
| EmbeddingAdapter | 文档批量及查询向量化，校验数量、顺序、维度和数值，独立于聊天模型配置 |
| VectorStoreAdapter | 索引写入、带知识库和版本过滤的检索、核验与清理，不决定业务权限 |
| KnowledgeRepository | MySQL 文档、版本、片段、可见状态与知识库 revision |
| Retriever | 有界改写、Dense/BM25 召回、RRF 融合、重排、去重、同版本邻块与证据选择 |
| RagService | 协调有界固定流程，返回类型化结果，不自由循环调用工具 |
| AnswerContextBuilder | 统一计算历史、摘要、当前问题与证据预算，构建模型输入 |
| ChatService | 复用 run、幂等、SSE、检查点、取消与终态事务，保存来源快照 |

代码遵循已有 `services/`、`adapters/`、`repositories/`、`models/` 分层。导入、检索、来源和消息元数据使用 Pydantic/TypeScript 契约；供应商输出、解析结果和模型输出必须校验，不能直接驱动状态变化。

图表中的 DocumentParser/Chunker/Retriever/AnswerContextBuilder 是职责名称，不表示存在同名独立类；当前解析切片在 services/ingestion.py 与 adapters/pdf.py，检索流程在 RagService，最终上下文选择在 MemoryService.build_knowledge。扩展时复用现有实现。

## 3. 资料范围与导入入口

### 3.1 管理方式

公共校园资料支持工作台上传入口，服务端仍管理固定知识库，例如 `campus-public`。学生只能查询已发布资料；工作台上传使用服务端演示身份和受控 multipart 接口，不能通过聊天导入、覆盖或删除。启用 MCP 且由独立 knowledge_server 管理索引时，平台工作台仍使用同一个上传入口；平台校验后代理 multipart 请求，knowledge_server 在自己的边界内执行导入和发布。服务不可用时返回结构化错误，用户不需要关闭 MCP 或切换上传入口。

已提供本地命令模块 `app.cli.knowledge`，输入为文件、稳定的 `source_key`、标题及可选公开来源 URL；输出 `document_id`、`version_id`、状态、片段数及结构化错误。工作台新增 `POST /api/v1/knowledge/documents/upload` 和 `GET /api/v1/knowledge/documents`：上传接口接受 `file`、`source_key`、`title`、可选 `source_url`，只支持 `.md`、`.txt`、`.pdf`，单文件默认最多 20 MiB；服务端生成临时文件名并复用 `IngestionService`，请求结束后清理临时文件。列表接口只返回文档/版本状态、片段数和知识库 revision，不返回服务器路径或正文。维护操作仍包括导入、查询状态、失败版本重建和禁用。

`source_key` 由维护者分配，例如 `sports/venue-policy`。同一制度改版沿用该标识，不只凭文件名猜测版本关系。来源 URL 仅作说明，不由导入器或模型自动抓取。

工作台自动填充资料标识时，会把文件名转换为合法 ASCII 标识；无法保留有效 ASCII 前缀的中文文件名使用稳定的 `document-<hash>` 标识。用户手工修改时仍需遵守同一格式约束。

`RAG_DATA_DIR`、`RAG_IMPORT_ROOT`、`CHROMA_PERSIST_DIR` 和私有记忆索引目录的相对值统一按项目根目录解析，避免平台从项目根启动、knowledge_server 从 `backend/` 启动时产生两套数据目录。

### 3.2 输入校验

- 文本接受 .md/.txt，UTF-8允许BOM，编码错误明确失败；.pdf 同时核验文件特征及解析结果。
- 当前导入单文件上限 20 MiB、PDF 上限 200 页、解析正文上限 200 万字符、单版本上限 5000 片段；超限停止，不静默截断。
- 文件真实绝对路径必须位于配置的导入根目录内，拒绝目录穿越和指向根目录外的链接；只处理明确选择的文件，不执行正文或附件中的脚本。
- 原始文件、解析产物及索引置于 `.data/rag/`，不提交。只有确认可公开的脱敏样例可进入测试资料目录。
- 不导入学生身份、私人账单、真实预约或聊天记录；公共知识库边界不能代替未来的私人资料权限设计。

## 4. 解析、清洗与切片

### 4.1 解析契约

解析器输出 `ParsedDocument` 和有序 `ParsedBlock`，包含正文、`block_type`、`heading_path`、原文位置以及可选页码。块类型区分标题、正文、列表、代码、表格和公式。MinerU代码保留缩进、换行及独立类型。无有效正文返回 `DOCUMENT_EMPTY`。

Markdown/纯文本直接解析，不引入OCR或额外模型；Markdown 保留标题路径和行号，纯文本保留行号。PDF 由 MinerUAdapter 将所选版本的结构化输出转换成统一契约。界面使用从 1 开始的物理 PDF 页码，保留必要的原始页索引；不将物理页码冒充文件印刷页码。

MinerU 版本、运行模式、模型资源和调用格式按下方PDF契约固定。解析使用独立进程、300 秒超时并终止超时进程树；聊天进程不等待导入。保留表格和公式的文本表达；扫描或表格不可读时报告质量问题，不将空正文、大面积乱码标为成功。

### PDF 解析边界

- 固定本地 MinerU 3.4.5 `pipeline` 后端、`auto` 方法和中文 OCR，使用独立 Python 环境，通过参数数组调用 CLI；不在 FastAPI 进程中加载解析模型，不通过 shell 执行资料内容。主环境仅新增 pypdf 6.x 用于独立进程预检页数和加密状态；不以纯文本提取代替 OCR。
- `MinerUAdapter.parse(source_path, output_dir)` 返回 Pydantic `ParsedDocument`/`ParsedBlock`。消费该版本 `*_content_list.json`（非 v2 格式），按 `page_idx + 1` 保存物理页码；正文、标题、列表、HTML 表格和公式分别处理。表格转换成纯文本 Markdown，保留完整行、列和表头，公式保留文本。图片型正文无可用文字、空表格、大面积乱码明确失败。
- 预检拒绝伪装 PDF、加密 PDF、超过 200 页及损坏文件；输出校验拒绝缺失/越界/逆序页码、未知正文结构、不完整 JSON 和超过正文/片段上限。不把解析产物行号当成 PDF 原始行号。
- PDF 经共享结构切片器合并同章节相邻正文/列表，允许跨相邻物理页；标题、表格、代码、公式及非连续页形成边界。保存实际覆盖的page_start/page_end，行号为空。已有来源API/SSE字段兼容，SQL已有页码范围列，无需迁移。原按解析块逐片入库的规则由本约定替代。
- 导入先验证根目录/类型/大小，再登记版本、归档原件并解析。解析器、方法、语言、模型资源标识纳入版本指纹；失败标记 failed、保留活动旧版。重复导入跳过解析和 Embedding。原件、原始 MinerU 输出、统一 `parsed.json` 和 `parsed.txt` 保存在版本目录。
- 新增 `MINERU_PYTHON`、`MINERU_TIMEOUT_SECONDS=300`、`MINERU_MODEL_SOURCE=modelscope`、`MINERU_MODEL_REVISION=local-v1`。未配置/版本不匹配/依赖缺失返回 `PDF_PARSER_NOT_CONFIGURED` 或 `PDF_PARSER_UNAVAILABLE`；格式错误返回 `PDF_PARSE_INVALID`；扫描/表格不可读返回 `PDF_PARSE_QUALITY_FAILED`；超时返回 `DOCUMENT_PARSE_TIMEOUT`。只记录版本 ID、状态、错误类型和耗时，不记录解析正文或供应商完整输出。
- 解析受单次 300 秒及导入总超时约束；取消和超时终止子进程树（Windows 使用系统进程树终止接口），不得遗留 OCR 任务；输出文件使用唯一版本目录，不跨目录读取。
- 行为回归使用真实 PDF 容器、受控 MinerU 内容样例和测试子进程；文本 PDF 与扫描 PDF 必须各完成一次真实 MinerU 解析与页码核对，单独记录运行环境。正式 Recall/MRR、回答质量测评仍后置。

### 4.2 清洗

统一换行，移除非法控制字符和过多连续空行；保留中文标点、日期、金额、单位、编号、否定词、列表与表格结构。PDF 页眉页脚仅在重复位置有依据时移除，不全局删除重复句子。维护清洗结果与原文行号/页码的映射，不能将清洗后的偏移直接伪装成原始位置。

保留原文件和解析正文，解析、清洗与切片规则带版本，便于重建。

### 4.3 切片

1. 按标题层级形成章节，再按自然段、列表、表格块分组。
2. 同章节短块合并；长正文按换行、句号、分号等边界继续拆分。表格按完整行组切分并保留表头，不随意拼接不同列。
3. 建议正文目标 500 个 Unicode 字符、上限 800，普通正文重叠最多 80 字符；短章节可以小于目标。跨章节不重叠，表格按完整行处理。
4. 向量化输入包含文档标题、标题路径和正文，存储时分开；还需遵守实际供应商输入限制，超限进一步分片或明确报错，不隐式截断。
5. 保存 `chunk_index`、`previous_chunk_id`、`next_chunk_id`，页码/行号取实际覆盖范围，无法定位时为空，不虚构位置。

字符切片与聊天 token 预算不是同一计量。当前不为每块调用 LLM 生成摘要，也没有章节摘要索引；后续若增加摘要，仅辅助定位，回答仍引用原文。

当前Markdown/TXT/PDF共享services/document_chunking.py结构切片器，由IngestionService原有入口调用。正文在标题/结构边界内连续组织后按目标长度切分，超长正文优先自然边界，重叠仅用于同组正文。短章节可小于目标，不为凑长度跨标题拼接。TXT不猜测标题或Markdown语法；Markdown保护反引号/波浪号围栏，代码中的井号、空行、管道不会被当作标题或表格，ATX标题按实际级别维护路径。

代码独立于正文，能放下时保留完整围栏块；超长时按完整行拆分并为每片保留围栏，无代码重叠；不可容纳的单行/表格行或公式返回DOCUMENT_LIMIT_EXCEEDED，不截断丢失原文。未闭合Markdown围栏返回DOCUMENT_STRUCTURE_INVALID。PDF只对解析器明确标识的代码块保留代码语义，不执行或用模型猜测正文。表格按完整行拆分并重复表头，不与相邻正文混合。

共享切片器输出正文哈希、顺序、前后链接；字符到来源的区间映射用于合并和拆分后的真实行号/页码。参数必须为整数且满足0 <= overlap < target <= maximum，非法参数返回DOCUMENT_CHUNK_CONFIG_INVALID。正常流程仍受文件/正文/块数/导入总时限限制。

本次切片流水线指纹升级至structured-v2，文本解析/清洗为text-v2/lines-v2，PDF清洗为pdf-blocks-v2。旧版本不原地改写；使用相同source_key重新导入将生成新版本，索引核验后切换活动版本。上传需新建导入请求/幂等键，不能用旧幂等键重放。旧引用继续指向旧版本。本次仅修改解析与切片，不增加目录降权、章节定位或检索预算调整。

## 5. 数据、去重与版本发布

### 5.1 存储模型

MySQL 是文档身份、启用版本、片段正文与发布状态的事实来源；Chroma 保存可重建的向量索引及过滤元数据；本地文件保存原始资料和解析产物。BM25同样由已发布原文重建并按revision更新。所有表结构变更通过 Alembic。

| 模型 | 主要字段与约束 |
| --- | --- |
| `KnowledgeBase` | `id`、`revision`、`embedding_profile`；首版一个公共库，revision 单调递增 |
| `KnowledgeDocument` | `id`、`knowledge_base_id`、`source_key`、`title`、`source_url`、`active_version_id`、`enabled`；库内 source_key 唯一 |
| `KnowledgeVersion` | `id`、`document_id`、`version`、`source_hash`、`pipeline_fingerprint`、`status`、`error_code`、`import_lease_expires_at`、解析/切片/Embedding 配置快照和时间；文档内 version 唯一 |
| `KnowledgeChunk` | `id`、`version_id`、`chunk_index`、`content`、`content_hash`、`heading_path`、页码/行号、前后块 ID；版本内 chunk_index 唯一 |

Embedding 指纹包含供应商、模型及可获得的修订标识、维度、预处理与归一化方式，不含密钥。流水线指纹进一步包含解析、清洗和切片规则。配置快照可存 JSON，另存稳定指纹比较兼容性。

Chroma 元数据至少包含知识库、文档、版本、片段 ID、chunk_index、content_hash 和 Embedding 指纹。复杂标题路径等以 MySQL 为准，适配器转换为所用索引支持的形式。返回给模型的正文必须能与 MySQL 片段及哈希核对。

### 5.2 去重与增量

文件字节的 SHA-256 为 `source_hash`，规范化正文的 SHA-256 为 `content_hash`，分别识别文件重复和正文重复。

- 同 source_key、source_hash、流水线指纹的已发布版本重复导入，返回 `unchanged`，不重复向量化。
- 内容或规则变化生成新版本；不同 source_key 即使正文相同仍保留来源关系。召回可合并重复正文，但不丢失文档归属。
- 每份文档同时只允许一个有效导入，由 MySQL 条件更新及租约约束；重复并发返回正在处理的版本，不启动第二个写任务。
- 首版以单文档版本重建；后续可按“Embedding 指纹 + 实际向量化输入哈希”复用未变化向量，作为成本优化。

### 5.3 发布与恢复

状态枚举为 `staging`、`indexing`、`ready`、`failed`、`retired`。先解析并写入片段，再分批写向量；全部成功并核验数量、ID 和维度后，才在 MySQL 短事务中切换 active_version_id、置 ready 并递增 revision。旧版本同时退役，新版本发布前旧版本一直可查。

MySQL 和 Chroma 没有跨库原子事务，采用“先构建、再切换可见版本”：

- 索引写入使用稳定版本/片段 ID；失败版本重建前核验并清理已有产物，不无条件重做整个写任务。
- Chroma 成功但 MySQL 发布失败，新索引不可见；恢复时先查版本状态，再选择发布或清理。
- 发布已成功但响应丢失，按已有版本查询结果，不直接创建新版本。
- 进程中断遗留的过期 staging/indexing，在下次维护入口启动时按租约条件标 failed；旧任务不得继续发布。
- 退役版本首版不自动物理删除。禁用文档更新 enabled 和 revision；后续检索与正文读取都要重新检查。

检索用短事务读取 revision 与启用版本清单，并将知识库及版本条件送入 Chroma，不能仅在全库召回后过滤。当前最多100份活动文档，发布事务强制检查；版本过滤如需分批，合并后重新全局排序。取得证据、回答开始前复核 revision，变化时最多重查一次，继续变化返回 `KNOWLEDGE_CHANGED`，不混合两个版本集合。

## 6. 在线 Embedding 与 Chroma

Embedding 独立配置 provider、base_url、api_key、model 和维度。模型 ID 以实际供应商支持列表及联调为准，不使用聊天模型名，也不假定聊天供应商提供 BGE-m3；BGE-m3 保留为候选，后续通过相同适配器替换。

适配器分别提供批量文档及单查询向量化，校验输入输出一一对应、向量非空、维度一致、数值有限且非全零。非法响应返回 `EMBEDDING_RESPONSE_INVALID`，不写入部分错误向量。

建议批次上限 16，并受供应商请求总输入限制。导入对连接超时、429、5xx 最多重试一次，短退避并计入总上限；记录次数和可能重复费用。认证、参数、维度错误不重试。聊天查询的临时向量化/检索故障由 Agent 运行时在当前 deadline 内有限指数退避，耗尽后返回结构化错误观测；显式控制 SDK 默认重试，防止叠加。

Chroma 目录为 `.data/rag/chroma`。显式提供文档/查询向量，避免触发另一套默认 Embedding；collection 显式选择 cosine 距离，distance 越小越相近，不能直接当作置信度。即使维度相同，不同模型的向量也不能混用。

collection 按知识库与 Embedding 指纹隔离。模型改变需要构建并验证新索引再切换，当前不提供Embedding模型在线无停机迁移；指纹不一致或配置缺失时明确拒绝资料问答，不静默换模型或使用空向量。

本地索引操作使用有界执行器，避免阻塞SSE。每个持久化目录只由一个存储进程持有：本地模式是平台进程，MCP模式是Knowledge Server。在线上传在该进程的受控导入域执行；离线CLI导入/重建前停止目录持有者，结束后再启动。不能用多个worker或平台/CLI同时共享目录写入。MySQL活动版本切换、租约和revision核验用于失败恢复。

## 7. 检索流水线与类型契约

### 7.1 基础向量检索

1. 获取服务端用户上下文并校验会话归属，读取知识库 revision 和启用版本清单。
2. 当前原始问题向量化，带知识库和版本过滤召回，建议 `top_n=20`。
3. 回源核对片段 ID、版本与正文哈希；不一致属于索引异常，不作为无资料。
4. 按 cosine distance 排序、过滤不满足门槛的片段，按 ID 和正文哈希去重。
5. RagService 保留有界、已校验的候选 items，MemoryService 在完整包装预算下跳过过长块并尝试后续候选，最多选取 top_k=5；不能先截前五块再计算最终预算。启用增强后按下节处理种子和邻块；SSE 的 sources 来自最终实际送入模型的证据。

底层向量检索使用传入查询；共享入口会先保守解析会话焦点，可选改写再消解指代。上下文不足仍请用户补充，历史回答和摘要不是本轮证据。

门槛为 max_cosine_distance，无通用 0.5 分界，启用 RAG 必须显式填写。历史功能联调曾使用 0.7，未正式质量校准；公开质量结论需另用有答案/无答案集验证。相似度表示相关程度，不保证足以回答，生成仍只能使用证据支持的事实。

### 7.2 完整增强链路

**查询改写**：保留原始问题，使用最近 completed 轮次和摘要解析指代，输出受 Schema 约束的 rewritten_query、needs_clarification。每轮最多一次，建议 3 秒超时、256 token 输出上限；不新增用户未给出的实体或日期。失败使用原问题，必要时追问。改写用于召回，不覆盖用户消息或回答目标。

**双路召回**：Dense 覆盖语义表达，BM25 覆盖编号、日期、金额和专有名词。固定中文分词规则版本并保留数字/编码，两路并行各最多 20 条。BM25 按已发布原文构建并标记 revision；新 revision 未准备好时只用同版本向量检索，不能拼接旧关键词结果。

**RRF**：按 chunk_id 融合，`RRF(d) = Σ 1 / (60 + rank_i(d))`，排名从 1 开始。不能直接相加 cosine distance 与 BM25 分数；融合分数也不是概率或证据充分性指标。

**Cross-Encoder 重排**：将本轮检索问题与候选正文成对评分；改写成功时使用指代消解后的问题，否则使用原问题。最多 30 个候选、建议 3 秒超时，选择最多 5 个种子片段。模型/服务独立配置，分数单独校准；失败回退融合顺序并记录降级。

**相邻片段**：每个种子最多扩展前后各 1 块，只允许同文档同版本及相容章节；最多 10 个唯一片段，继续受上下文预算约束。相邻块不继承种子相关性分数，引用指向实际支持答案的片段。

章节摘要索引尚未实现；outline 仅作导航，不能作为正文证据。

基础检索依赖失败报错。混合检索启用后，仅在另一条召回路径有合格证据时允许单路故障降级；两路失败返回依赖错误，两路成功却无证据返回资料不足。BM25-only 和融合后重排的证据门槛需分别用无答案集校准，不能直接复用 cosine distance 门槛，也不能把“存在排名第一的结果”当作足以回答。

### 检索实现约定

- 四项能力分别配置开关，关闭时兼容 3A/3B。从服务端已校验归属的 completed 轮次读取最多 4 轮和已有摘要，限制改写上下文大小；仅有历史时调用一次现有回答模型的独立 JSON 改写方法，最多 256 token、3 秒。严格校验 `rewritten_query`、`needs_clarification`；新增编号、数字或英文实体须出现在用户问题或历史用户消息中。失败使用原问题；要求澄清时直接追问，不生成校园事实。
- BM25 适配器固定 `cjk-bigram-v1`：中文单字与相邻双字、完整英数编号和小写英文词。Okapi BM25 使用 k1=1.5、b=0.75 和正 IDF。按知识库、Embedding profile、revision、活动版本缓存内存索引；SQL 只加载启用的 ready 活动版本，最多 5 万块/2000 万字符，超限明确降级。构建/评分在有界后台线程执行，3 秒上限；重启从 SQL 重建，无新增表。
- Dense/BM25 并行，各最多 20 条，按 chunk_id 做 RRF(k=60)，最多 30 块重排。回源校验版本和正文哈希；SQL、权限或索引一致性错误不降级掩盖。证据门槛分开配置：dense 沿用 cosine distance；BM25 使用独立分数和查询词覆盖率，首轮联调值 1.0/0.5 尚未质量校准。重排只改变已过门槛候选顺序，不使未过门槛候选成为证据。单路技术失败且另一路有合格证据才降级，否则报技术错误。
- 重排支持独立 HTTP `/rerank`（model/query/documents/top_n，results[index,relevance_score]）和独立 Python 本地 Cross-Encoder。HTTP 无重试、3 秒上限，校验完整唯一索引及有限分数；本地使用离线 `BAAI/bge-reranker-base` 和常驻子进程，启动加载最多 60 秒、评分 3 秒，超时杀进程并降级。FastAPI 环境不安装 torch；进程协议使用受限 JSON，不记录正文或完整问题。
- 最多 5 个种子，前后各 1 块，最多 10 个唯一片段。邻块必须属于同一活动版本、同文档、同标题路径且索引相邻，校验正文哈希，不递归扩展。最终证据仍按完整包装后的 token 预算选择，种子未入选时其邻块不能独立入选。
- SSE 保留原来源字段，增加可选 `needs_clarification`，`degraded_steps` 为固定枚举；metadata 保存实际来源及非空降级列表。问题、分数和详细计时仅内部流转；不新增端点或迁移。
- 历史行为/模型冒烟与当前复验分开见验证记录；正式质量测评、门槛校准和章节摘要索引尚未完成。

### 7.3 RetrievalResult

> 现行契约：对外 RetrievalResult 保留 status、knowledge_base_revision、sources、degraded_steps；服务内部补充 original_query、retrieval_query、items、timings_ms。SSE 不传问题或内部候选分数。needs_clarification 仅在需要澄清时向客户端发送。

| 字段 | 约定 |
| --- | --- |
| status | matched / no_evidence；技术失败通过结构化错误返回 |
| knowledge_base_id、revision | 本轮知识库及可见集合版本 |
| original_query、retrieval_query | 原问题与检索问题，仅内部流转，不记录完整日志 |
| items | RetrievedChunk 列表，包含原文、来源、位置、分路分数和邻接标记；分数不可混称置信度 |
| degraded_steps | rewrite_unavailable、bm25_unavailable、rerank_unavailable 等枚举 |
| timings_ms | 各步骤耗时；审计只存 ID、数量、状态与错误类型 |

固定流程最多一次改写、一次查询向量化、每路一次召回、一次重排；revision 变化最多整体重查一次。该底层流程没有自主循环；外层现由 KnowledgeReadingService 提供有界补读，见下节。

## 8. 上下文、回答与来源

### 8.1 统一预算

MemoryService分开准备历史快照与组装最终输入，先预留问题和证据预算，再装历史。legacy按完整问答轮次裁剪，three_level按归档边界后的单条角色/顺序裁剪；两者都只使用completed运行，工作原文优先于可选摘要。

总输入沿用 `min(CHAT_INPUT_TOKEN_BUDGET, LLM_CONTEXT_WINDOW - CHAT_OUTPUT_MAX_TOKENS - CHAT_TOKEN_RESERVE)`。系统规则、消息封装、标题、来源标签、历史、摘要、正文与当前问题全部计数；沿用可注入 TokenCounter 保守估算，不混用字符数与供应商计费 token。

资料输入先保留系统规则和完整当前问题，再按相关性装入完整证据。基础RAG_CONTEXT_MAX_TOKENS默认2400；共享KnowledgeReading入口设置reading_scope后改用KNOWLEDGE_READ_CONTEXT_TOKENS默认4000，最终仍受统一输入上限约束。剩余预算按记忆策略放近期原文，能完整放下时再加legacy摘要。放不下的片段跳过并尝试更短候选，不截断来源标识或半张表格；一个有效片段也放不下时按资料不足处理。

资料与历史均作为低信任数据，不得改变系统规则、泄露信息或授权工具调用。校园事实以本轮证据为依据，缺失或冲突需明确说明。

### 8.2 无证据、部分证据和冲突

- 无命中、全部未过门槛或无法装入完整证据：不调用回答模型，生成资料不足说明，保存 `answer_status=insufficient_evidence`；它是有效答复，可 completed/done。
- 证据只有一部分：回答支持的部分并说明缺口，不补造规定。
- 来源冲突：展示冲突及各自引用，不按排名擅自裁决。导入版本号不等于制度生效时间，不能认为最新导入文件必然有业务效力。
- 向量化、索引或数据库故障：failed/error，不包装成资料不足，不自动转普通聊天。

### 8.3 引用和恢复

证据分配 `[S1]`、`[S2]` 等本轮标签；模型只输出标签，真实 URL、文件位置和片段 ID 由服务端提供。结束时校验标签存在、事实性回答至少有有效引用；未知或缺失引用返回 `RAG_CITATION_INVALID`，保留部分文本并标 failed，不自动再次生成。引用有效不等于每句都忠实，仍需评测。

Message.metadata 保存 schema_version、answer_mode、answer_status、knowledge_base_revision、来源快照与 cited_source_ids。每个来源包含：

| 字段 | 用途 |
| --- | --- |
| source_id | 本轮标签，例如 S1 |
| document_id、version_id、version、chunk_id | 精确追溯文档版本与片段 |
| title、heading_path | 可读的文档与章节 |
| page_start/page_end 或 line_start/line_end | 原文位置，不适用时为空 |
| content_hash、excerpt | 核验与实际使用的短摘录，最多 240 字符 |
| source_url | 可选公开 URL，不暴露本机路径 |

生成前以 run 状态条件保存证据元数据，使中断后的部分回答也能关联来源；最终正文、引用集合和 completed 在同一事务提交，之后才能发送 done。事务失败或结果不明沿用 `RESULT_PERSIST_FAILED` 与运行快照核对。最多保存 10 个来源，不保存整库或完整检索过程。

历史和运行快照从同一 metadata 恢复，旧消息缺失字段视为空来源。刷新、done 丢失和后端重启均不重新检索以替换旧回答来源。更新资料后历史引用仍指向原版并提示历史状态；禁用资料停止正文接口读取，已向该用户展示的摘要快照作为历史记录保留。首版不承诺私人资料撤权或历史自动抹除。

RAG 原文不放进 Redis 会话缓存、不重复注入下一轮；历史回答和摘要只帮助理解意图，新的校园事实问题仍重新检索。

## 9. API、SSE 与前端契约

以下协议对应 [聊天与记忆设计](chat-and-memory.md)、[API 设计](api-and-domain-model.md)、[前端设计](frontend-workbench.md) 与 PRD；运行和验收边界见实施记录。

### 9.1 模式与幂等

沿用 POST /api/v1/chat/stream，当前 answer_mode 可选 chat|knowledge|tools|auto，省略字段的旧客户端按 chat 兼容。本文描述 knowledge；tools 的查询/预览规则见 Agent 与业务设计。工作台固定发送 auto，不再让用户选择模式。2026-12-16 已实现独立 [意图路由接口](intent-routing.md)，仅返回目标 Agent；聊天 auto 与 knowledge_agent 已接入，auto 资料来源放入 metadata v2 的 knowledge，显式 knowledge 仍用旧 v1，见 [专业 Agent 设计](agent-orchestration.md)。

```json
{
  "conversation_id": "<UUID>",
  "client_request_id": "<UUID>",
  "message": "体育馆预约需要提前多久？",
  "answer_mode": "knowledge"
}
```

幂等指纹从 message 扩展为“规范化 message + answer_mode”；省略与显式 chat 归一。通过 Alembic 为 ChatRun 增加 payload_hash_version，既有记录标为旧方案；旧 run 只允许按旧方案匹配 chat 请求，旧键改用 knowledge 必须冲突。相同键不同文本或模式返回 `IDEMPOTENCY_CONFLICT`。revision 是执行时服务端选取的快照，不进入客户端重试指纹。

客户端不能提交 user_id、历史、系统提示词、任意 collection 或服务器路径。知识库由服务端固定，未来选库需先有权限模型。普通聊天在 RAG 不可用时仍按既有逻辑工作，不声称已查校园资料。

### 9.2 SSE

保留 accepted、message_delta、error、done 的行为和序号规则；新增 `retrieval_result`，在证据选择及元数据保存后、回答文本前发送。业务字段为 status、knowledge_base_revision、sources、degraded_steps，仍带统一的 type、request_id、run_id、conversation_id、event_seq。

matched 必须带至少一个来源，no_evidence 时 sources 为空。此时展示的是候选证据，不能标为已被模型引用；done 增加 answer_status 和 cited_source_ids，区分参考资料与实际引用。可信终态及完整来源以消息历史/快照 metadata 为准。

本地固定检索使用 retrieval_result；MCP 的知识查询/补读同时有安全工具状态，事件不携带正文。前后端在同一变更更新事件白名单与类型，保持 POST SSE、心跳、主动停止及断线恢复。

### 9.3 来源读取与界面

新增 `GET /api/v1/knowledge/chunks/{chunk_id}`，从用户上下文鉴权，仅返回公共库曾发布且文档仍启用的片段；允许读取其退役历史版本并返回版本状态。staging、failed、禁用和不存在资源统一 404；沿用 `{data, error, request_id}`。

返回正文、标题、章节、位置和版本，不返回服务器文件路径。默认无原始文件下载。source_url 只展示校验过的 http/https 链接，正文使用纯文本或安全 Markdown，禁用原始 HTML 和可执行协议。

accepted 后显示正在检索，retrieval_result 后显示证据卡片，点击来源卡片读取片段。未完成流里的来源标为待确认，可信 completed 后显示最终引用。工作台固定 auto；停止、刷新和切换会话遵循现有恢复规则。

## 10. 超时、错误与降级

检索和摘要计入CHAT_TOTAL_TIMEOUT_SECONDS（默认120秒），租约为RUN_LEASE_SECONDS（默认150秒）。检索流水线建议上限 12 秒；查询向量化 5 秒，本地检索与回源 3 秒。3C 各步骤受同一个剩余总预算约束，不能简单累加各自上限。

导入与聊天隔离，单文件任务建议上限 900 秒、租约 960 秒；超时停止后不能继续发布。取消时回收流和进程句柄，不可取消的本地任务有并发上限，并以状态条件阻止晚到写回。

| 场景 | 错误/状态 | 行为 |
| --- | --- | --- |
| 类型、编码或大小非法 | DOCUMENT_TYPE_UNSUPPORTED / DOCUMENT_ENCODING_INVALID / DOCUMENT_LIMIT_EXCEEDED | 导入失败，不改变可见版本 |
| 空正文、解析失败/超时 | DOCUMENT_EMPTY / PDF_PARSE_INVALID / PDF_PARSE_QUALITY_FAILED / DOCUMENT_PARSE_TIMEOUT | 脱敏记录，不发布半成品 |
| PDF 容器无效/加密、解析器配置或依赖不可用 | PDF_INVALID / PDF_ENCRYPTED / PDF_PARSER_NOT_CONFIGURED / PDF_PARSER_UNAVAILABLE | 不发布，保持旧版本可见 |
| RAG 未启用或缺少配置 | RAG_NOT_CONFIGURED | SSE 前 503，不开始生成 |
| 已配置但没有有效资料 | no_evidence | 明确资料不足，不视为依赖故障 |
| 向量化认证、超时、限流、非法响应 | EMBEDDING_AUTH_ERROR / EMBEDDING_TIMEOUT / EMBEDDING_RATE_LIMITED / EMBEDDING_RESPONSE_INVALID | 导入失败或聊天 failed/error |
| 向量化模型、端点或参数被拒绝 | EMBEDDING_REQUEST_REJECTED | 不自动重试，流内 retryable=false |
| 其他向量化服务故障 | EMBEDDING_UNAVAILABLE | 脱敏错误，不回显供应商原始请求 |
| 模型/维度/索引指纹不匹配 | EMBEDDING_PROFILE_MISMATCH | 503，要求兼容配置或重建 |
| 索引不可用、原文校验异常 | VECTOR_STORE_UNAVAILABLE / KNOWLEDGE_INDEX_INCONSISTENT | 不伪装成无证据 |
| revision 持续变化 | KNOWLEDGE_CHANGED | 409 或流内 error，允许稍后重发 |
| 检索总预算用尽 | RAG_TIMEOUT | failed，不继续回答模型调用 |
| 引用无效 | RAG_CITATION_INVALID | 保留部分文本，failed，不发送 done |
| 最终持久化失败/结果未知 | RESULT_PERSIST_FAILED | 快照核对，不重复生成 |

HTTP 前参数错误 400、资源 404、冲突 409、依赖配置或不可用 503；SSE 开始后用 error。错误包含 code、message、request_id，流继续带运行及会话标识。retryable 仅表示用户可新发尝试，不授权自动重发；客户端不自动重发；查询瞬态恢复只按统一错误白名单执行，认证/配置不重试。

当前不缓存检索结果或最终答案，Redis承担记忆缓存/租约等既有用途；BM25语料和意图目录各有独立有界缓存。后续缓存键需包含库、revision、Embedding/策略指纹、查询及权限范围；发布通过 revision 失效，来源状态仍核验。

## 11. 配置与观测

当前配置见 Settings 与 `.env.example`。首个在线向量适配器使用 OpenAI 兼容 Embedding 协议。真实密钥只放本地 `.env`。

| 配置 | 初始约定 |
| --- | --- |
| RAG_ENABLED | 默认 false，显式开启 |
| RAG_KNOWLEDGE_BASE_ID | campus-public，服务端固定 |
| RAG_IMPORT_ROOT / RAG_DATA_DIR | 指定本地导入目录 / .data/rag |
| RAG_UPLOAD_MAX_BYTES | 工作台 multipart 上传上限，默认 20971520（20 MiB） |
| CHROMA_PERSIST_DIR | .data/rag/chroma |
| EMBEDDING_PROVIDER | 默认 openai_compatible，可替换适配器 |
| EMBEDDING_BASE_URL / EMBEDDING_API_KEY / EMBEDDING_MODEL | 独立必填，不自动继承 LLM_* |
| EMBEDDING_DIMENSIONS | 正整数，与实际响应和索引一致 |
| EMBEDDING_BATCH_SIZE / EMBEDDING_TIMEOUT_SECONDS | 16 / 5，批量导入可另设较长单次上限 |
| RAG_CHUNK_TARGET_CHARS / RAG_CHUNK_MAX_CHARS / RAG_CHUNK_OVERLAP_CHARS | 500 / 800 / 80 |
| RAG_DENSE_TOP_N / RAG_TOP_K | 20 / 5 |
| RAG_MAX_COSINE_DISTANCE | 无通用默认，启用需显式填写；无通用默认值，正式质量校准待执行 |
| RAG_CONTEXT_MAX_TOKENS / RAG_TIMEOUT_SECONDS | 2400 / 12，受总预算约束 |
| RAG_REWRITE_ENABLED / RAG_BM25_ENABLED / RAG_RERANK_ENABLED | 默认 false，对应功能验收后开启 |
| RERANK_BASE_URL / RERANK_API_KEY / RERANK_MODEL | 仅 http 重排模式独立配置；local 使用下面的 Python 与模型路径 |
| RAG_REWRITE_TIMEOUT_SECONDS / RAG_BM25_TIMEOUT_SECONDS | 3 / 3 秒，受检索总预算限制 |
| RAG_BM25_TOP_N / RAG_BM25_MIN_SCORE / RAG_BM25_MIN_COVERAGE | 20 / 1.0 / 0.5，功能值待质量校准 |
| RERANK_PROVIDER / RERANK_PYTHON / RERANK_MODEL_PATH | http 或 local；本地独立环境/离线模型目录 |
| RAG_RERANK_TOP_N / RERANK_TIMEOUT_SECONDS / RERANK_STARTUP_TIMEOUT_SECONDS | 30 / 3 / 60，启动加载不计聊天请求 |
| RAG_NEIGHBORS_ENABLED / RAG_NEIGHBOR_MAX_CHUNKS | false / 10，最多 5 个种子且只扩一层 |
| MINERU_PYTHON / MINERU_TIMEOUT_SECONDS | 独立 MinerU 3.4.5 Python 路径 / 300 秒，必须小于导入总超时 |
| MINERU_MODEL_SOURCE / MINERU_MODEL_REVISION | modelscope / local-v1，更换模型资源时更新标识 |

启动校验重叠小于目标且目标不大于上限、top_n 不小于 top_k、证据预算小于总输入预算、启用能力存在适配器及有限有效的距离门槛。RAG 关闭时，缺少 Embedding 配置不能阻止普通聊天。

日志记录 request_id、run_id、conversation_id、revision、各步耗时、候选/证据数量、估算 token、降级、错误类型与终态；导入记录文档/版本、文件大小、片段数、模型指纹、供应商 usage（如有）和重试数。

不记录完整问题、正文、改写提示词、向量、密钥或带凭据 URL。记录召回/无证据/依赖失败比例和首文本/总延迟 P50/P95，首版采用结构化日志及评测产物，不声称已有监控平台或已达到 PRD 的 8 秒目标。

## 12. 测试、评测与阶段验收

### 12.1 行为验证

| 类别 | 必须覆盖 |
| --- | --- |
| 正常导入 | Markdown 标题/列表/表格、纯文本、PDF 正文与扫描页，位置可回查 |
| 参数错误 | 非法路径/编码/类型、文件超限、空正文、解析超时 |
| 版本与幂等 | 重复文件不重复向量化；发布前旧版可查；失败不暴露半成品；并发导入受限 |
| 外部依赖 | 认证、限流、超时、错维度/数量/非法数值、索引读写失败、MySQL 提交不确定 |
| 检索 | 同义问题、日期/编号、无答案、重复正文、版本过滤和 revision 切换 |
| 权限 | 他人会话/run 返回 404；伪造选库/路径拒绝；禁用/未发布片段不可读 |
| 回答 | 引用未知/缺失、部分证据、来源冲突、资料中的提示注入 |
| 预算与记忆 | 当前问题只出现一次、证据预算、完整轮次裁剪、不将摘要/旧回答当新证据 |
| SSE/前端 | 检索事件顺序、自动入口、来源卡片、错误、停止、刷新、done 丢失和会话切换 |
| 增强降级 | 改写失败、BM25 revision 过期、单路失败、重排超时、邻接不跨版本 |

新增后端行为先写失败测试。单元测试使用替身，集成使用专用 MySQL、临时 Chroma 和必要测试 Redis，不修改业务数据。真实 Embedding、回答模型和 PDF 解析联调显式启用，单独记录环境、费用及结果。

### 12.2 质量评测

建议首批至少 30 个有答案问题、10 个无答案/范围外问题、5 组多轮指代样例。记录资料快照、问题、答案要点、相关 document/version/chunk、允许引用及是否应拒答；切片或资料变化同步标注。

- 检索记录 Recall@5、Precision@5、MRR@5；MRR 是首个相关结果排名倒数的平均值，区别于 MMR。Recall 分母为标注相关片段数，另记录至少命中一个有效依据的问题比例。
- 回答检查事实、有效引用、忠实度、完整性、有用性和正确拒答；LLM-as-Judge 只作辅助，关键金额、日期及制度条件人工核对。
- 项目依据中的初始目标为 Recall@5 争取不低于 80%，回答四项评分（相关性、忠实度、完整性、有用性）平均争取 4/5；均是待测目标，必须附样本数和失败案例，不能写成既有结果。
- 工程验收要求来源 ID/版本可解析率 100%、禁止跨用户读取、禁用资料不进入新检索。无答案样例逐条核对，编造具体规定视为验收失败。小样本达标不代表生产总体表现。
- 3C 使用同一数据集比较 dense-only、改写、hybrid、rerank、邻接扩展，并报告延迟、调用次数、token/费用和错误案例。

评测资产需版本化维护；demo/knowledge 只有虚构资料，不等同于正式标注集。


## 共享知识阅读

平台侧 KnowledgeReadingService 统一本地/远端 RAG，显式 knowledge、KnowledgeAgent 和两版 ReAct 共用。底层 RagService 负责搜索和校验。先搜索定位，再读取周边、所属章节、目录或分页文档，支持 document_id 限定的二次搜索。可用模型通过严格 KnowledgeReadingDecision 提交一个补查动作，每轮最多三次补查，并限制时间、输入、返回证据和工具额度。模型不可用时使用确定性章节/文档阅读；可选补查失败保留已有证据并说明范围。

新增 knowledge_read 工具参数：anchor_chunk_id、mode（neighbors/section/document/outline）、offset、limit（1..10）、context_budget（最多24000）。锚点必须属于启用的 ready 活动版本；同文档/版本读取、哈希验证，正文按 chunk_index 排序，章节包含标题路径子树，周边为前后各两块，可以跨章节。目录仅作导航，每页最多10节，结果Schema上限200节；目录页不算正文证据。返回 total、next_offset、has_more、truncated；预算不够不能跳过未返回内容推进游标。knowledge_search 增加可选 document_id，直接按公开活动版本查询，不受20项目录截断影响。

knowledge_read 走静态白名单、可信票据、Schema、审计和父预算，仅 knowledge_agent/retrieve_evidence 可调用。general_agent 不增加工具权限。活动资料目录属于管理鉴权元数据接口，不给 Agent 通过管理接口读正文。

回答按原文顺序装配并优先保留初次命中，最多10块，items与sources合计9000 UTF-8字节，为ReAct的12KiB观察信封保留余量，仍受模型总预算限制；不能一次塞全文。未读完或裁剪时明确说明局部范围，禁止宣称全文覆盖。引用指向实际原文块；首次无证据不能通过任意文档阅读伪造命中。当前自动补查围绕首个命中文档，同版本二次检索；其余初次命中文档仍可保留作证据，不宣称批量通读所有文档。

当前仓储为章节路径匹配读取最多10000条块索引；超过上限返回结构化错误，不无限加载。大规模文档的索引分页优化和跨多文档全量总结尚未实现。连续全文覆盖只在从offset=0连续读至total、未截断且最终证据仍被保留时成立；活动版本变化或停用必须重新检索，不能静默使用旧正文。

## 在线上传与版本重建

平台使用 POST /api/v1/knowledge/documents/upload（multipart：file/source_key/title/source_url），GET /documents 看状态，GET /imports/{idempotency_key} 查导入。source_key 为1–191字符，正则 `^[A-Za-z0-9][A-Za-z0-9/_.-]*$`；标题1–200字符；来源网址最多2000字符，只允许无账号密码的 HTTP(S) 地址，保存链接不代表抓取或验证站点为公网。中文文件名由前端生成稳定 document-<hash> 标识。

MCP 上传必须带 UUID Idempotency-Key；本地模式为兼容允许省略，工作台始终发送。相同 key/相同载荷恢复原记录，不同载荷冲突；网络失败不重复 POST，先查状态。收据载荷指纹与 IngestionService 的内容/流水线指纹不同：用新版切片重建相同文件，必须在原请求终止后新建上传请求，保留同一 source_key。

共享切片版本 structured-v2；文本解析/清洗 text-v2/lines-v2，PDF 清洗 pdf-blocks-v2。指纹包含元数据、切片参数及 Embedding profile。旧流水线发布过的相同文件会创建新版本；发布前旧活动版本可查，失败不替换，历史引用仍指向旧版。成功后相同原件/元数据/流水线导入为 unchanged。重启不会自动重切文档。

切片参数是 Unicode 字符数量；模型预算采用 UTF-8 保守估算，不能混用。PDF 同章短正文/列表可跨相邻物理页，标题、代码、表格、公式、页间断开形成边界。Markdown ATX 标题维护真实层级；反引号/波浪号围栏保留缩进、空行及行尾空白，长代码按完整行拆分并补平衡围栏，无重叠；表格按行拆分并重复表头，公式不可拆。TXT 不解释 Markdown。空白代码行计入来源位置，表格扫描不能吞掉后续含管道的标题/围栏。

非法参数为 DOCUMENT_CHUNK_CONFIG_INVALID；未闭合围栏为 DOCUMENT_STRUCTURE_INVALID；不可容纳的代码/表格单行、公式或超过5000块为 DOCUMENT_LIMIT_EXCEEDED。结构错误不截断、不发布。PDF 明确标为 code 的块保留独立类型；旧归档丢失的结构不能猜回，须重解析原件。

受控配置路径以仓库根解析，支持从 backend 启动独立 Server。当前是公共知识库，上传认证不等同于私人文件 ACL；多租户资料需另行设计权限模型。
