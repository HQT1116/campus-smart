# 技术文档一致性核查

## 2026-12-21：画像按五批聚合

用户追加每五次成功摘要提取一次画像并开放类别。先画像设计与计划，再失败测试/代码；同步三级记忆提取协议/状态机/来源数/活动、PRD、管理前端、env注释、部署、ROADMAP/HANDOFF及MCP下一会话计划。源码head0008，业务库未迁移；较早0007及测试数字保留为历史证据，当前验证见实施记录。

## 2026-12-21：记忆收尾与MCP下一会话

用户决定当前记忆保持现状。该阶段对照压缩/偏好/快照、统一参数与SQL/向量执行、Recall/ReAct、配额、API/安全投影/前端和迁移，修正了记忆文档。随后四领域 MCP 与 academic Agent 已实现，当前实现、计划和验证见 [MCP实施记录](implementation-mcp.md) 与 [总计划](superpowers/plans/2026-12-21-mcp-tools.md)；本文件中“未设计/实现”只描述当时核查时点。记忆质量/性能限制仍记录但不扩展，不以功能测试当真实检索质量验收。

## 2026-12-21：统一记忆检索契约

先更新PRD、三级记忆指向和独立设计，再实现retrieve_memory五种模式与Typed参数、SQL/向量/RRF融合、投影/分页/覆盖标记及主动模型链路。同步README、文档入口、交接、部署、API/聊天/前端/Planner设计和实施记录；旧查询能力标注兼容，配置区分MEMORY_RETRIEVAL_*与历史搜索额度，召回输出统一默认768。语义原文来源范围、候选数非总数、多页完整覆盖和无需迁移/回填的边界均明确。实际验证见 [实施记录最新节](implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)，不以历史测试数字代替当前证据。

## 2026-12-18：三级记忆代码与实际存储专项核查

对照现行设计、服务/适配器、SQL与私人Chroma，实际已有3条有效情景，修正入口尚未启用、交接pending失败快照，以及聊天设计中跨会话未实现/画像需确认/旧配对规则的歧义。主动检索长历史容量与索引正文核验缺陷已补失败测试后修复，测试和真实运行质量边界单列，见 [专项核查记录](audit-three-level-memory-2026-12-18.md)。

## 2026-12-18：本机0007迁移与配置说明

用户授权后已备份并迁移本机库到0007，复核15张原业务表数据不变及5张新记忆表为空，.env前后hash一致；同步入口/交接/运行说明与 [实施记录](implementation-three-level-memory.md)。未重启、未调用模型、未自动启用开关。后文0006/未迁移保留为2026-12-17编码阶段历史，不能当作当前库版本。

## 2026-12-17：三级记忆实现后同步

本轮已按方案实现三级记忆，更新PRD、路线图、交接、运行手册、模块设计、计划执行映射和项目讲解，新增 [实施记录](implementation-three-level-memory.md)。明确画像允许为空、同值不重复写入；模型主动检索、私人/公共隔离、原聊天保留、管理与业务确认边界均与代码对照。

源码迁移head为0007，本机开发库仍0006，未升级现有库、修改真实.env或重启；新ORM即使开关关闭也读取记忆列，文档统一要求迁移后再启动。后端全量/前端测试/构建及独立真实依赖结果以实施记录为准，未用历史540/42成绩替代本轮验证。原方案文件名、接口示意、query缓存、Embedding完整计费等与实际不同之处已明确记录。

下方“仅文档/代码未实现”段落保留为本次编码前的历史记录，不代表当前状态。

## 2026-12-17：三级记忆方案与开发计划

本次用户确定15条触发/严格最早5条、模型自动偏好无需询问、Planner与专业Agent主动检索且初始只见工作原文。已将原准备页扩展为 [技术方案](design/three-level-memory.md)，新增 [开发计划](superpowers/plans/2026-12-17-three-level-memory.md)，同步PRD、交接、路线图、文档入口、聊天/API/路由/工作台设计与讲解。

