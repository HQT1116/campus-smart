# 新会话开发交接

**2026-12-21最新：四领域MCP与学术Agent已实现，默认关闭。** 四独立进程、平台内网关、知识库远程检索/原文、论文公共缓存/共享限流、academic_agent、五意图路由v2/metadata v5、前端引用与恢复均已接入。先读 [实施记录与启动步骤](implementation-mcp.md)、[MCP设计](design/mcp-tools.md)、[学术设计](design/academic-agent.md)、[开发总计划](superpowers/plans/2026-12-21-mcp-tools.md)。本轮未改真实.env、迁移开发库、重启服务、调用付费模型或真实arXiv、提交/推送。后端全量/前端测试及构建的最终证据以实施记录为准；下方旧阶段数字仅是历史。

**同日后续画像增量：用户要求每五次成功情景摘要提取一次画像并开放偏好类别。** 已按 [画像设计](design/profile-memory-cadence.md) 与 [开发计划](superpowers/plans/2026-12-21-profile-memory-cadence.md) 实现：跨会话按本人累计，独立持久化任务、25条原文、空结果去重、失败恢复、profile安全活动和新类别管理。当前源码head改为0008_profile_memory；本机库此前为0007，本轮未迁移/改.env/重启/调用付费模型。启动新代码前需先备份并迁移。下方711项等属于较早收尾证据，新增验证见 [实施记录](implementation-three-level-memory.md)。MCP已在后续增量实现；记忆检索质量/规模优化继续暂缓。

画像增量最终验证：后端734 passed/8 skipped/13 warnings（238.19秒），前端52 passed，类型检查/生产构建、Compose配置、源码head0008、本轮17份Markdown本地链接及diff检查通过。新增画像真实临时Chroma写入/核验/本人召回与隔离通过；未调用付费模型、未新增独立真实MySQL/Redis或浏览器验收。

**此前记忆收尾目标：保持当前能力，下一模块MCP。** 记忆质量/性能改进仍后置，不作MCP前置任务。原 [准备计划](superpowers/plans/2026-12-21-mcp-tools-next-session.md) 已由本轮四Server设计和分阶段计划接续；[记忆收尾核查](audit-memory-handoff-2026-12-21.md)的应用验证仍仅属于当时阶段。

本轮收尾复验：后端 **711 passed/8 skipped/12 warnings，207.29秒**；前端 **50 passed**；vue-tsc/Vite构建、Compose配置、源码Alembic heads（0007）、7项配置默认值对照、36份Markdown本地链接及diff检查通过。未新增真实模型、独立MySQL/Redis或浏览器验收，详情见收尾核查。此次只改文档，不改应用行为、真实.env、现有数据库/索引，不重启、不提交。

上一次功能实现验证（统一记忆检索）：后端711 passed/8 skipped/12 warnings（202.50秒），前端50 passed，vue-tsc/Vite构建、Compose配置、diff及15份文档本地链接检查通过。本轮收尾已另复验，见开头；跳过为独立MySQL/Redis测试配置和Windows符号链接。真实LLM决策/分类质量及大规模MySQL性能未验，命令与细节见 [实施记录](implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)。

最新增量：统一retrieve_memory已实现，模型自主选择semantic/keyword/time/hybrid/list，生成改写、关键词、时间点/区间、范围、角色、条数及字段投影。SQL精确模式支持全部本人保留原文批量分页，混合采用RRF；语义原文仅来自有效情景来源消息。统一结果区分total_matches/candidate_count、完整/省略/截断和分页覆盖。Planner及专业ReAct均接入，旧搜索/查询只保留解析兼容。每消费者4次/父run8次、8000 UTF-8估算字节、5秒；MEMORY_RETRIEVAL_*均有默认值，召回决策输出默认768（显式旧256须自行调整）。无新HTTP或迁移，未改真实.env、重启、修改现有索引或调用付费模型。先读 [统一设计](design/unified-memory-retrieval.md)、[执行计划](superpowers/plans/2026-12-21-unified-memory-retrieval.md) 与 [实施记录最新节](implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)，最终验证结果以该节为准。

