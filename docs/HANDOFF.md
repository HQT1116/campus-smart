# 新会话开发交接

更新日期：2026-12-17，Asia/Shanghai。**下一模块是三级记忆；路由、四专业 Agent、M1 与 M2a 已实现。** 适用工作区为 D:/study file/实习文件/校园智能服务平台。本轮仅整理文档，全部未提交改动保留，核查见 [审计记录](documentation-audit.md)。

## 下一步与已确认方向

用户本轮已确定三级记忆规则：未压缩的 completed 消息达到或超过 15 条，严格提取最早 5 条，LLM 摘要成功写入私人向量库并最终 SQL 提交后退出工作记忆；MySQL 原始历史保留。“条”按单条 user/assistant 消息计数，允许跨问答边界。偏好随压缩由模型自动总结，无需询问；Planner 和四专业 Agent 初始只见未压缩原文，情景/偏好必须主动 search_memory 才可见，不默认注入。其他技术细节用户授权开发者决定。

已完成 [技术方案](design/three-level-memory.md) 与 [开发计划](superpowers/plans/2026-12-17-three-level-memory.md)，**本轮只写文档，代码未实现**。后续按计划推进存储/工作边界→压缩与自动偏好→主动检索→各模式/Planner/专业接入→管理界面与验收。原准备页的待定问题已由本次方案替代，不再把旧 12 条摘要策略当新方案；旧代码仍按下方现状运行。

用户已经确认：Planner 规划/分配，子任务并行，批后由 Planner 评估，必要时有界重规划，最终由 Planner 合并；一个子任务失败保留其他成功结果并明确失败事项，停止时取消未完成工作。Agent 通过结构化字段交换动作、观测、结果和证据，不返回完整思维链。业务先预览，再由用户逐项独立 HTTP 确认并使用幂等键。这些规则无需再次询问。

## 当前实现和运行状态

| 项目 | 当前事实与边界 |
| --- | --- |
| 架构 | FastAPI 模块化单体 + Vue 3/TypeScript；没有 LangChain/LangGraph 编排依赖 |
| 模式 | chat/knowledge/tools/auto，默认 chat；auto 单目标直接执行，多目标按开关选择拆分、M1 或 M2a |
| 路由 | POST /api/v1/intent/route，严格简单表达规则 + 一次 LLM 多标签分类，general/knowledge/venue/billing；独立接口只决策，execution_status=not_dispatched，不建运行/消息/预览 |
| M1 | 一次 Planner、2–4 个独立任务、默认并发 2、确定性汇总、metadata v3 |
| M2a | Planner 首规/批后复评/最终合并、有界重规划、共享结构化 ReAct、跨批可信输出绑定、metadata v4、步骤审计 |
| 默认 M2a 预算 | 最多 3 个执行批、8 个任务、每批 4 个、并发 2；每任务 4 个决策（含 finish）、2 次检索；整轮 16 个动作、40 次实际模型请求 |
| 工作记忆 | MySQL 全部消息/运行/会话内滚动摘要；Redis 缓存 completed 近期完整轮次及摘要；M1/M2a 一轮一个不可变快照 |
| RAG | Markdown/TXT/PDF 维护 CLI，PDF 经独立 MinerU；SQL 正文/版本、Chroma 公共向量、改写/BM25/RRF/重排/邻块与来源恢复 |
| 工具与业务 | 六项静态查询/预览工具，Schema/白名单/身份/权限/审计/预算；SQL 模拟草稿、10 分钟预览、独立幂等确认；无 confirm_* 模型工具、真实支付或校园系统 |
| 身份 | development 接受 X-Demo-User-Id，默认 demo-user；其他环境 AUTH_REQUIRED；无 User 表/正式登录/JWT |
| 前端 | 单 /workbench，业务为页面分区；query/localStorage 恢复；支持 v1–v4 历史与快照 |
| 未实现 | 跨会话情景/用户偏好、MCP/arXiv、M2b 同批任意 DAG/同域多笔预览、动态 Skill、后台任务队列 |

**默认值与本机状态分开记录。** Settings/.env.example 的 INTENT_ENABLED、AGENT_ENABLED、RAG_ENABLED、MULTI_AGENT_ENABLED、PLANNER_LOOP_ENABLED 默认 false，总超时/租约默认 120/150 秒。本次只读检查时用户当前 .env 中这五项均为 true，CHAT_TOTAL_TIMEOUT_SECONDS=300、RUN_LEASE_SECONDS=330、RUNTIME_INPUT_MAX_TOKENS=24000，本地重排 provider=local。用户反馈简单试用“应该是没有问题的”；这是用户反馈，不等同于结构化的真实模型语义、浏览器或全依赖并发验收。本轮未修改配置、调用模型或重启服务，磁盘配置检查不证明现有进程加载状态。

多目标分支：MULTI_AGENT_ENABLED=false 提示拆分、零子任务；true 且 PLANNER_LOOP_ENABLED=false 用 M1；两者 true 用 M2a。澄清不执行；独立路由接口始终不调度。能力缺依赖时返回结构化错误，不默默改派普通聊天。三路融合、70% 权重和 0.5 阈值没有实现；当前路由 0.70 是待校准开发门槛。

## 数据库与迁移

代码与本机开发库均为 **0006_agent_steps (head)**，本轮只读 alembic current 已确认；无需因切换会话重复迁移。其他环境启动新后端前先核对并升级 head，即使关闭 M2a，新 ORM 也读取 step_no。