本次只写文档，未修改应用代码、真实.env、数据库或运行进程，未执行应用回归/构建、迁移、付费调用、提交或推送。下方“15条压5条不是现有实现”的结论仍描述此前代码事实；本次把15/5选为新策略，不代表旧代码已经切换。默认代码策略与本机先前状态仍以交接的已有证据为准，本次未重新连接数据库。

本次文档复核：13份修改文档、282处本地链接目标均存在、43个围栏全部闭合；新增1个JSON与5个Python示例分别通过解析/语法检查；技术方案与计划无占位项，git diff --check通过。检查未验证网络链接、锚点渲染或示例运行语义。本次没有运行应用测试，也没有为新功能声称测试通过。

## 2026-12-17：三级记忆开发前交接

本轮对照源码、类型协议、迁移、配置安全摘要和已有证据，核对入口、PRD、路线图、设计、实施记录、计划及《智能客服.md》。仅修改文档，未实现记忆模块，未执行应用回归/构建、数据库升级、付费调用或服务重启。

**下一模块为三级记忆。** 路由/四专业Agent/auto/M1/M2a已实现；本机数据库0006，用户当前配置开启M2a且简单试用反馈可用。从 [交接](HANDOFF.md) 和 [开发准备](design/three-level-memory.md) 开始详细设计。下方2026-12-15原文保留当时状态和数字，不代表当前下一步。

| 不一致 | 本次修正 | 依据 |
| --- | --- | --- |
| 路线图/旧入口将路由或M1当下一步 | 统一下一模块三级记忆，标明历史范围 | 服务、Schema、现行ROADMAP |
| 设计称未迁移/未启用 | 区分代码默认关闭、本机0006、当前配置开启和用户试用，不推断进程加载状态 | alembic current只读结果、Settings安全字段、用户反馈 |
| auto开启一律写M1 | 两开关分别决定拆分/M1/M2a | ChatService和编排装配 |
| 复杂依赖笼统后置 | M2a跨批已实现，未实现为同批任意DAG/M2b与同域多笔预览 | PlannerLoop/可信绑定 |
| 讲解混写三级记忆/MCP/融合/动态Skill | 更正主要讲解，隔离学习示例/通用讨论，删除无证据故障叙述 | 当前代码和依赖 |
| 记忆写15条压5条、原文入Chroma | MySQL原文/摘要，Redis默认16消息/最近4轮，12消息或6000保守token触发判断 | MemoryService/Settings |
| API缺AgentStep，恢复/SSE陈旧 | 补v1–v4/0005/0006；恢复360秒；默认120/150与本机300/330分开 | 模型/迁移/前端store |
| 早期在线记录被称最新全能力证据 | 标明2026-12-15历史范围，编排自动化与用户试用分开 | 日期和已测范围 |
| 交接缺记忆接入图 | 补单快照、路由独立读取、私人索引隔离、预算、待定问题与新会话开场 | memory/intent/orchestration/react |

最近代码验证为此前迁移修正收尾：后端540 passed/4 skipped/7 warnings（113.09秒）、前端42 passed/构建通过，另有独立真实MySQL迁移2 passed（106.79秒）。不是本轮重新运行；M2a正式真实模型语义/来源、业务并发及浏览器验收单列，用户简单试用不替代这些项目。

本轮文档检查：48份Markdown，454处本地相对链接目标均存在；围栏全部闭合，13个JSON示例解析和22个Python示例语法检查通过。检查不包含外部网络链接、锚点解析或示例运行语义，历史学习示例仍有未配齐的依赖。git diff --check通过。编辑前基线中的195份非Markdown文件（含真实.env、源码、配置和迁移）哈希全部一致，没有新增非Markdown工作区文件；忽略目录中的检查脚本/报告不属于交付文件。

复核命令：D:/condaenv/campus-smart/python.exe -s .data/check_docs_audit_20261217.py；git -c core.whitespace=cr-at-eol -c core.safecrlf=false diff --check。脚本及报告在本机忽略目录，不随仓库交付；以上数字描述本轮实际检查范围，不依赖新会话能找到本机脚本。使用本轮编辑前新建的非Markdown哈希基线；旧脚本/备份manifest的.env哈希仅对应生成时刻，不将用户后续配置修改误报为本次文档整理产生。

