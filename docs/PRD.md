# 校园智能服务平台 PRD

**2026-12-21 MCP实现增量：四领域Server（场馆、账单、知识库、论文）、应用内ToolGateway和第五个academic_agent已接入，默认关闭。** 学术首版仅检索、摘要阅读和摘要对比，单目标auto/M1/M2a、路由v2/metadata v5、前端来源与恢复已实现；旧协议保持严格。见 [实施记录](implementation-mcp.md)、[MCP设计](design/mcp-tools.md)、[学术设计](design/academic-agent.md) 和 [总计划](superpowers/plans/2026-12-21-mcp-tools.md)。后文旧范围按历史阶段阅读。

2026-12-21用户追加画像规则已纳入本轮实现：同一用户跨会话每累计五次成功情景摘要，独立参考25条原文提取画像。偏好类别开放、允许空结果、相同值不重复写入；仍由模型自动总结，不询问用户。见 [画像设计](design/profile-memory-cadence.md)。源码head为0008_profile_memory，现有库本轮未迁移；MCP已在后续增量实现。

2026-12-21此前记忆阶段收尾：用户决定保持当前实现，记忆质量和规模优化暂缓，不作为MCP前置任务。原MCP准备已由本轮技术设计和开发计划接续；当时内部工具尚未MCP化；当前范围见开头增量。见 [交接](HANDOFF.md)、[收尾核查](audit-memory-handoff-2026-12-21.md) 和 [准备历史](superpowers/plans/2026-12-21-mcp-tools-next-session.md)。

**三级记忆已实现，默认关闭。** 未压缩completed消息达到或超过15条，严格取最早5条，经LLM摘要、私人向量索引核验和最终SQL提交后退出工作记忆，MySQL原始历史保留。偏好由模型自动总结，无需询问；允许为空，与已有画像一致时不重复写入、创建版本或向量化。Planner/四专业Agent初始只见未压缩原文，情景和偏好必须主动检索。见 [技术方案](design/three-level-memory.md)、[开发计划](superpowers/plans/2026-12-17-three-level-memory.md) 和 [实施记录](implementation-three-level-memory.md)。历史不得授予权限、代替实时查询或明确确认；私人记忆与公共RAG隔离。

2026-12-17 M2a代码已实现：Planner规划/分配→分批并行→批后复评/有界重规划→最终合并，四类子Agent采用统一结构化ReAct协议。默认关闭新策略，业务预览仍由用户独立确认；验证和限制见 [实施记录](implementation-planner-react.md)。

## 产品目标

为学生提供统一的智能客服入口，支持校园资料问答、场馆查询与模拟预约、账单查询与模拟创建；本轮已加入可选论文检索和摘要辅助阅读。后端使用FastAPI，前端使用Vue 3；Agent理解请求，RAG/论文工具提供有来源的资料，业务工具执行受控模拟操作。

## MVP 范围

首版完成演示用户的对话、RAG问答、多轮记忆、场馆查询和模拟预约、账单查询和模拟创建。写操作先预览、用户明确确认，过程可追踪。首版后已实现M1/M2a及三级记忆，代码默认关闭；四领域MCP和arXiv摘要检索已实现，默认关闭，真实上游/模型质量待验。正式认证、真实校园系统和高并发优化仍后置。

## 实现状态

截至 2026-12-17（各阶段验证日期见对应记录）：

- 阶段 5：已实现 SQL 模拟业务、多轮草稿、不可变预览、按钮确认、取消/过期、幂等写入、时段冲突保护及结果恢复；真实浏览器、专用 MySQL/Redis 已通过。2026-12-15 真实模型多轮预览、文字不确认、独立确认、幂等隔离及结果自然语言查询通过，最终回复标记泄漏已修复并复验，见 [在线记录](implementation-online.md) 与 [业务记录](implementation-business.md)。

