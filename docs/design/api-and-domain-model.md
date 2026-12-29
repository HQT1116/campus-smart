# API 与领域模型

## 通用约定与身份

FastAPI 路由负责参数、身份依赖和协议转换，领域规则在 services，存储在 repositories，LLM/Embedding/Redis/向量库/MCP 在 adapters。外部 API 前缀 `/api/v1`，JSON 使用 snake_case，成功/错误采用 `{data,error,request_id}`；错误至少 code/message/request_id，可附安全 details。Schema 拒绝未知业务字段，不能将自由文本驱动状态机。

开发环境从 `X-Demo-User-Id` 取得演示身份（缺省 demo-user），仅允许1–64位 ASCII 字母、数字、下划线、连字符；不信任正文 user_id。非 development 返回 AUTH_REQUIRED/401，正式账号/登录未实现。私人会话、run、消息、预览和记忆在读取/操作时校验归属；不存在和越权统一404。公共知识库目前没有按上传者隔离的 ACL。

通用状态：参数400、身份401、资源404、冲突409、依赖/模型故障通常503；没有所有超时一律504的约定。SSE 已开始后以 error 事件结束，不改 HTTP 状态。health 是存活探针，不能代表依赖就绪。

## HTTP 总表

下表省略 /api/v1；UUID 路径由 Schema 校验。字段定义以 backend/app/schemas 与路由实际响应为准，OpenAPI 只覆盖公开 HTTP，内部模型/MCP 协议另见模块设计。

| 方法与路径 | 关键输入 | 行为与响应 |
| --- | --- | --- |
| GET /health | 无 | data.status=ok，仅存活 |
| POST /conversations | 可选 title | 本人新会话 |
| GET /conversations | page=1,page_size=20（最多100） | 本人分页会话 |
| GET /conversations/{id}/messages | limit=50（最多100）,可选 before_seq | 本人消息及安全 metadata/工具/记忆活动 |
| POST /chat/stream | conversation_id,client_request_id,message,answer_mode | POST SSE，一个父运行 |
| GET /chat/runs/{id} | 无 | 本人运行、消息和恢复投影，只读 |
| POST /intent/route | conversation_id,message | 仅路由决策，不创建消息/运行/业务 |
| GET /venues | 无 | 公共场馆 |
| POST /venues/{id}/availability | date | 合法日期的时段状态 |
| GET /reservations | 无 | 本人最近预约，最多100 |
| GET /bills | 无 | 本人最近账单，最多100 |
| POST /reservations/preview | venue_id,date,start_time,end_time,可选 conversation_id | 完整预约快照 |
| POST /bills/preview | bill_type,amount,due_date,可选 conversation_id | 完整账单快照 |
| POST /reservations/confirm | preview_id,confirmed,idempotency_key | 幂等确认预约 |
| POST /bills/confirm | 同上 | 幂等确认账单 |
| GET /business/previews | 可选 conversation_id | 本人预览列表 |
| GET /business/previews/{id} | 无 | 本人预览及已提交结果 |
| POST /business/previews/{id}/cancel | 无 | 取消待确认预览，不撤销已确认结果 |
| GET /knowledge/documents | 无 | knowledge_base_revision 和资料版本状态 |
| POST /knowledge/documents/upload | multipart file/source_key/title/可选 source_url | 成功201，导入状态；可带 Idempotency-Key |
| GET /knowledge/imports/{key} | UUID 幂等键 | 原请求收据，不重放导入 |
| GET /knowledge/chunks/{id} | 无 | 启用公共资料已发布/退役片段，无本机路径 |
| GET /memories | kind,page,page_size,可选 conversation_id | 本人情景/全局偏好分页 |
| GET /memories/{id} | 无 | 本人详情和来源信息 |
| PATCH /memories/preferences/{key} | value,expected_version；UUID Idempotency-Key | 更正偏好，开放 snake_case 类别 |
| DELETE /memories/{id} | expected_version；UUID Idempotency-Key | 删除长期记忆，不删消息 |

聊天 message trim 后非空、最多8000字符；conversation_id/client_request_id 为 UUID，未知字段拒绝。工作台固定 auto，服务端为旧客户端保留 chat/knowledge/tools/auto，字段缺省仍为 chat。每会话只允许一个活动 run，(conversation_id,client_request_id) 唯一；v2 指纹含会话、模式和规范化文本，同 key 不同正文冲突。重复已完成请求恢复结果，不再请求模型或工具。

业务 confirmed 必须严格布尔 true；key 为1–64位 `[A-Za-z0-9_-]`，不是强制 UUID（前端使用 UUID）。输入金额单位元，正数不大于100000、最多两位小数，类型 facility_fee/utilities/other；可信运行输出 amount_cents 为整数分，SQL 使用 Numeric(12,2)。日期按 Asia/Shanghai 禁止过去，预约只有18:00–19:00、19:00–20:00固定时段。preview 10分钟有效；字段变更要新预览。

上传 source_key 为1–191字符且以字母/数字开头，只含 ASCII 字母数字、/、_、-、.；title 1–200字符，source_url 最多2000，只允许带 hostname、无凭据的 HTTP(S)。这里只校验 URL 语法，服务不主动抓取该 URL。平台本地可省略上传 key，工作台始终发送；MCP 转发要求 UUID key。相同 key 同请求恢复收据，key 被不同内容使用冲突；新版本重导入使用新 key。

