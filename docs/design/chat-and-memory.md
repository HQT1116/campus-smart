# 聊天、流式协议与工作上下文

HTTP 总表见 [API 与模型](api-and-domain-model.md)，自动分派见 [Agent 执行](agent-orchestration.md)，情景/画像与私人检索见 [长期记忆](three-level-memory.md)。代码入口为 `backend/app/api/chat.py`、`services/chat.py`、`repositories/chat.py`、`services/memory.py`。启动命令统一见 [运行手册](../deployment.md)。

## 2. 架构与职责

采用模块化单体。业务编排由 ChatService 管理，存储与模型访问通过适配器注入；FastAPI 路由不直接实现记忆压缩或操作缓存。

```mermaid
flowchart LR
    UI[Vue / Pinia] -->|HTTP POST + SSE| API[Chat API]
    API --> CHAT[ChatService]
    CHAT --> REPO[Conversation / Message / Run Repository]
    REPO --> MYSQL[(本机 MySQL)]
    CHAT --> MEMORY[MemoryService / ContextBuilder]
    MEMORY --> CACHE[RedisMemoryStore]
    CACHE --> REDIS[(Docker Redis)]
    MEMORY --> REPO
    CHAT --> LLM[LLMAdapter]
    MEMORY --> LLM
    LLM --> PROVIDER[OpenAI 兼容模型服务]
```

| 组件 | 职责 |
| --- | --- |
| 用户上下文依赖 | 在服务端得到 user_id，并控制演示身份只在开发环境生效 |
| ChatService | 接受聊天请求、分配运行与消息、控制并发、流式生成、提交终态 |
| ChatRepository | 会话创建/分页、消息读取、资源归属和 SQL 事务检查；当前没有独立 ConversationService 类 |
| MemoryService | 读取/重建近期记忆、维护摘要覆盖范围、缓存版本核对 |
| MemoryService 的上下文构建方法 | 按角色、完整轮次和 token 预算组装输入；ContextBuilder 是设计职责名，当前不是独立类 |
| LLMAdapter | 统一流式输出、摘要接口、超时和上游错误映射 |
| Repository / RedisMemoryStore | 分别封装 SQL 事务与 Redis 读写，不暴露给前端 |

后续代码可组织为 api、schemas、services、repositories、models、adapters、core 和 migrations。main.py 只负责应用创建、生命周期、路由注册与异常处理。MySQL 使用 SQLAlchemy 2.x 异步会话和 asyncmy 驱动；Redis 使用 redis.asyncio；模型使用异步 OpenAI 兼容客户端。结构变化由 Alembic 迁移，不在服务启动时自动建表。

## 3. 数据与状态模型

### 3.1 通用约定

- 业务 ID 使用服务端生成的 UUID 字符串；user_id 从服务端上下文取得。
- MySQL 使用 InnoDB、utf8mb4；时间以 UTC 写入 DATETIME(6)，API 返回带 Z 的 ISO 8601，前端按 Asia/Shanghai 展示。
- 系统提示词由服务端维护，不作为用户消息写入；用户请求只接受当前文本，不接受客户端伪造的历史或角色。
- 使用显式状态字段和数据库约束，不从回答文本推断生成是否成功。

### 3.2 conversations

| 字段 | 类型/含义 |
| --- | --- |
| id / user_id | 会话主键、所属用户 |
| title | 最长 80 字符，默认“新对话”；首次发送后可用前 40 字符生成标题，不额外调用模型 |
| next_message_seq | 下一个会话内消息序号，起始 1，在锁定会话行的事务中分配 |
| context_version | 单调递增的上下文版本；完整轮次完成或摘要变更时递增 |
| active_run_id | 当前占用该会话的运行，空值表示可接受新的生成 |
| summary_text | 当前会话滚动摘要，可空 |
| summary_through_seq | 摘要已处理到的消息序号，起始 0，不表示原文被删除 |
| summary_updated_at | 摘要更新时间，可空 |
| created_at / updated_at / last_message_at | 创建、更新与最近消息时间 |

建立 (user_id, updated_at, id) 索引。一个用户可有多个会话；新会话不继承旧会话摘要。active_run_id 是并发控制的一部分，不依赖 Redis 锁保持正确性。

### 3.3 messages