2026-12-17 已按授权从 0005 备份并升级到 0006。备份：.data/migrations/20261217-144030-before-0006/database.sql，124041 字节，SHA256：b513acd5c5cbc665a2c74be1e265abf53f7695363effb87aec64500bb55bbe44。manifest 保存迁移前后表计数、原字段哈希与备份哈希；15 张旧表行数一致，14 张非版本表原字段哈希一致，0001–0005 未改。备份完整性已核对，未做整库恢复演练。

首次升级遇到 MySQL 3780：新表排序规则不匹配且部分 DDL 已提交。0006 已修正为 InnoDB/utf8mb4/utf8mb4_bin，并验证部分 DDL 重入。不要 stamp、关闭外键、重建库或修改旧表绕过。详细命令和独立 MySQL 回归见 [M2a 实施记录](implementation-planner-react.md)。新记忆结构只能通过后续 Alembic 迁移，编码前再次核对 head 再定编号。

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
| 存储 | [models/chat.py](../backend/app/models/chat.py)、[adapters/memory.py](../backend/app/adapters/memory.py)、[adapters/vector.py](../backend/app/adapters/vector.py)；Chroma 当前只存公共 RAG，私人记忆需隔离 |
| 业务边界 | [services/tools.py](../backend/app/services/tools.py)、[services/workflow.py](../backend/app/services/workflow.py)；历史记忆不能代替实时查询、可信绑定或明确确认 |
| 前端 | [services/api.ts](../frontend/src/services/api.ts)、[stores/chat.ts](../frontend/src/stores/chat.ts)、[WorkbenchView.vue](../frontend/src/views/WorkbenchView.vue)；无偏好/记忆管理界面 |

当前默认缓存最多 16 条消息，保留最近 4 轮原文；未摘要 completed 消息达到 12 条或保守估算 6000 token 时考虑摘要，需有超出最近 8 条的可压缩消息；每次最多压缩 32 条旧消息并保留完整轮次。TTL 1800 秒。会话摘要不等于跨会话情景记录。

新方案已明确上述生命周期、私人索引、补偿、预算、模式和管理 API/UI，见 [技术方案](design/three-level-memory.md)。当前实现仍为上段旧策略；新迁移暂定 0007，编码前核对实际 head，本轮未查询或升级数据库。

## 验证基线及限制

最近代码验证来自 2026-12-17 迁移修正收尾，**不是本轮文档整理重新运行**：

- 后端 **540 passed / 4 skipped / 7 warnings，113.09 秒**，使用现有依赖镜像、源码只读、禁网。4 项跳过为原 MySQL/Redis 2 项及新 MySQL 迁移 2 项。
- 新迁移 2 项另在独立真实 MySQL 库运行，**2 passed，106.79 秒**，临时库已删除；这不是新编排业务并发验收。
- 前端 **42 passed**，vue-tsc/生产构建通过；保留既有 Vite 大 chunk 提示。
- M2a 集成使用真实 SDK + HTTP 替身 + ASGI SSE + 隔离 Alembic SQL，覆盖跨批预览、部分失败、断线、合并降级、持久化成果恢复、GET 零执行。命令与修复见 [实施记录](implementation-planner-react.md)。

路由真实模型 7 场景、单目标 Agent 真实模型 9 场景、2026-12-15 在线 9 组/15 次响应各属于当时阶段，不能合成 M2a 全真链路验收。用户简单试用反馈已另记；M2a 正式语义/引用忠实度、浏览器、新编排专用业务 MySQL/Redis 并发、交付镜像重建、正式 RAG 质量测评仍单列。旧 Docker 镜像没有随源码更新自动重建。

本轮依据源码、Schema、安全配置摘要、alembic current 和已有记录核查，未执行应用测试/构建、迁移、付费调用或浏览器验收。文档检查结果见 [审计记录](documentation-audit.md)。

## 工作区和开发约束

- 分支 codex/phase6-delivery；大量前期实现/文档未提交，含未跟踪新文件。不要 reset、clean、覆盖 .env 或删除这些文件。
- 交接用于同一工作区，没有提交/推送或跨机器完整拉取声明。.env、数据库、模型和 .data 不随仓库交付。备份 manifest 的 .env 哈希是迁移当时记录；用户后续改开关不应误报为迁移破坏配置。
- 日常本地 Conda campus-smart + Node + 本机 MySQL + 已有 Docker Redis，以 .env 连接为准。Python 用 D:/condaenv/campus-smart/python.exe -s；Windows 本地重排单 worker、无 --reload；维护同一 Chroma 目录前停止占用进程。
- 不为切换会话自动付费验收、重启服务、提交/推送。按当轮用户任务完成已授权开发；不启用子代理，除非用户后续明确授权。
- 按 AGENTS 先设计再改跨模块接口；新增后端行为先写失败测试，覆盖正常、参数、权限、外部失败；代码完成后运行后端/前端测试和构建。
- 正式认证先于公开部署；MCP、M2b、arXiv、正式质量测评和可选 local-rag Linux 镜像单列。

## 可复制的新会话开场

> 请阅读 AGENTS.md、docs/HANDOFF.md、docs/design/three-level-memory.md 和 docs/superpowers/plans/2026-12-17-three-level-memory.md，按已写方案开始编码，保留全部未提交改动。用户确定单条 completed 消息达到或超过15条，严格压缩最早5条，长期索引和SQL提交成功后退出工作记忆；原始MySQL历史保留。偏好由模型自动总结，无需询问；Planner/专业Agent初始只见未压缩原文，长期情景/偏好必须主动检索。方案已细化，代码尚未实现，按计划先失败测试再开发。现有源码head为0006，编码前核对编号，不重复迁移现有库；保留预算、用户隔离、部分成功和独立确认边界。不自动付费调用、修改真实.env、升级本机开发库、提交/推送或启用子代理。