同日较早增量：用户明确首问只是例子，先实现query_chat_history批量原文查询，默认20条/3秒及MEMORY_HISTORY_*配置。此工具继续兼容，当前模型能力入口/默认条数/配额以开头统一设计为准，不把旧配置用于retrieve_memory。旧契约见 [6.6](design/three-level-memory.md#66-通用原始对话条件查询2026-12-21-范围修正)；下方首问纠错也属于更早兼容能力。

更新日期：2026-12-21，Asia/Shanghai。**三级记忆、路由、四专业Agent、M1与M2a均已实现，含来源回查和统一检索；会话起点模式作为兼容保留。** 工作区D:/study file/实习文件/校园智能服务平台；当前源码 head 为 0008_profile_memory，实际检查现有库仍为 0007_three_level_memory，加载新代码前需备份并迁移。迁移时开关关闭，随后用户自行开启；上次只读核实触发/批次为15/5，旧冲突已消除。本次收尾不重新读取.env或现有库。配置/完整请求预算见 [实施记录](implementation-three-level-memory.md)。开发者未改真实.env、未重启、未调用付费模型，全部未提交改动保留。

2026-12-21首问纠错：只读核查用户最新“第一个问题”运行，搜索/回查成功但读到seq16/21–24；首条问候及seq3归并排序原始问题仍在首个有效情景。已先更新 [技术方案6.5](design/three-level-memory.md#65-会话起点检索2026-12-21-首问纠错)，再失败测试实现search_memory(mode=conversation_start)，只按当前服务端会话定位expected_cursor=0首批，成功审计后再由Agent主动回查。无语义排名、自动关键词注入、新环境字段或迁移；首批不可用不得改用后续批次。原文保留conversation_start标识，复核时再次验证；回答规则区分问候与实质问题。真实数据只读验证命中1–5，默认输出包含seq1/3，seq4长回答明确截断。该验证零LLM/Embedding/索引写入/新审计；真实模型决策质量需运行后端加载后另验。完整测试证据见实施记录最新节。

2026-12-20来源回查：按用户要求先补 [技术方案6.4](design/three-level-memory.md#64-情景来源原文回查2026-12-18-增量) 和 [开发计划](superpowers/plans/2026-12-18-memory-source-read.md)，再实现read_memory_source。Planner及四专业Agent先search_memory命中情景，随后由同消费者在同父run主动读取该情景来源5条原文；SQL复核归属/有效版本/快照/committed来源hash/归档边界，交付前再次复核。默认单次2400 UTF-8估算字节、2次/消费者、4次/父run、3秒，过长原文明确标记片段。读取只用SQL，不调用Embedding；初始仍仅工作记忆，原文不成为业务证据/绑定/确认。SSE/历史只显示“查看历史原文”的状态与数量。配置都有默认值；测试临时进程覆盖触发值为15，未改真实.env。验证结果及真实模型未验范围见实施记录最新节。

2026-12-18最新专项核查：本机已3批committed、3条active情景、0条偏好，游标0→5→10→15；私人Chroma三条正文/哈希/版本及1024维向量与SQL一致，本机管理GET返回3条。原失败首批第3次尝试已成功，不能继续当成pending。实际主动检索审计仍有10次统一降级，无真实成功记录；离线复现长工作历史请求9290>8192，已修为裁剪可选旧历史后8102，保留快照/当前问题和具体错误码，同时加强写后正文核验。完整证据、测试与未验收范围见 [专项核查](audit-three-level-memory-2026-12-18.md)。未改真实.env、未代为重启或调用付费模型。

## 下一步与已确认方向

四领域MCP与学术首版均已接入，官方mcp==1.30.0在隔离Python环境验证，原Conda依赖未升级。下一步按实施记录加载/启用并做真实arXiv与模型学术质量、浏览器及部署验收；源码入口可运行不表示现有用户服务已加载。四Server/应用内网关/摘要范围无需重复确认。

关键实施边界：知识库Server独占公共Chroma/重排，后端不重复初始化；preview必须同事务关联准确tool_call_id；父动作和远端改写模型请求均不得重复扣费或脱离预算；学术扩展使用路由v2/metadata v5，旧v1–v4继续严格解析。M1五目标needs_split，M2a新版本支持g1–g5并保持每批4任务预算。论文全文、公开部署、动态Skill、M2b和记忆优化仍不在本阶段。

记忆已知限制：无原文独立语义索引/全文索引/原文重排，向量12候选后再过滤可能漏召回；长消息只返回前缀且无内部续读，运行内游标不能跨父run，多页汇总受配额/上下文限制，无规模性能和真实检索质量验收。统一设计已完整记录，用户选择暂缓，不在MCP阶段自动补做。

用户已确定三级记忆规则：未压缩的completed消息达到或超过15条，严格最早5条，经LLM摘要、私人向量核验和SQL提交后退出工作记忆；SQL原文保留。“条”按单条user/assistant计数。画像按每用户五次成功摘要独立自动提取，类别开放、可为空、去重，无需询问；Planner/专业Agent初始只见工作原文，长期情景/偏好主动retrieve_memory。其他技术细节用户已授权决定。

已按 [技术方案](design/three-level-memory.md) 和 [开发计划](superpowers/plans/2026-12-17-three-level-memory.md) 完成存储、压缩、主动检索、各Agent接入、管理API/UI和维护命令。**偏好可以为空，与已有画像一致时不重复写入、不创建新版本或向量化。** 2026-12-17自动化及独立真实依赖验证已完成；编码阶段未调用付费模型、启用配置、升级现有库或重启。2026-12-18已另按授权备份迁移本机库到0007，开关和进程保持。真实模型质量、浏览器端到端和新镜像交付单列。

用户已经确认：Planner 规划/分配，子任务并行，批后由 Planner 评估，必要时有界重规划，最终由 Planner 合并；一个子任务失败保留其他成功结果并明确失败事项，停止时取消未完成工作。Agent 通过结构化字段交换动作、观测、结果和证据，不返回完整思维链。业务先预览，再由用户逐项独立 HTTP 确认并使用幂等键。这些规则无需再次询问。

## 当前实现和运行状态

| 项目 | 当前事实与边界 |
| --- | --- |
| 架构 | FastAPI 模块化单体 + Vue 3/TypeScript；没有 LangChain/LangGraph 编排依赖 |
| 模式 | chat/knowledge/tools/auto，默认 chat；auto 单目标直接执行，多目标按开关选择拆分、M1 或 M2a |
| 路由 | POST /api/v1/intent/route，严格简单表达规则 + 一次 LLM 多标签分类，关闭学术时general/knowledge/venue/billing，开启后新增academic及路由v2；独立接口只决策，execution_status=not_dispatched，不建运行/消息/预览 |
| M1 | 一次 Planner、2–4 个独立任务、默认并发 2、确定性汇总、旧路径metadata v3，学术开启走独立v5 |
| M2a | Planner 首规/批后复评/最终合并、有界重规划、共享结构化 ReAct、跨批可信输出绑定、旧路径metadata v4、步骤审计；新v5支持五目标且预算保持 |
| 默认 M2a 预算 | 最多 3 个执行批、8 个任务、每批 4 个、并发 2；每任务 4 个决策（含 finish）、2 次检索；整轮 16 个动作、40 次实际模型请求 |
| 工作记忆 | three_level_v1仅未压缩completed原文，允许奇数/首条assistant，Redis缓存v2；legacy仍滚动摘要，父run一次不可变快照 |
| 长期记忆 | SQL来源/状态/权限，独立私人Chroma情景/偏好；模型主动retrieve_memory选择检索方式，每消费者最多4次、整轮8次；另可回查已命中情景5条来源，每消费者2次/整轮4次；提供管理API/UI与维护CLI |
| RAG | Markdown/TXT/PDF 维护 CLI，PDF 经独立 MinerU；SQL 正文/版本、Chroma 公共向量、改写/BM25/RRF/重排/邻块与来源恢复 |
| 工具与业务 | 六项静态查询/预览工具，Schema/白名单/身份/权限/审计/预算；SQL 模拟草稿、10 分钟预览、独立幂等确认；无 confirm_* 模型工具、真实支付或校园系统 |
| 身份 | development 接受 X-Demo-User-Id，默认 demo-user；其他环境 AUTH_REQUIRED；无 User 表/正式登录/JWT |
| 前端 | 单 /workbench，业务为页面分区；query/localStorage 恢复；支持 v1–v5 历史与快照及论文来源卡 |
| 未实现 | 论文全文、M2b同批任意DAG/同域多笔预览、动态Skill、后台任务队列、正式认证 |

**默认值与本机状态分开记录。** 新增MCP_ENABLED/ACADEMIC_ENABLED默认false；Settings/.env.example的INTENT_ENABLED、AGENT_ENABLED、RAG_ENABLED、MULTI_AGENT_ENABLED、PLANNER_LOOP_ENABLED默认false，总超时/租约默认120/150秒。此前只读检查时用户.env中五项均true，总超时/租约300/330秒、结构化输入24000、本地重排local；此前已核实三级记忆开启、15/5。本次收尾不重新读取.env或查询现有库，不将历史配置快照当进程状态。用户简单试用反馈不能代替真实模型/浏览器/并发验收。MEMORY_RECALL_MAX_OUTPUT_TOKENS默认768，若用户仍显式配置256建议自行调整；服务加载新代码后才生效。

多目标分支：MULTI_AGENT_ENABLED=false 提示拆分、零子任务；true 且 PLANNER_LOOP_ENABLED=false 用 M1；两者 true 用 M2a。澄清不执行；独立路由接口始终不调度。能力缺依赖时返回结构化错误，不默默改派普通聊天。三路融合、70% 权重和 0.5 阈值没有实现；当前路由 0.70 是待校准开发门槛。

## 数据库与迁移

源码现为 **0008_profile_memory (head)**，本机库最后已核实版本仍为0007，本轮未升级。2026-12-18迁移0007的历史备份：.data/migrations/20261218-001530-before-0007/database.sql，141907字节；当时15张业务表原字段hash/行数未变。加载本版前需另为当前数据备份并upgrade head，不得误用旧备份覆盖近期聊天；即使开关关闭ORM也需要新增关联列。见 [实施记录](implementation-three-level-memory.md)。

2026-12-17 已按授权从 0005 备份并升级到 0006。备份：.data/migrations/20261217-144030-before-0006/database.sql，124041 字节，SHA256：b513acd5c5cbc665a2c74be1e265abf53f7695363effb87aec64500bb55bbe44。manifest 保存迁移前后表计数、原字段哈希与备份哈希；15 张旧表行数一致，14 张非版本表原字段哈希一致，0001–0005 未改。备份完整性已核对，未做整库恢复演练。

此前0006首次升级遇到MySQL 3780，修正为InnoDB/utf8mb4/utf8mb4_bin并验证部分DDL重入；详情见 [M2a实施记录](implementation-planner-react.md)。0007沿用相同规则，0001–0006未改。不要stamp、关闭外键、重建库或修改旧表绕过。迁移步骤见 [三级记忆实施记录](implementation-three-level-memory.md)。

## 记忆开发代码入口

| 关注点 | 文件与注意事项 |
| --- | --- |
| 当前上下文/摘要 | [services/memory.py](../backend/app/services/memory.py)：prepare/build/build_knowledge/retrieval_history，_load/_summary，以及提交后 refresh |
| 快照 | [schemas/orchestration.py](../backend/app/schemas/orchestration.py)：冻结 PreparedMemory，context_version/summary_text/rows，materialize 返回独立数据 |
| 路由上下文 | [services/intent.py](../backend/app/services/intent.py)：单独读取摘要和最多 8 条 completed 消息，不使用 PreparedMemory、不写摘要；新方案路由只读未压缩原文，不召回长期 |
| 生命周期/幂等 | [services/chat.py](../backend/app/services/chat.py)、[repositories/chat.py](../backend/app/repositories/chat.py)；payload_hash_version=2，GET 恢复不重放 |
| 编排 | [M1](../backend/app/services/orchestration.py)、[M2a](../backend/app/services/planner_loop_orchestration.py)：父运行 prepare 一次，worker 共享，协调者提交后发事件 |
| Planner/ReAct/预算 | [planner_loop.py](../backend/app/services/planner_loop.py)、[react_runtime.py](../backend/app/services/react_runtime.py)、[run_budget.py](../backend/app/services/run_budget.py)、[agent_runtime.py](../backend/app/adapters/agent_runtime.py) |
| 协议/投影 | [planner_loop.py](../backend/app/schemas/planner_loop.py)、[agent_runtime.py](../backend/app/schemas/agent_runtime.py)、[chat_metadata.py](../backend/app/schemas/chat_metadata.py)、[planner_public.py](../backend/app/schemas/planner_public.py)；内部记忆不能直接混入公开证据/SSE |
| 兼容解码 | chat_metadata.py 为 v1–v4 总入口；orchestration.py 的旧函数只覆盖 v1–v3 是分层保留，不因名称相同当成漏实现 |
| 存储 | [models/memory.py](../backend/app/models/memory.py)、[repositories/memory.py](../backend/app/repositories/memory.py)、[adapters/private_memory.py](../backend/app/adapters/private_memory.py)；私人目录/集合独立于公共RAG |
| 统一检索 | [schemas/memory_retrieval.py](../backend/app/schemas/memory_retrieval.py)、[repositories/memory_retrieval.py](../backend/app/repositories/memory_retrieval.py)、[services/memory_retrieval.py](../backend/app/services/memory_retrieval.py)；SQL权威、RRF、投影与分页完整性 |
| 业务边界 | [services/tools.py](../backend/app/services/tools.py)、[services/workflow.py](../backend/app/services/workflow.py)；历史记忆不能代替实时查询、可信绑定或明确确认 |
| 前端 | [MemoryPanel.vue](../frontend/src/components/MemoryPanel.vue)、[MemoryActivity.vue](../frontend/src/components/MemoryActivity.vue)、[memory.ts](../frontend/src/services/memory.ts)；折叠管理、安全活动恢复，自动偏好无确认 |

legacy_v1默认缓存16条/最近4轮原文，12条或6000估算token考虑滚动摘要；仅未切换会话使用。three_level_v1按15/5归档，summary为空，缓存v2仅工作边界之后原文；关闭开关也不复活归档内容。TTL默认1800秒。

新实现入口为services/memory_compaction.py（有界一批）、services/memory_search.py（MemorySearchService与RecallController）、services/memory_management.py、api/memories.py、cli/memory.py。完整接口/限制见 [技术方案](design/three-level-memory.md) 与 [实施记录](implementation-three-level-memory.md)。

## 验证基线及限制

2026-12-17三级记忆初始实现历史验证：后端 **563 passed / 8 skipped / 8 warnings，153.41秒**，前端 **46 passed**，vue-tsc/生产构建和docker compose config -q通过。独立真实MySQL记忆2项、旧迁移2项、Redis1项、Chroma1项另行通过；属于当时证据。当前收尾结果见开头与核查记录，以下历史基线不代替本轮结果：

- 后端 **540 passed / 4 skipped / 7 warnings，113.09 秒**，使用现有依赖镜像、源码只读、禁网。4 项跳过为原 MySQL/Redis 2 项及新 MySQL 迁移 2 项。
- 新迁移 2 项另在独立真实 MySQL 库运行，**2 passed，106.79 秒**，临时库已删除；这不是新编排业务并发验收。
- 前端 **42 passed**，vue-tsc/生产构建通过；保留既有 Vite 大 chunk 提示。
- M2a 集成使用真实 SDK + HTTP 替身 + ASGI SSE + 隔离 Alembic SQL，覆盖跨批预览、部分失败、断线、合并降级、持久化成果恢复、GET 零执行。命令与修复见 [实施记录](implementation-planner-react.md)。

路由真实模型 7 场景、单目标 Agent 真实模型 9 场景、2026-12-15 在线 9 组/15 次响应各属于当时阶段，不能合成 M2a 全真链路验收。用户简单试用反馈已另记；M2a 正式语义/引用忠实度、浏览器、新编排专用业务 MySQL/Redis 并发、交付镜像重建、正式 RAG 质量测评仍单列。旧 Docker 镜像没有随源码更新自动重建。

2026-12-17编码阶段执行应用测试/构建及独立临时库迁移，当时未升级现有库。2026-12-18已按授权完成本机0007迁移；仍未改真实.env、调用付费模型、重启服务或运行浏览器验收。文档同步见 [审计记录](documentation-audit.md)。

## 工作区和开发约束

- 当前分支codex/phase6-delivery。MCP文档工作开始时git status为空，HEAD=b08ea9d（记忆模块基本完成）；前期“大量未提交”记录已过时，本轮新文档仍未提交。执行前重新核对状态，不reset、clean或覆盖用户文件/.env。
- 交接用于同一工作区，没有提交/推送或跨机器完整拉取声明。.env、数据库、模型和 .data 不随仓库交付。备份 manifest 的 .env 哈希是迁移当时记录；用户后续改开关不应误报为迁移破坏配置。
- 日常本地 Conda campus-smart + Node + 本机 MySQL + 已有 Docker Redis，以 .env 连接为准。Python 用 D:/condaenv/campus-smart/python.exe -s；Windows 本地重排单 worker、无 --reload；维护同一 Chroma 目录前停止占用进程。
- 不为切换会话自动付费验收、重启服务、提交/推送。按当轮用户任务完成已授权开发；不启用子代理，除非用户后续明确授权。
- 按 AGENTS 先设计再改跨模块接口；新增后端行为先写失败测试，覆盖正常、参数、权限、外部失败；代码完成后运行后端/前端测试和构建。
- 正式认证先于公开部署；四Server MCP和arXiv摘要检索/学术Agent已实现、默认关闭。M2b、论文全文、正式质量测评、可选local-rag Linux镜像和记忆优化仍单列。

## 可复制的新会话开场

> 请阅读AGENTS.md、docs/HANDOFF.md、docs/design/mcp-tools.md、docs/design/academic-agent.md和docs/superpowers/plans/2026-12-21-mcp-tools.md。四领域MCP Server、应用内ToolGateway、独立academic_agent及摘要检索/阅读/对比范围已确认，代码及自动化已完成，先读docs/implementation-mcp.md核对实际验证和启用边界。保留身份/权限/预算/审计、用户独立HTTP确认及幂等、SSE/恢复/部分成功，旧历史严格兼容。记忆优化/论文全文后置。源码head0008、本机库历史0007，加载新代码前先核对备份迁移；不要自动改.env、重启、付费调用、提交/推送或启用子代理。

### 2026-12-22 会话范围优先

已按用户要求更新记忆检索范围：默认优先当前会话情景记忆和原始对话；只有当前用户输入明确要求其它/历史/全部会话时，`all_conversations` 才由服务端授权。模型单独生成跨会话参数不能扩大范围，未获授权会强制降为当前会话并标记 `SCOPE_FORCED_CURRENT`。统一检索、旧兼容语义搜索和历史查询均已接入该策略；向量索引增加来源会话元数据，SQL仍是最终范围权威。回归测试已通过，未新增环境变量、迁移或真实数据修改。

### 2026-12-22 右侧长期记忆面板

已修复右侧“我的长期记忆”跨会话混显问题。面板现在传入当前会话 ID，只显示当前会话情景摘要，同时显示全局用户画像偏好；切换会话会重新加载并清理旧选中项。API 新增可选 `conversation_id` 参数，服务端校验会话归属后过滤情景记录。