- 已完成：聊天与记忆模块，包括会话/消息/运行持久化、SSE 流式问答、Redis 近期上下文缓存、滚动摘要和断线恢复。实施记录见 [implementation-chat.md](implementation-chat.md)。
- 阶段 6 主线：默认镜像构建、RAG/Embedding/Agent 配置与数据卷、空卷迁移及全栈运行、nginx SSE、业务确认和重建恢复验收通过；专用真实 MySQL/Redis 两项自动化通过。可选 PDF/本地重排镜像和另一台实体机器验收单列；真实在线增量见 [在线记录](implementation-online.md)，交付边界见 [交付记录](implementation-delivery.md) 与 [运行手册](deployment.md)。
- 阶段 4：已接入受控查询、权限、Schema、审计、预算和前端恢复；真实供应商查询/预览 function calling 及最终回复修复后的在线复验通过，确认由独立用户 HTTP 操作授权，见 [工具记录](implementation-tools.md) 和 [在线记录](implementation-online.md)。
- RAG：3A/3B/3C 已实现与回归；真实文本/扫描 PDF、本地重排已有记录，2026-12-15 真实在线改写、混合检索/重排引用回答、重启后的实时检索无降级通过。正式质量测评与优化后置，见 [RAG 记录](implementation-rag.md) 与 [在线记录](implementation-online.md)。
- 已实现、默认关闭：arXiv 元数据/摘要检索与学术Agent；真实统一认证未实现。多 Agent M1 已实现并通过自动化，默认关闭；M2a跨批依赖已实现；M2b同批任意DAG与同域多笔预览继续后置。

2026-12-16 意图识别与自动路由：已按用户确认方案实现独立决策接口，单意图返回一个目标 Agent，多意图返回多个目标 Agent，不确定时返回澄清。定向测试和真实模型 7 个功能场景通过，完整验证记录见 [路由实施记录](implementation-intent-routing.md)。四专业 Agent 与可选 auto 已接入，多 Agent M1 见下文，默认关闭。具体契约见 [路由设计](design/intent-routing.md)。

2026-12-16 专业 Agent 增量：四专业 Agent 统一封装、单意图执行与聊天/前端 auto 已实现，验证见 [实施记录](implementation-specialist-agents-auto.md)。该历史阶段多意图提示拆分；后续 M1 已实现，由独立开关启用。见 [专业 Agent 与自动聊天设计](design/specialist-agents-and-auto-chat.md) 和 [实施计划](superpowers/plans/2026-12-16-specialist-agents-auto.md)。

## 核心场景

1. 用户询问体育馆预约规则，系统从知识库检索并返回答案和来源。
2. 用户请求预约场馆，系统追问缺失的场馆、时间等槽位，生成预览，确认后创建预约。
3. 用户请求创建账单，系统展示金额和截止时间预览，确认后生成幂等的模拟账单。
4. 学术开关启用后：用户检索某主题论文，学术Agent返回真实论文与版本来源，依据摘要解释或对比；摘要缺失信息明确说明。

## 功能需求

2026-12-16 独立路由接口 POST /api/v1/intent/route 使用 general/knowledge/venue/billing 四类意图，严格简单表达规则 + 一次 LLM 多标签分类。返回 single_agent/multi_agent/clarification 和目标 Agent，不执行 Agent，不改变现有聊天模式、业务确认或幂等。开关 INTENT_ENABLED 默认 false；复用 LLM 配置，初始门槛 0.70 尚未正式校准。

- 会话：创建、列出、读取会话和消息；Redis 保存近期上下文，MySQL 保存完整消息。
- RAG：支持 Markdown/TXT/PDF 导入、哈希去重、版本标记、结构切片、可配置查询改写、Dense/BM25 召回、RRF、重排及相邻片段；答案引用可追踪来源，证据不足时说明资料不足。
- 场馆：场馆列表、时间段可用性、预约预览和确认；缺少槽位时追问；确认使用幂等键。
- 账单：账单查询、创建预览和确认；校验金额、类型和截止时间，并记录审计。
- 意图路由：识别一个或多个明确意图，生成受类型约束的单 Agent、多 Agent 或澄清决策。路由不授予工具和写权限，不把多意图等同于歧义；专业 Agent 与多 Agent M1 已实现，默认关闭；M2a已支持跨批依赖，同批复杂DAG后置。API、目录与算法见 [设计](design/intent-routing.md)。