| 字段 | 类型/含义 |
| --- | --- |
| id / conversation_id / run_id | 消息主键、所属会话、产生此消息的运行 |
| seq | 会话内递增序号，唯一约束 (conversation_id, seq) |
| role | 持久化聊天消息为 user 或 assistant；模型工具协议的 assistant/tool 消息只在当前 Agent 上下文流转，安全调用记录另存 tool_calls |
| content | LONGTEXT，保存原始用户文本或模型回答/已保存的部分回答 |
| status | pending、streaming、completed、failed、interrupted |
| metadata | 可空 JSON，保存 RAG 来源/引用及非空降级；安全工具记录读取 tool_calls 表后组装为消息 tool_calls，不存原始结果或模型思考 |
| created_at / updated_at | 创建与最近持久化时间 |

接受新请求时，在一个事务中创建 completed 用户消息和 pending 助手消息，分别分配连续 seq。首次保存文本后助手变为 streaming；终态为 completed、failed 或 interrupted。历史列表可展示失败轮次；模型只用 completed 运行，legacy 按完整问答配对，three_level 保留工作边界后的单条角色/顺序。

### 3.4 chat_runs

| 字段 | 类型/含义 |
| --- | --- |
| id / conversation_id / user_id | 运行主键、会话及用户归属 |
| client_request_id | 前端为一次逻辑发送生成的 UUID；网络重复提交保持不变 |
| payload_hash / payload_hash_version | 当前 v2 为 conversation_id + answer_mode + 规范化文本哈希；v1 仅兼容 chat，用于检测幂等键被不同内容或模式复用 |
| user_message_id / assistant_message_id | 对应本轮两条消息 |
| status | pending、running、completed、failed、interrupted |
| lease_expires_at | 固定执行租约截止时间，用于崩溃恢复和阻止过期执行写回 |
| model / usage | 实际模型与供应商返回的输入/输出 token 统计，usage 可空 |
| error_code / error_message | 脱敏后的错误摘要，可空 |
| created_at / started_at / updated_at / finished_at | 运行及最近检查点时间 |

唯一约束为 (conversation_id, client_request_id)；另建立 (conversation_id, id) 唯一键供消息外键引用，以及 (status, lease_expires_at) 恢复扫描索引。先插入关联会话的 run，再插入关联 run 的两条消息，最后回填两条消息 ID，全部在同一事务中完成；run 的消息引用在创建事务内可空，提交前必须齐全，避免双向外键导致无法插入。messages 的 (conversation_id, run_id) 引用 run 的对应唯一键，反向消息 ID 由同一服务事务校验，避免形成必填的循环外键。状态转换：

```mermaid
stateDiagram-v2
    [*] --> pending: 事务接受请求
    pending --> running: 开始构建上下文/调用模型
    pending --> failed: 初始化失败
    pending --> interrupted: 进程终止或连接断开
    running --> completed: 完整回答持久化成功
    running --> failed: 模型或持久化失败
    running --> interrupted: 客户端断开或执行租约过期
```

终态不可回到 running。同一 run 不恢复生成；“重试回答”使用新的 client_request_id 和新的 run。终态更新必须同时验证 active_run_id 仍指向本 run 且租约有效，防止旧执行覆盖新的回答。

## 4. HTTP API 契约

### 4.1 身份与通用响应

接口统一以 /api/v1 开头。开发环境由用户上下文依赖读取 X-Demo-User-Id（缺省 demo-user），限制为 1～64 个英文字母、数字、下划线或连字符。生产配置禁用该入口并要求正式认证；演示身份可用于隔离测试，但不代表正式鉴权。请求体不接受 user_id。

任何消息、运行或 Redis 访问前，都先在 MySQL 中按 user_id 校验会话归属。不存在和不属于当前用户的资源统一返回 404，避免暴露资源存在性。

非 SSE 接口使用以下结构，request_id 是每次 HTTP 请求生成的 UUID，并通过 X-Request-Id 响应头返回：

```json
{
  "data": {"conversation_id": "<UUID>", "title": "新对话"},
  "error": null,
  "request_id": "<UUID>"
}
```

失败时 data 为 null，error 至少包含 code、message、request_id；可增加 details 保存 run_id 等恢复信息。禁止继续使用固定的 local-request。