---

## 2026-12-15 历史核查原文

日期：2026-12-15，Asia/Shanghai。本轮核对产品需求、开发计划、模块设计、历史实施记录、启动文档与当前源码/迁移/已有验收证据，并修正文档。没有开发新的业务功能，没有重新调用付费模型。

### 核查结论

截至 2026-12-15，文档已整理为可在**同一工作区**继续开发的交接材料，入口为 [HANDOFF](HANDOFF.md) 和 [文档索引](README.md)。当时用户指定的下一模块是**意图识别与自动路由**，尚未实现；现有接口仍为显式 chat/knowledge/tools。后续意图路由、多 Agent、MCP 与 academic Agent 均已按后续计划实现，当前状态以 [ROADMAP](ROADMAP.md) 和 [MCP实施记录](implementation-mcp.md) 为准。

阶段 1–6 主线和真实在线功能验收已有证据；正式 RAG 质量测评与优化依用户决定后置。可选 local-rag Linux 镜像、正式认证等仍单列，不能把主线完成解释为所有可选目标均已验收。

### 修正与对照依据

| 不一致或容易误读之处 | 修正后的说明 | 对照依据 |
| --- | --- | --- |
| 原始设想将多 Agent、MCP、三路意图融合、用户画像等与现有能力混写 | 在原始设想开头标明其性质；当前为 FastAPI 模块化单体，自动路由与这些扩展均未实现，初始权重/阈值不是已确认方案 | [原始设想](../智能客服.md)、[应用装配](../backend/app/main.py)、[路线图](ROADMAP.md) |
| 旧阶段记录仍写下一步为工具/业务/交付，或真实模型认证待恢复 | 保留历史失败与当时范围，在开头注明后续进度；当前工具、业务、默认交付及充值后在线复验已通过，下一模块改为用户选择的自动路由 | [在线记录](implementation-online.md)、[交付记录](implementation-delivery.md)、[交接](HANDOFF.md) |
| “三层记忆”易被理解为已有跨会话向量记忆、画像 | 明确 MySQL 原文/会话内摘要、Redis 近期完成轮次/摘要缓存；Chroma 用于公共资料索引，跨会话向量记忆与画像未实现 | [记忆服务](../backend/app/services/memory.py)、[聊天设计](design/chat-and-memory.md) |
| API 摘要缺少 retrieval_result，模式和工具数量滞后 | 同步三种显式模式、来源事件及六项查询/预览工具；没有 auto 或确认模型工具 | [聊天入参](../backend/app/api/chat.py)、[工具注册](../backend/app/services/tools.py)、[PRD](PRD.md) |
| 领域模型总览把 User/AuditEvent 当作现有表，或把幂等键写在业务结果表 | 明确正式身份/User/通用 AuditEvent 未实现；幂等键保存在 BusinessPreview，Reservation/Bill 通过 preview_id 关联结果 | [业务模型](../backend/app/models/business.py)、[API/模型设计](design/api-and-domain-model.md) |
| 查询/预览与确认权限表述混淆；“私人业务数据不进缓存”过于绝对 | 模型可查询并保存草稿/预览，创建业务结果必须独立明确确认；原始工具参数/结果不当作聊天正文缓存，普通模型回答中的业务事实仍可能持久化/缓存 | [Agent 设计](design/agent-orchestration.md)、[业务设计](design/venue-and-billing-tools.md)、[聊天设计](design/chat-and-memory.md) |
| 开发依赖只写虚拟机 Redis，与本机已有 Docker Redis 的实际运行记录不一致 | 启动文档注明已有可访问 Redis 的实际位置，以 REDIS_URL 为准；当前 Docker Redis、虚拟机替代和可选全栈 Compose 分开说明 | [根 README](../README.md)、[部署](deployment.md)、[配置示例](../.env.example) |
| 错误总览写超时统一 504，健康检查易被当作依赖就绪 | 按实际契约说明 400/401/404/409/503 与流内 error；私人资源越权/不存在统一 404；health 只检查存活 | [API/模型设计](design/api-and-domain-model.md)、[健康端点](../backend/app/api/health.py) |
| RAG 类名/职责、参数目标与实际实现混写 | 检索流程在 RagService，retrieval.py 提供 RRF 函数，最终上下文由 MemoryService.build_knowledge 选择；区分增强默认开关和本机开启状态，0.7 门槛及 P95 目标尚未得到正式质量/性能验证 | [RAG 设计](design/rag.md)、[RAG 实施](implementation-rag.md)、[融合函数](../backend/app/services/retrieval.py) |
| 前端文档将业务分区描述成独立路由 | 明确单一 /workbench、模式选择、页面分区、会话 query 与 localStorage 恢复 | [前端设计](design/frontend-workbench.md)、[路由](../frontend/src/router/index.ts) |
| 本地 .data 评测脚本/原始报告与随仓库交付资料没有区分 | .data 为本机忽略资产；demo/knowledge、scripts 和文档可随工作区交接，旧评测脚本未整理为正式版本化评测能力 | [文档索引](README.md)、[demo](../demo/knowledge/)、[RAG 设计](design/rag.md) |
| 新会话缺少权威入口，容易按旧计划重复开发 | 新增索引与交接，列出当前状态、源码入口、未决设计、运行限制、验证边界与可复制开场指令 | [文档索引](README.md)、[交接](HANDOFF.md) |