### 专业 Agent 与单意图 auto（已实现）

- general_agent 复用普通聊天，knowledge_agent 复用带来源的 RAG，venue_agent/billing_agent 分别限制场馆/账单工具；统一执行协议和错误，服务端注册表不可由用户或模型修改。
- 聊天增加可选 answer_mode=auto，默认仍 chat；在同一个幂等运行内先分类、再单目标执行。显式 chat/knowledge/tools 保持兼容，前端不先请求独立路由接口。
- 路由澄清时正常追问；多意图在 MULTI_AGENT_ENABLED=false 时提示拆分；开启后按PLANNER_LOOP_ENABLED选择M1或M2a。两者分别标记 needs_clarification/needs_split。
- 缺日期等业务槽位交由对应 Agent 追问并合并既有 SQL 草稿。auto 可以生成业务预览，不能通过文字确认创建预约/账单。
- SSE 与历史/快照恢复所选能力、执行状态、来源及预览引用。分类故障、目标不可用和执行失败返回结构化错误，不默默改派通用聊天。
- 该单目标阶段只执行一个目标；多 Agent 任务拆分、并发、部分失败和汇总已在后续 M1 实现。单意图详细状态与接口以 [技术设计](design/specialist-agents-and-auto-chat.md) 为准。

### MCP与学术增量（已实现，默认关闭）

- 按venue/billing/knowledge/academic提供四个独立MCP Server入口，使用Streamable HTTP；平台通过应用内ToolGateway及MCP Client调用。源码CLI已提供，安装/配置与四进程启动见实施记录；现有Compose未加入四Server。
- 首批工具共九项：原六项业务工具、knowledge_search、search_papers、get_paper。网关管理准入/角色任务白名单/预算/审计，Server最终校验身份、资源归属与领域规则，缓存按领域管理。
- 服务端可信票据隔离每次调用，不接受模型声明user_id；远端发现不自动授权。预览无自动重试，业务最终结果仍由独立HTTP按钮确认和幂等创建。
- 新academic意图映射academic_agent，仅使用论文两工具，首版arXiv检索/摘要阅读/摘要比较；不下载解析PDF、不建论文向量库。保持chat/knowledge/tools/auto四模式，学术由auto进入。
- 五类路由用schema_version=2，新auto学术能力用metadata v5及论文来源，原v1–v4严格兼容。M1最多4任务、五目标needs_split；M2a最多5目标跨批推进，保持每批4/总8/并发2等原预算。
- 新增academic_result及v5论文证据投影，来源持久化恢复；GET不重放检索。权限/参数/上游故障、缓存限流、预算取消、预览响应丢失和旧历史恢复均为验收项。
- 详细字段、时限、配置及执行顺序见 [MCP设计](design/mcp-tools.md)、[学术设计](design/academic-agent.md) 与 [计划](superpowers/plans/2026-12-21-mcp-tools.md)。

## API v1

### 三级记忆增量（已实现，默认关闭）

2026-12-21统一检索已实现：模型主动调用retrieve_memory，选择semantic/keyword/time/hybrid/list，自行生成query/rewritten_query、关键词、带时区时间范围/时间点、角色/本人范围、limit及返回字段。混合检索合并向量与关键词候选、去重/RRF排序；time/keyword/list支持精确分页，过多返回部分字段/结果及明确提示。语义只覆盖已有情景/偏好向量及情景来源展开，不虚称全库原文逐消息向量；候选数不等于全部匹配数。私人检索与15/5工作记忆边界不变，旧工具解析兼容，统一模型入口按 [设计与验收](design/unified-memory-retrieval.md) 实施，实测结果见 [实施记录](implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)。