### 4.2 接口清单

| 方法/路径 | 请求 | 返回/规则 |
| --- | --- | --- |
| POST /conversations | 可选 title | 201；返回 conversation_id、title、created_at、updated_at |
| GET /conversations | page 默认 1，page_size 默认 20、最大 100 | 返回 items、total、page、page_size；按 updated_at、id 倒序 |
| GET /conversations/{id}/messages | before_seq 可空且为正整数，limit 默认 50、最大 100 | 默认取最新一页；传 before_seq 时取更早消息。页内按 seq 升序，返回 items、next_before_seq、has_more；消息含 id、run_id、role、content、status、seq、时间和 metadata |
| POST /chat/stream | conversation_id、client_request_id、message，可选 answer_mode=chat|knowledge|tools|auto | 接受成功为 SSE；auto 增加路由与执行状态 |
| GET /chat/runs/{run_id} | 无请求体 | 返回运行状态、conversation_id、两条消息 ID、助手已保存内容、error_code、usage、updated_at |

首条消息发送前，前端显式创建会话；chat/stream 的 conversation_id 不再可空。这样网络重试不会创建多个会话。

```json
{
  "conversation_id": "<后端创建的会话 UUID>",
  "client_request_id": "<本次逻辑发送 UUID>",
  "message": "我叫小明，请记住。"
}
```

文本去除首尾空白后必须非空，最多 8000 字符，且不得超过当前配置的单条输入 token 上限。UUID/分页参数校验失败返回 400；未声明字段拒绝接收。不允许客户端提交系统提示词、历史消息或工具观察结果。当前输入与固定系统提示词的基本预算检查在创建 run 和开始 SSE 前完成；后续完整上下文仍须再次核算。

### 4.3 重复提交与并发

请求接受事务按以下顺序处理：校验归属，锁定 conversations 行，查询幂等记录，清理过期占用，检查 active_run_id，创建 run 和两条消息并设置占用，然后提交。事务内不访问 Redis 或 LLM。

- 相同 client_request_id、相同 payload：不创建消息、不再调用模型。返回 409 CHAT_REQUEST_RUNNING 或 CHAT_REQUEST_FINISHED，details 带 run_id、status 和 snapshot_url，前端通过快照恢复。
- 相同 client_request_id、不同 payload：409 IDEMPOTENCY_CONFLICT。
- 不同 client_request_id、同一会话已有有效运行：409 CONVERSATION_BUSY，不排队、不插入新用户消息。不同会话可以并行。
- UUID 由前端生成但在服务端验证，数据库唯一约束是最后一道去重保障。

首次发送的 request_id、run_id、client_request_id 是不同概念：request_id 标识 HTTP 请求，run_id 标识一次模型生成，client_request_id 标识用户的一次逻辑提交。重试 HTTP 时 request_id 可变化，另外两者用于定位原来的运行。

### 4.4 SSE 前置错误

校验、归属、并发检查和初始写入在开始 SSE 前完成。失败时返回普通 JSON 错误：

| HTTP | code 示例 | 行为 |
| --- | --- | --- |
| 400 | VALIDATION_ERROR / INPUT_TOO_LONG | 提示用户修改输入 |
| 401 | AUTH_REQUIRED | 当前运行环境不允许演示身份 |
| 404 | CONVERSATION_NOT_FOUND / RUN_NOT_FOUND | 不存在或无权访问 |
| 409 | CONVERSATION_BUSY / CHAT_REQUEST_RUNNING / CHAT_REQUEST_FINISHED / IDEMPOTENCY_CONFLICT | 根据运行信息恢复或提示等待 |
| 503 | DATABASE_UNAVAILABLE / LLM_NOT_CONFIGURED | 拒绝新生成，不调用模型 |

流开始后不能再修改 HTTP 状态，不能靠 HTTP 200 判断生成成功。模型错误映射为 MODEL_TIMEOUT、MODEL_RATE_LIMITED、MODEL_AUTH_ERROR、MODEL_CONNECTION_ERROR、MODEL_UNAVAILABLE 或 MODEL_REQUEST_REJECTED；鉴权与请求错误 retryable=false；首字前瞬态恢复见下文，客户端不自动重发 POST。最终写入失败或结果无法核实时统一 RESULT_PERSIST_FAILED；确认已提交时仍返回 done。