记忆 kind 为 episodic/preference，默认 page=1/page_size=20，上限100。带 conversation_id 返回该会话情景与全局偏好；未带范围的管理查询遵循本人权限，前端无会话时只请求 preference。PATCH 类别 key 1–64位 snake_case，value 1–80字符并限制敏感类别；expected_version 与幂等正文冲突返回409。模型内部检索不是这些管理 API。

## SSE 与历史版本

所有事件必须 event 名与 JSON type 相同，带合法 conversation_id/run_id 和递增 event_seq。心跳注释不参与业务序列。accepted 绑定持久消息，message_delta 是文本增量；tool_start/tool_result 只有安全摘要，error 与 done 互斥。done 仅在回答成功持久化后产生，EOF 本身不算完成。

| 事件族 | 用途 |
| --- | --- |
| accepted/message_delta/error/done | 运行绑定、文本、失败与完成 |
| routing_result/agent_start | 决策与实际分派，不能互相冒充 |
| retrieval_result/academic_result | 本轮来源状态与证据投影 |
| tool_start/tool_result | 工具名、调用ID、状态、耗时、安全错误 |
| orchestration_start/task_* | M1 计划与任务 |
| round_*/agent_step_*/planner_* | M2a 批次、步骤和复评 |
| memory_status/memory_activity | 记忆维护/读取数量与安全状态 |

完整字段及转换分别见 [聊天](chat-and-memory.md)、[编排](planner-react-orchestration.md)、[记忆](three-level-memory.md)、[学术](academic-agent.md)。前端按协议解码；字段/状态无效必须报错，不能按未知字段默认成功。中断后 GET 历史和 run，不自动重复 POST。

消息 metadata 版本：v1=旧 knowledge；v2=四域单目标 auto；v3=M1；v4=M2a；v5=支持学术的统一包装。v5 execution_kind 为 single/independent_parallel/planner_loop，state 保持分支类型；学术开关启用后所有新 auto 写 v5，旧版字段仍严格。显式普通聊天可为 null。工具和记忆活动由审计读取投影，不任意塞入引用 metadata。

## 领域模型与事实边界

| 分组 | 模型与职责 |
| --- | --- |
| 聊天 | Conversation（归属/版本/工作边界）、Message（seq/角色/状态/metadata）、ChatRun（幂等/租约/终态） |
| 知识库 | KnowledgeBase/KnowledgeDocument/KnowledgeVersion/KnowledgeChunk/KnowledgeImport：逻辑资料、活动版本、内容/流水线指纹、顺序位置和来源 |
| 工具与步骤 | ToolCall：参数摘要、状态、task_id/step_no；AgentStep：一次 ReAct 动作及安全观测摘要 |
| 模拟业务 | Venue、BusinessDraft、BusinessPreview、Reservation、Bill、BusinessEvent |
| 长期记忆 | MemoryUserState、MemoryCompaction、MemoryRecord、MemoryOperation、MemoryAccessAudit、MemoryProfileJob |

业务 key 保存在预览，与结果和事件同事务；结果通过 preview_id 关联，不另存一份 key。草稿是槽位状态，预览是不可变待确认快照，预约/账单才是提交结果。预览不能充当时段锁，取消预览不能撤销结果。

知识库 SQL 是版本和权限事实，Chroma 只是可重建检索索引；新向量可读并核验后才切换活动版本，失败不覆盖旧版。归档原件/parsed 正文用于来源和重建，不只保存向量。公共索引和私人记忆索引必须分离。启用 MCP 时公共库由 Knowledge Server 唯一打开，平台不双持有本地 Chroma。

记忆压缩先提取、索引、核验再激活 SQL 和推进工作边界；索引失败不能造成原文不可见。人工更正、删除和版本由 SQL 约束，检索交付前再核验，不能让过期向量绕过删除或权限。

当前没有 User 账号表、通用 AuditEvent 总线或真实支付表。不同领域审计分别持久化，不代表已实现全站审计查询后台。

## Alembic 与升级

数据库结构仅通过迁移变更，应用启动不 create_all。当前源码 head：`0009_knowledge_import`；完整链：

| revision | 增量 |
| --- | --- |
| 0001_chat_memory | 会话、消息、运行 |
| 0002_rag | 公共知识库、版本、片段 |
| 0003_tool_calls | 工具审计 |
| 0004_business | 模拟业务、草稿、预览和事件 |
| 0005_tool_task_id | 多任务工具关联 |
| 0006_agent_steps | 步骤审计及 step_no |
| 0007_three_level_memory | 工作边界、情景/偏好、操作和访问审计 |
| 0008_profile_memory | 跨会话画像任务与关联 |
| 0009_knowledge_import | 导入幂等键/请求指纹与状态收据 |

即使关闭新功能，新 ORM 也可能读取新列；升级前备份，核对 current 后执行 upgrade head，不以文档中的历史本机状态替代实际查询。0009 的文件名带 idempotency，revision 不带。恢复和回退保留读取旧 metadata 的代码与表结构；已有新版记录时不能直接换成不识别它的旧客户端。

命令统一见 [运行手册](../deployment.md)。迁移测试的固定旧 head 断言与真实服务故障应分别报告，不能修改历史迁移来让文档看似一致。
