# 技术文档一致性核查

日期：2026-12-15，Asia/Shanghai。本轮核对产品需求、开发计划、模块设计、历史实施记录、启动文档与当前源码/迁移/已有验收证据，并修正文档。没有开发新的业务功能，没有重新调用付费模型。

## 核查结论

当前文档已整理为可在**同一工作区**继续开发的交接材料，入口为 [HANDOFF](HANDOFF.md) 和 [文档索引](README.md)。用户指定的下一模块是**意图识别与自动路由**，尚未实现；现有接口仍为显式 chat/knowledge/tools。下一会话先设计路由协议、歧义处理、手动覆盖、失败行为和权限边界，再实现。

阶段 1–6 主线和真实在线功能验收已有证据；正式 RAG 质量测评与优化依用户决定后置。可选 local-rag Linux 镜像、正式认证等仍单列，不能把主线完成解释为所有可选目标均已验收。

## 修正与对照依据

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

## 本轮验证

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

## 交接边界

- 本轮只调整文档与配置示例注释，保留之前的源码修复和未提交文件；没有创建 Git 提交。因此“可交接”指相同工作区可继续开发，不代表另一台机器已能从远端取得全部最新文件。
- .env、密钥、模型、数据库与 .data 原始报告不随仓库交付；没有把真实配置复制到文档。新环境需要按运行文档准备依赖。
- 最新在线功能结论为 9 组场景、15 次响应及事实核对通过，引用已有 [在线记录](implementation-online.md)。本轮未重复付费调用，未做正式评分、门槛校准或性能结论。
- 在线验收未覆盖真实浏览器到模型供应商的整条链路、长对话触发在线摘要；既有受控浏览器验收与真实 HTTP/SSE 验收分别保留。
- 用户现有后端和默认镜像未在本轮重启/重建，不能认定它们已加载此前最新源码修复；再次启动/构建后生效。
- 下一模块的 auto 协议和路由算法需先设计，没有预设权重，也没有新增接口可供调用。