## 5. SSE 协议与前端行为

POST SSE 使用 fetch 和 ReadableStream，不使用只支持 GET 的浏览器原生 EventSource。Content-Type 为 text/event-stream，Cache-Control 为 no-cache，代理应关闭响应缓冲；每 15 秒发送一次注释心跳 `: ping`。

### 5.1 统一事件格式

命名事件和JSON type必须一致。基础事件为accepted、retrieval_result、message_delta、tool_start、tool_result、error、done；retrieval/tool还用于对应auto路径，M1/M2a有任务/步骤扩展，见开头链接。所有业务事件包含 type、request_id、run_id、conversation_id 和单调递增的 event_seq。

```text
id: <run_id>:1
event: accepted
data: {"type":"accepted","request_id":"...","run_id":"...","conversation_id":"...","event_seq":1,"user_message_id":"...","assistant_message_id":"..."}

id: <run_id>:2
event: message_delta
data: {"type":"message_delta","request_id":"...","run_id":"...","conversation_id":"...","event_seq":2,"message_id":"...","content":"你好"}

id: <run_id>:3
event: done
data: {"type":"done","request_id":"...","run_id":"...","conversation_id":"...","event_seq":3,"message_id":"...","status":"completed","usage":null}

```

| 事件 | 作用 |
| --- | --- |
| accepted | 请求与两条消息已写入 MySQL；前端将临时消息 ID 替换为服务端 ID |
| message_delta | 将 content 追加到指定助手消息；增量文本此时不一定已全部落盘 |
| retrieval_result | knowledge 检索状态、可回查来源、降级标志及可选澄清标志；不代表最终回答已完成 |
| tool_start / tool_result | 当前已产生工具名称、调用 ID、安全状态、耗时和错误码；不传原始工具参数或私人结果正文 |
| error | 包含 code、message、retryable；表示失败或中断，不随后发送成功 done |
| done | 完整回答、运行终态和上下文版本已经在 MySQL 成功提交，表示可恢复的成功 |

每个正常连通的运行恰有一个终止事件：成功用 done，失败用 error。连接已断开时可能收不到任何终止事件。event_seq 和 SSE id 仅用于本次流排序与前端去重，当前不提供 Last-Event-ID 续传或 Redis 事件回放。

### 5.2 前端状态处理

- 新会话先 POST /conversations，再发送聊天；Pinia 和路由保存 conversation_id。
- 为每次发送保存 client_request_id。accepted 到达后绑定 run_id 和服务端消息 ID；message_delta 按 ID 追加，避免重复插入。
- done 到达才标记 completed；error、解析错误或没有终止事件的 EOF 都不能标记成功。
- SSE 解析支持跨网络块的 UTF-8、LF/CRLF、空行分帧、多行 data 和注释心跳；JSON 错误单独处理，不吞掉回调抛出的业务错误。
- 新建/切换会话时中止旧请求，使用会话与运行 ID 阻止迟到事件写入当前会话；组件与 store 使用同一响应式消息对象。
- 刷新或意外断线后，读取历史与 GET /chat/runs/{run_id}。若 accepted 未收到或本地 run_id 丢失，从最新历史的 pending/streaming 助手消息读取 run_id，再查询快照。若仍在运行，以 2 秒间隔查询直到终态，单次恢复等待最多 360 秒；停止等待不等于服务器取消。
- 当前不自动重新 POST 聊天请求。工具读取在当前 Agent 运行内按统一有限退避策略恢复，失败会回到模型上下文并允许改参或解释具体原因；预览/确认等写操作不自动重放。用户主动重试失败回答时生成新的 client_request_id，失败的旧记录保留。
- AbortController 中止连接视为停止生成；服务端检测后关闭上游并记录 interrupted。页面恢复以 MySQL 中的状态为准，不能承诺保留每一个已显示字符。

## 6. 一次聊天的数据流与一致性