2026-12-21原始对话条件查询已支持关键词、时间、角色、本人范围与分页；其执行能力纳入统一工具，新模型不再需要分别选择多个搜索入口。原契约见 [原始对话条件查询](design/three-level-memory.md#66-通用原始对话条件查询2026-12-21-范围修正)。

2026-12-21较早首问纠错保留search_memory(mode=conversation_start)兼容路径，精确定位当前会话首个归档批次；新模型不展示此旧入口，顺序查询使用retrieve_memory(list)。语义相关不能证明最早，缺少依据不得冒充首问；无默认长期注入，旧契约见 [会话起点检索](design/three-level-memory.md#65-会话起点检索2026-12-21-首问纠错)。

2026-12-20已实现：Planner和专业Agent可在主动检索到本人情景摘要后，通过内部只读read_memory_source回查该条摘要对应的5条原始消息。首次只提供工作记忆；回查要求同消费者本轮命中、SQL归属/有效状态/来源复核，按条分页与长度/次数/超时限额，超长原文明确标记片段，历史原文不能作业务授权或校园事实证据。新增read_source安全活动供SSE/历史恢复展示，界面显示“查看历史原文”；不新增任意历史读取接口、不修改归档边界，技术契约见 [来源回查](design/three-level-memory.md#64-情景来源原文回查2026-12-18-增量)。

新增本人长期记忆列表/详情、偏好更正和记忆删除接口；更正/删除带版本与幂等键。自动偏好不询问用户，允许为空，相同规范化值不重复更新；用户可主动管理。新增memory_status SSE与历史/run快照的memory_activity安全活动字段，不返回检索词或命中正文，不改变metadata v1–v4。retrieve_memory/read_memory_source及旧兼容搜索均是内部能力，不新增可伪造身份的聊天搜索API，尚无MCP封装。完整字段、权限/错误与生命周期见 [三级记忆技术方案](design/three-level-memory.md#9-管理-api活动与前端)。

### 多 Agent 增量（M1 已实现，默认关闭）

用户已选定由核心 Planner Agent 分配多意图任务，服务端调度独立子任务并行执行；一个子任务失败时保留其他成功结果，并明确标注失败事项，用户停止时取消整轮。完整契约见 [多 Agent 技术设计](design/multi-agent-orchestration.md)，代码任务见 [实施计划](superpowers/plans/2026-12-16-multi-agent-orchestration.md)。

首个代码阶段 M1 支持 2–4 个独立任务、每个专业 Agent 最多一个、默认并发 2；计划须覆盖全部路由目标。遇到条件、跨任务依赖或同类多笔预览时提示拆分，本轮不执行子 Agent。M2a按新设计分批引用结构化结果并评估/重规划；M2b再做同批复杂DAG和同域多预览。独立路由接口与四种 answer_mode 不变，不增加客户端规划权限。

部分成功使用父 run completed / aggregate_status partial_success，保留成功答复、资料来源和真实预览；失败事项有明确安全提示。所有子任务失败或规划协议无效是错误，不能当作成功。业务结果仍由用户逐项按钮确认，聊天不可批量确认。前端与历史须恢复每个子任务状态、来源、工具和已保存预览。

已新增默认关闭的 MULTI_AGENT_ENABLED、metadata v3、规划/任务 SSE 与审计 task_id，M1迁移为 0005_tool_task_id，当前源码 head 为 0008_profile_memory。本次检查发现现有开发库仍为 0007_three_level_memory，启动新代码前须备份并迁移；不能把历史阶段的 0007 迁移记录当作当前数据库状态。用户当前配置已开启M2a并反馈简单试用可用，正式验收范围见交接。旧 metadata v1–v4 保留兼容，v5 为当前增量协议。自动化已完成；开启新行为须先迁移运行库、部署前后端并设置开关。验证边界见 [实施记录](implementation-multi-agent.md)。

### Planner闭环与统一ReAct（M2a）

- 每批独立任务并行，批末由Planner读取已提交TaskReport评估全部用户目标；继续时只补未完成任务，最后由Planner合并回答。无进展、能力不足、需要用户信息/确认或预算耗尽时停止并保留成果。
- TaskReport分离execution_status与outcome，类型输出/证据/缺失事项可审计；后续任务只能绑定可信结构化输出，不能从自然语言答案提取金额或资源ID直接执行。
- 四专业Agent接统一ReAct协议；通用可直接finish，资料可有限多次检索，业务保持工具白名单。模型动作无完整思维链，身份/权限/预算和业务确认仍由服务端控制。
- 默认推荐最多3执行批、8任务、并发2，首规/复评至多4次，最终合并1次；具体配置/终止规则见 [新技术设计](design/planner-react-orchestration.md)。
- 新metadata v4、步骤/批次SSE、0006审计迁移与默认关闭PLANNER_LOOP_ENABLED均已加入代码；兼容v1–v3与M1策略。完整开发步骤见 [计划](superpowers/plans/2026-12-17-planner-react-orchestration.md)。

### 当前已实现的接口

阶段 5：preview 返回持久化 preview_id 和完整 fields；confirm 正文改为 preview_id/confirmed=true/idempotency_key，拒绝历史直接写入正文。新增本人预约、业务预览查询/取消。Agent 仅查询与预览，不注册确认工具。

当前契约：answer_mode 为 chat|knowledge|tools|auto，默认 chat。工具白名单共六项：list_venues、check_availability、list_bills、list_reservations、preview_reservation、preview_bill。模型能查询及保存草稿/预览，业务结果只能由独立 HTTP 明确确认创建；没有 confirm_* 模型工具。SSE tool_start/tool_result 携带安全状态，历史/快照从 SQL 审计恢复。详见 [Agent 编排设计](design/agent-orchestration.md)。

已实现的单目标auto阶段契约：answer_mode增加auto，仍默认chat；新增routing_result/agent_start SSE，auto done包含execution摘要，error保留结构化错误，终态通过快照恢复。单目标auto消息metadata使用schema_version=2，保留路由摘要、执行状态、嵌套资料来源及预览引用；旧knowledge metadata v1不变。该单目标阶段沿用幂等指纹v2且没有新增表/列或迁移；后续M1另增metadata v3和0005审计迁移，M2a新增v4/0006。独立intent/route仍只返回决策。单目标字段与错误见 [专业 Agent 与自动聊天设计](design/specialist-agents-and-auto-chat.md)。

以下 3A/3B/3C 开发增量按历史阶段记录，出现的“后续/待完成”仅指当时；当前实现状态以上文及 ROADMAP 为准。

2026-12-15 RAG 3C：增加有界多轮改写、BM25/RRF、Cross-Encoder 重排和同版本邻块扩展。保留单路配置；增强依赖失败按规则降级并通过现有 retrieval_result 的 degraded_steps 表达。需澄清时不生成校园事实，SSE 可附 needs_clarification。正式质量测评与门槛校准后置。

2026-12-08 RAG 3A 开发增量：聊天增加 answer_mode=chat|knowledge，默认 chat；新增 retrieval_result SSE 与持久化来源，done 增加回答状态及已引用来源。新增 GET `/knowledge/chunks/{chunk_id}` 读取启用公共资料的指定版本片段。资料由维护者本地导入，3A 支持 Markdown/纯文本，PDF 和混合检索分别后续验收；具体状态以实施记录为准。

2026-12-14 RAG 3B 开发增量：维护 CLI 增加 PDF，复用现有物理页码来源字段和 API，无新增端点或数据库结构变更。文本/扫描 PDF 通过真实 MinerU 解析与功能冒烟；混合检索、重排仍待 3C。

所有接口前缀为 `/api/v1`，JSON 使用 snake_case。开发环境使用固定演示用户上下文。错误响应包含 `code`、`message`、`request_id`。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 健康检查 |
| GET/POST | `/conversations` | 列出/创建会话 |
| GET | `/conversations/{conversation_id}/messages` | 查看消息 |
| POST | `/chat/stream` | SSE 聊天 |
| GET | `/chat/runs/{run_id}` | 查询生成状态并恢复已保存回答 |
| GET | `/memories`、`/memories/{memory_id}` | 本人有效长期记忆列表/详情，零模型调用 |
| PATCH | `/memories/preferences/{preference_key}` | 带expected_version和UUID Idempotency-Key的手动更正 |
| DELETE | `/memories/{memory_id}` | 带expected_version和UUID Idempotency-Key的长期记忆删除 |
| POST | `/intent/route` | 独立意图分类及目标 Agent 决策，不执行 Agent |
| GET | `/knowledge/chunks/{chunk_id}` | 读取启用公共资料的指定版本片段 |
| GET | `/venues` | 场馆列表 |
| POST | `/venues/{venue_id}/availability` | 查询空闲时间 |
| POST | `/reservations/preview` | 预约预览 |
| POST | `/reservations/confirm` | 确认预约 |
| GET | `/reservations` | 查看我的模拟预约 |
| GET | `/business/previews` | 读取本人预览，可按会话过滤 |
| GET | `/business/previews/{preview_id}` | 恢复预览和已确认结果 |
| POST | `/business/previews/{preview_id}/cancel` | 取消待确认预览 |
| GET | `/bills` | 查看我的账单 |
| POST | `/bills/preview` | 账单预览 |
| POST | `/bills/confirm` | 确认创建账单 |

SSE事件包括memory_status（安全记忆状态）、accepted、routing_result/agent_start（auto）、retrieval_result（knowledge 或 auto 资料目标）、`message_delta`、`tool_start`、`tool_result`、`error` 和 `done`，事件名与 JSON `type` 一致。聊天前显式创建会话，每次逻辑发送携带 `client_request_id`；同一会话一次只接受一个运行。断线后查询运行快照和历史，不自动重放生成。接口、状态及记忆规则详见 [聊天与记忆设计](design/chat-and-memory.md)。写接口必须由后端取得用户身份。

M1多目标auto还包括planning_start、plan_result、task_start、task_retrieval_result、task_result和task_error，局部失败后继续接收其他任务结果。M2a新增orchestration_start、批次、ReAct步骤、planner_review和synthesis事件，payload与顺序以 [新设计第11节](design/planner-react-orchestration.md#11-sse前端与兼容发布) 为准，部署兼容v4的前后端后由服务端按开关选择策略。

## 数据与非功能要求

- MySQL 使用本机已安装的服务，保存会话、消息、聊天运行、会话摘要、知识库文档/版本/片段、业务草稿/预览/结果和审计。当前保存演示 user_id 归属，没有 User 表或正式认证。
- Redis 复用已有可达实例，通过 REDIS_URL 配置；当前工作区使用已有 Docker Redis。新策略仅缓存未压缩completed原文，legacy仍缓存近期消息和摘要，可从MySQL重建；论文上游共享限流已实现，后台任务队列尚未实现。整套 Docker Compose 是可选替代方式。
- Chroma 保存可重建的知识库向量索引及过滤元数据，片段事实正文和发布状态以 MySQL 为准；私人情景/偏好采用独立目录/集合，SQL记录为权限和生命周期事实源。开发阶段使用本地持久化目录。
- 私人资源进行 user_id 级权限检查；写操作幂等、可审计。
- 普通问答目标 P95 小于 8 秒（受模型服务影响），目前未做统计验收；功能小样本耗时不能视为 P95 达标。工具错误返回结构化信息。

## 验收标准

RAG 答案含来源；多轮预约保留槽位；未确认不产生写入；重复确认不会重复创建；用户不能访问其他用户数据；测试覆盖正常、校验、权限、超时和重复写入。

## 后续规划

独立路由、四专业Agent、单意图auto、M1/M2a和记忆均已实现，默认配置与本机状态分开记录。当前推进四领域MCP与arXiv摘要学术能力，代码已实现，自动化与启用边界见实施记录。M2b、三路融合、复杂动态Orchestrator、统一认证、异步任务、论文全文和独立Chroma服务继续后置；正式认证先于公开部署，正式质量测评与优化单列。