历史实施文件和任务计划保留当时的失败、用例数量和限制，并增加当前状态提示；不把历史结果改写为最新结果。源码与配置用于判断实际实现，现行设计/PRD 描述契约，ROADMAP 管理进度。

### 本轮验证

| 检查 | 结果 |
| --- | --- |
| Linux 后端全量，既有交付镜像只读挂载当前源码 | **272 passed, 2 skipped, 7 warnings，59.35 秒** |
| 前端测试 | **23 passed** |
| TypeScript 与生产构建 | **通过**，Vite 7.47 秒；保留既有大包提示 |
| 文档内部相对链接 | 检查 35 份 Markdown、199 处相对链接，缺失目标为 0；不含外部网络页面可用性 |
| API 与工具摘要 | 对照源码路由前缀及端点，核对 PRD 中的 18 项路由路径与六项工具名 |
| 差异格式检查 | git diff --check 通过 |

两个后端跳过项是未配置专用测试依赖的用例；阶段 6 已另有专用 MySQL/Redis 两项通过记录。本轮告警来自既有非法 Embedding fixture 与 Chroma 旧配置，没有将告警写成通过质量评测的证据。

本轮命令：

```powershell
$auditBackendPath = (Resolve-Path backend).Path
docker run --rm --mount "type=bind,source=$auditBackendPath,target=/workspace/backend,readonly" -w /workspace -e PYTHONPATH=/workspace/backend campus-smart-backend:latest python -m pytest /workspace/backend/tests -q --basetemp /tmp/documentation-audit-tests -p no:cacheprovider --tb=short
npm --prefix frontend test
npm --prefix frontend run build
git -c core.safecrlf=false diff --check
```

### 交接边界

- 本轮只调整文档与配置示例注释，保留之前的源码修复和未提交文件；没有创建 Git 提交。因此“可交接”指相同工作区可继续开发，不代表另一台机器已能从远端取得全部最新文件。
- .env、密钥、模型、数据库与 .data 原始报告不随仓库交付；没有把真实配置复制到文档。新环境需要按运行文档准备依赖。
- 最新在线功能结论为 9 组场景、15 次响应及事实核对通过，引用已有 [在线记录](implementation-online.md)。本轮未重复付费调用，未做正式评分、门槛校准或性能结论。
- 在线验收未覆盖真实浏览器到模型供应商的整条链路、长对话触发在线摘要；既有受控浏览器验收与真实 HTTP/SSE 验收分别保留。
- 用户现有后端和默认镜像未在本轮重启/重建，不能认定它们已加载此前最新源码修复；再次启动/构建后生效。
- 下一模块的 auto 协议和路由算法需先设计，没有预设权重，也没有新增接口可供调用。