1. 路由解析输入并创建 request_id，用户上下文依赖获取身份。校验 MySQL 可用、模型配置有效和会话归属。
2. 在短事务中完成第 4.3 节的幂等/并发检查，创建 run、用户消息与助手占位消息；设置active_run_id和RUN_LEASE_SECONDS配置的租约（默认150秒）。事务成功后才发送 accepted。
3. 将 run 转为 running；MemoryService 核对 context_version，从 Redis 取上下文或回源 MySQL，必要时更新滚动摘要，再由 ContextBuilder 校验总预算。
4. 调用 LLM 流，按模型增量发送 message_delta。模型调用期间不持有数据库事务或数据库连接。
5. 每 1 秒或累计新增 1024 字符时（先满足者）短事务保存部分回答；等待模型下一段输出期间也必须检查定时条件，不能依赖新文本到达。仅有未保存内容时执行。每次保存核验占用和租约；退出时取消并等待未完成的模型读取，再关闭上游流。
6. 模型正常结束后，在单个事务中写入完整助手内容、usage 和模型名，将消息/run 设为 completed，清空 active_run_id，并递增 context_version。
7. 提交后从 MySQL 读取最新版本、摘要及最近完整轮次，短超时内尽力刷新 Redis，再发送 done。刷新失败不回滚 completed、不发失败事件；下次根据版本重建。刷新与下一轮交错时，通过版本核对和原子比较写入保护正确性。

MySQL 是唯一事实来源，不做 Redis/MySQL 双写事务。Redis 的上下文版本必须与读取到的 conversations.context_version 一致；不一致、schema_version 不支持、结构损坏或 TTL 到期都视为缓存未命中。任何较旧缓存写入都不得覆盖较新版本，可在 Redis 适配器用原子版本比较实现。

同一会话的数据库占用使请求串行化；Redis 只做加速，不承担唯一并发锁。缓存更新顺序始终是“数据库提交后再刷新/重建”。Redis 丢失、容器重启或连接超时不影响会话历史和并发正确性。

## 7. 记忆设计

### 7.1 各类记忆的职责

| 类型 | 内容 | 存储与当前状态 |
| --- | --- | --- |
| 完整历史 | 所有原始消息、失败状态与运行记录 | MySQL，当前实现 |
| 工作记忆 | three_level_v1 为未压缩原文；legacy_v1 为近期完整轮次和会话摘要 | Redis v2/v1 缓存、MySQL 可重建 |
| 会话滚动摘要 | legacy_v1 较早完整轮次的事实、目标和未解决问题 | 仅旧策略注入；新策略不使用此摘要 |
| 情景记忆 | 最早 5 条消息的 LLM 摘要，跨会话主动检索 | MySQL + 独立私人 Chroma，已实现，不默认注入 |
| 用户画像 | 模型自动归纳的可选稳定偏好，可主动更正/删除 | 与情景共用私人索引；相同值不重复写入，不需要确认，不生成 Skill |

当前会话摘要与跨会话情景记忆不能混用。新建会话默认不读取其他会话的对话、摘要或缓存；校园公共知识库也不能混入私人聊天 collection。

### 7.2 legacy_v1 Redis 键与缓存内容

本节及 7.3–7.4 的配对、旧摘要和触发规则仅适用 legacy_v1。three_level_v1 使用 v2 键、允许奇数消息和首条 assistant，仅保留归档边界之后的原文；细节见 [三级记忆方案](three-level-memory.md#3-工作记忆缓存与路由)。

键格式：`campus:{APP_ENV}:chat:v1:{user_id}:{conversation_id}:context`。使用 String 保存一个 JSON 快照，TTL 默认 1800 秒；校验成功后原子比较原快照再续期，损坏、过期版本或被并发替换的快照不续期。环境、用户和会话均参与键名。Redis DB 编号只用于组织数据，不替代权限检查。

```json
{
  "schema_version": 1,
  "context_version": 7,
  "summary_text": "用户当前在咨询场馆预约规则。",
  "summary_through_seq": 8,
  "messages": [
    {"run_id":"...","seq":9,"role":"user","content":"周末也开放吗？"},
    {"run_id":"...","seq":10,"role":"assistant","content":"需要查询最新开放安排。"}
  ]
}
```

只缓存已完成运行的消息和摘要，不把当前 pending/streaming 或失败回答作为记忆。缓存默认保留最近16条已完成消息（legacy为8个完整轮次，three_level按单条边界）；这是模型上下文窗口，不是 MySQL 历史保留上限。当前用户消息从本轮输入单独加入一次。

未来的槽位/任务状态可使用独立命名空间，不与文本缓存混放。预约 ID、账单 ID、待确认草稿等业务状态必须由其数据库记录支撑；缓存、摘要或模型文本均不能证明用户已授权写操作。

### 7.3 上下文组装和预算

模型输入按以下顺序构建：

1. 服务端固定系统提示词与能力边界。
2. 可选的本会话摘要，明确标识为历史资料，保持低于系统指令的信任等级。
3. 摘要覆盖范围之后的最近完整历史轮次，按 seq 升序保留原有 role。
4. 当前用户消息，仅追加一次。后续 RAG/工具结果由受控节点加入并占用同一预算。

legacy 只从 completed 运行提取成对消息，three_level 使用边界后单条消息；两者均排除失败轮次。legacy用summary_through_seq、three_level用working_archived_through_seq分界，避免重复注入历史。没有摘要的轮次被截断时，原文仍留在 MySQL。

默认输入预算 8192 token，回答最多 2048 token，额外预留 1024 token。实际输入上限取 8192 与“配置的模型窗口 - 回答上限 - 预留量”的较小值；系统提示词、摘要、当前输入和角色封装开销均计入。

优先保留系统提示词、当前消息和近期工作原文。先不带摘要，legacy从最旧完整问答对裁剪，three_level从最旧单条消息裁剪；仅余量能完整容纳时加入legacy摘要。当前问题不截断，legacy不留下半个配对。当前输入最多 4000 个估算 token；基本预算超限时在开始 SSE 前返回 INPUT_TOO_LONG。

计数封装为可注入的 TokenCounter 适配器。首版使用 UTF-8 字节数加消息封装开销保守估算，并记录计数方法及是否估算；常见汉字通常占 3 字节，默认 4000 预算可能在约 1333 个汉字时触发，不能等同于供应商计费 token。模型专用 tokenizer 留作后续适配，不增加首版依赖。上游报告超长时不自动重发生成请求。

### 7.4 legacy_v1 滚动摘要

legacy_v1 以完整轮次为单位摘要，不删除 MySQL 原文。首次默认在未摘要的 completed 消息达到 12 条，或历史达到 6000 token 时触发；至少保留最近 4 个完整轮次原文，只有更早的可用轮次才进入摘要。three_level_v1 则严格在未压缩消息 >=15 时提取最早 5 条，不使用此旧规则。

- 当前按需在下一次上下文构建时压缩；accepted 可先返回，摘要调用计入本轮总耗时。每轮至多一次摘要调用，单次超时 5 秒，输出最多 512 token，不自动重试。
- 摘要候选从 MySQL 读取，不受 Redis 16 条缓存上限影响。按 summary_through_seq 之后的最早完整轮次选择前缀，最近 4 轮不参与；单批最多 32 条消息，旧摘要、摘要指令和候选合计不超过模型输入预算。无法放入一个完整轮次时跳过，剩余候选留待后续请求，不能把未处理轮次标为已摘要。
- 输入为旧摘要与本次新覆盖的完整轮次；只保留用户明确提供的事实、目标、实体、未解决问题和已验证的结果。推测或失败工具结果不能写成事实。
- 写入时同时更新 summary_text、summary_through_seq、summary_updated_at 并递增 context_version；使用原 context_version 和 active_run_id 条件更新，冲突时丢弃这次摘要。
- 摘要为空、调用失败、格式/长度不符合限制时，不推进覆盖序号。使用最近原始完整轮次并按预算裁剪后继续普通聊天。
- 摘要用于帮助理解，不能替代用户原话、实时业务查询或写操作确认。原始消息可按 seq 回查，重要预约/账单事实应引用业务资源 ID。

这个策略会在长对话的个别轮次增加一次模型调用，应独立统计摘要耗时与 token。后续有任务队列后可异步生成摘要，但版本比较和原文保留规则保持一致。

## 8. 异常、断线与恢复

| 情况 | 行为与持久化结果 |
| --- | --- |
| Redis 缓存失效或服务不可达 | 短超时后回源 MySQL，继续聊天，记录降级；不创建另一份会话 |
| MySQL 在接受请求前不可用 | 503，拒绝开始模型生成 |
| LLM 配置缺失 | 503，不使用回显冒充真实回答 |
| LLM 超时、限流或断流 | 首个可见文本前的瞬态失败可重试一次；耗尽或已输出文本后保存部分内容并标 failed，不发送 done |
| 完整回答的最终事务失败或提交结果未知 | 先查询该 run；仅确认已 completed 时可按成功发送 done。明确未提交时条件更新为 failed。数据库持续不可用时不发送 done，状态等待租约回收，客户端看到 RESULT_PERSIST_FAILED，不覆盖可能已经完成的记录 |
| Redis 在回答提交后写失败 | 保持 completed，正常发送 done，下次版本核对后重建 |
| 客户端断开/主动停止 | 取消上游请求，尽力在 5 秒清理窗口保存已取得文本并标 interrupted、释放占用；未成功保存的增量可能丢失 |
| 后端意外退出 | 已提交消息保留；下次启动和周期恢复器处理到期 run，不自动继续模型调用 |
| done 丢失但 MySQL 已提交 | 前端查 run 快照看到 completed，恢复完整回答，不再次生成 |
| 摘要生成失败 | 覆盖序号不变，回退到受预算约束的近期原文，不影响原始历史 |

LLM 默认连接超时 5 秒、首 token/连续无输出超时 30 秒，总运行上限 120 秒（含上下文和摘要），run 租约 150 秒。SDK 默认重试关闭；model_recovery.resilient_stream 仅在首个可见文本前对瞬态故障额外尝试一次，受父预算约束。已经输出文本不自动重放。error.retryable 只表示可由用户发起新的尝试。

正常结束必须收到供应商可识别的终止标记；网络 EOF 本身不等于正常完成。供应商报告长度截断时保留部分文本并以 OUTPUT_LIMIT_REACHED 标 failed，避免把不完整内容当作完整记忆；普通文字拒答属于有效模型回答，可 completed，上游鉴权失败或拒绝请求属于 failed。

恢复器在应用启动和每 30 秒运行一次，按 MySQL 时间回收已过期 pending/running 运行，并将对应助手消息设为 interrupted。接受同一会话新请求时也执行过期检查。回收和释放占用必须使用 run_id 与原状态条件更新；任何旧任务后续写回必须失败。Redis 是否可用不影响回收。

生成过程的检查点保证可恢复部分文本，但不保证每个 SSE 字符都已提交。前端短轮询若到期仍无可信终态，应显示“状态待确认”，允许稍后刷新，不能直接显示成功。

## 9. 配置、连接生命周期与观测

连接配置只从环境变量/本地 .env 读取，实际账号、密码和密钥不写入文档或代码。以下配置格式已提供在 .env.example：

```dotenv
APP_ENV=development
MYSQL_URL=mysql+asyncmy://<USER>:<URL_ENCODED_PASSWORD>@127.0.0.1:3306/campus_platform?charset=utf8mb4
REDIS_URL=redis://<USER>:<URL_ENCODED_PASSWORD>@127.0.0.1:6379/0
LLM_BASE_URL=<OPENAI_COMPATIBLE_BASE_URL>
LLM_API_KEY=<SECRET>
LLM_MODEL=<MODEL_ID>
LLM_CONTEXT_WINDOW=<MODEL_SUPPORTED_TOKEN_LIMIT>
```

Redis 按实际认证方式填写：仅密码认证可省略用户名；无认证的受控开发实例可省略整个认证部分。若服务启用 TLS，使用 rediss。保留配置中适配器一致的驱动前缀，当前已使用 mysql+asyncmy。

| 参数 | 默认值/规则 |
| --- | --- |
| MEMORY_TTL_SECONDS | 1800 |
| MEMORY_MAX_MESSAGES | 16；新策略按单条消息，旧策略按完整轮次保留 |
| MEMORY_RECENT_TURNS | 4，仅 legacy_v1 摘要保留的最近原文轮数 |
| CHAT_INPUT_TOKEN_BUDGET | 8192，受模型实际窗口约束 |
| CHAT_OUTPUT_MAX_TOKENS | 2048 |
| CHAT_SINGLE_INPUT_MAX_TOKENS | 4000，且最多 8000 字符 |
| CHAT_TOKEN_RESERVE | 1024 |
| MEMORY_SUMMARY_TRIGGER_TOKENS / MESSAGES | 6000 / 12，仅 legacy_v1，任一满足且有可压缩旧轮次 |
| MEMORY_COMPACTION_TRIGGER_MESSAGES / BATCH_MESSAGES | 15 / 5，仅 three_level_v1，当前 Schema 固定值，不能改成其他数字 |
| MEMORY_SUMMARY_MAX_TOKENS / TIMEOUT_SECONDS | 512 / 5 |
| CHAT_TOTAL_TIMEOUT_SECONDS / RUN_LEASE_SECONDS | 120 / 150 |
| REDIS_CONNECT_TIMEOUT_SECONDS / SOCKET_TIMEOUT_SECONDS | 1 / 1 |

启动时校验数值关系及模型窗口；本机 MySQL 与 Docker Redis 客户端在应用创建时配置，连接按需建立并在 lifespan 关闭时释放。MySQL 使用连接有效性检查与短事务；Redis 异常最多一次读尝试后回源，不把网络抖动串成多次等待。进程内测试使用可注入的存储与模型适配器；MySQL/Redis 集成测试使用独立测试库和键前缀。

首版日志记录 request_id、run_id、conversation_id、缓存命中/未命中、计数方式、上下文估算大小、摘要状态与耗时、首文本耗时、总耗时、供应商返回的 token 使用量、终态与错误类型。不得记录模型密钥、完整对话、完整提示词或可识别个人的摘要。

后续增加聚合统计：缓存命中率、回源率、摘要失败率、完成率、连接中断率、重复提交拦截次数和 P50/P95 延迟；首版不提供指标采集平台。PRD 中 8 秒 P95 为后续测量目标；长回答和摘要轮次单独统计，不能以当前设计承诺所有生成在 8 秒内结束。

## 11. 验证与验收场景

| 场景 | 必须观察到的结果 |
| --- | --- |
| 真实多轮聊天 | “我叫小明”后追问“我叫什么”，请求模型的上下文包含本会话事实 |
| 刷新/后端重启 | 会话与已完成消息可从 MySQL 恢复；Redis 为空也能继续 |
| 会话隔离 | 新会话不带旧摘要；初始输入只含本会话，私人检索另受显式范围授权 |
| 跨用户读取 | 会话、消息、run 快照均返回 404，且不先读取其他用户缓存 |
| 未授权身份输入 | 请求体 user_id、history、system_prompt 被拒绝，非开发环境不接受演示头 |
| 重复请求 | 相同逻辑请求仅有一个 run、两条消息和一次生成；返回恢复信息 |
| 幂等键误用 | 相同 client_request_id 不同文本返回 409 |
| 同会话并发 | 只接受一个有效运行；不同会话可独立完成 |
| Redis 过期/断连/重启 | 回源 MySQL，身份和并发约束依然有效 |
| 缓存版本过旧/JSON 损坏 | 丢弃并重建；不会把重复或旧上下文加入本轮 |
| 记忆窗口 | 只读取最近完整轮次，当前输入仅出现一次，不含 failed/interrupted 轮次 |
| token 超限 | 先移除最旧完整轮次，仍超限则明确报错；不截断当前问题 |
| 摘要成功 | 保留近期 4 轮，推进覆盖序号，MySQL 原文完整保留 |
| 摘要失败/版本冲突 | 不推进覆盖序号，仍可使用近期原文聊天 |
| SSE 分块与错误 | 中文跨字节、CRLF、心跳和多行 data 可解析；事件 type 一致；错误不被吞掉 |
| 上游鉴权失败/超时/断流/长度截断 | 无成功 done；保存可用部分并标 failed，不自动再次生成 |
| 流结束与数据库提交 | 只有最终事务成功后产生 done；提交失败明确返回错误 |
| 浏览器停止/切换 | 旧请求终止或进入可恢复状态，不覆盖新会话界面 |
| 进程被终止/租约过期 | 到期运行回收为 interrupted，新请求可接受，旧 worker 无法再提交 |
| done 丢失 | 快照恢复已提交完整回答，不产生重复消息或调用 |

自动化验证包含服务层单元测试、API/SSE 测试、独立 MySQL/Redis 集成测试和前端交互测试。模型单元测试用可注入的流式适配器模拟错误；真实模型另做少量显式启用的联调，不在每次测试中产生外部费用。
