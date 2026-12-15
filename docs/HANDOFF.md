# 新会话开发交接

更新日期：2026-12-16。适用工作区 D:/study file/实习文件/校园智能服务平台。此文记录交接时的事实和已确认的下一步，不代替下一模块详细设计。

## 下一步与用户选择

用户已明确选择 **意图识别与自动路由，减少手动选择“普通对话 / 校园资料 / 校园服务”**，并补充要求先实现路由，单意图交给单 Agent，多意图交给多 Agent，专业 Agent 和多 Agent 执行部分后续实现。已完成指定文档和代码核对，形成 [路由设计草案](design/intent-routing.md)，尚未开始行为实现。当前没有意图分类服务、auto 模式或自动路由 API；不要把原始设想中的三路融合、70% 权重、0.5 阈值视为已确定方案。

2026-12-16 草案建议：先提供独立路由决策接口，按 general/knowledge/venue/billing 识别意图，使用严格简单表达规则 + 一次 LLM 多标签分类，返回 single_agent/multi_agent/clarification 和静态目标 Agent，不执行 Agent 或业务工具。接口接入范围、目录与算法均待用户审阅，不能当作已批准或已实现方案。技术草案已同步 PRD 和 ROADMAP；当前修改仅限文档，未提交 Git，原有未提交改动保留。

正式 RAG 质量测评、门槛校准与优化按用户决定继续后置。新增模块仍需行为测试及必要功能联调。复杂多 Agent/Orchestrator、MCP 独立服务、arXiv、用户画像和跨会话向量记忆均未实现，也没有在此次交接中扩展授权范围。

## 当前可复用的实现

| 能力 | 实现与边界 |
| --- | --- |
| 架构 | FastAPI 模块化单体 + Vue 3/TypeScript；未使用 LangChain/LangGraph 编排 |
| 模式 | 客户端显式传 answer_mode=chat|knowledge|tools，默认 chat；当前每次运行只走一条链路 |
| 聊天与记忆 | MySQL 保存原文、运行和会话内滚动摘要；Redis 缓存 completed 近期轮次/摘要；无跨会话向量记忆或画像 |
| RAG | 维护 CLI 导入 Markdown/TXT/PDF，PDF 用独立 MinerU；SQL 版本与正文，Chroma 向量，在线改写、BM25/RRF、独立本地/HTTP 重排、同标题路径邻块、来源恢复 |
| 查询/预览 Agent | 六项静态工具：list_venues/check_availability/list_bills/list_reservations/preview_reservation/preview_bill；Schema、身份、审计、步数/次数/超时约束 |
| 业务 | SQL 草稿、多轮槽位、10 分钟预览；用户按钮独立确认，幂等写入；两个演示场馆与两个单独时段，无真实支付或校园系统 |
| 身份 | 仅 APP_ENV=development 接受 X-Demo-User-Id，默认 demo-user；其它环境 AUTH_REQUIRED；正式登录/JWT/User 表未实现 |
| 前端 | 单 /workbench 路由，三种模式手选，预约/账单为页面分区；?conversation= 和 localStorage 恢复会话 |
| 交付 | 默认 Docker 栈构建、空卷迁移/运行及恢复已验收；local-rag Linux 镜像下载受阻，尚未验收 |

本机功能设置：RAG、改写、BM25、重排、邻块和 Agent 均开启，重排 provider=local；cosine distance 功能门槛 0.7，证据预算 2400（UTF-8 保守估算），尚未正式质量校准。Settings 与 .env.example 默认关闭增强，不能把本机开关当作所有安装的默认值。模型名/服务地址和密钥由配置决定，LLM 与 Embedding 独立；不在文档复制真实密钥。

## 新模块开始前的决策与实现顺序

1. 阅读 AGENTS.md、ROADMAP、PRD、聊天/API/RAG/Agent 设计，检查 git status。
2. 先形成意图路由设计并更新 PRD：决定自动入口的协议、类型化输出、歧义/多意图追问、模型失败行为、手动模式覆盖规则、预算与可观测字段。哪些方案需用户选择在此时澄清，不先写死三路权重。
3. 路由保持服务层策略和适配器边界。若选择独立决策接口，本轮不执行现有三条链路；若同时接入聊天 auto，必须同步 ChatRequest、TypeScript 校验、前端状态、持久化与幂等指纹。数据库变更只通过 Alembic。
4. 路由推断不应改变身份、工具白名单或确认权限。资料模式故障不能偷偷改成无来源的校园事实答复，文字“确认”不得因自动路由获得写权限；涉及澄清时不擅自创建业务结果。
5. 按 AGENTS.md 先写失败测试，覆盖正常、歧义/参数、权限、外部依赖失败、显式模式兼容、幂等与写边界。运行后端/前端测试和构建，必要时使用独立数据做小规模真实功能验收；不顺带启动正式质量测评。
6. 完成后更新 ROADMAP、现行模块设计、实施证据和本交接入口。

上述是开发检查点。设计草案已包含候选 API、路由策略、预算、失败行为和测试清单，尚未确定最终 API 增量或路由算法。当前聊天接口仍只有三种显式模式，不要直接以未经实现的 auto 调用现有后端，也不要调用草案中的候选路由端点。

## 主要代码入口

| 关注点 | 文件 |
| --- | --- |
| 应用装配/配置 | [main.py](../backend/app/main.py)、[config.py](../backend/app/core/config.py) |
| 聊天入参/身份 | [api/chat.py](../backend/app/api/chat.py) 中 ChatRequest、user_context |
| 模式分发/运行终态/SSE | [services/chat.py](../backend/app/services/chat.py) 中 ChatService.accept/_produce/events |
| 幂等与状态保存 | [repositories/chat.py](../backend/app/repositories/chat.py)；payload_hash_version 当前为 2，包含会话、模式和文本 |
| 历史/摘要/不同模式的提示与预算 | [services/memory.py](../backend/app/services/memory.py) |
| 真实模型/改写/工具决策 | [adapters/llm.py](../backend/app/adapters/llm.py) |
| RAG 固定流程 | [services/rag.py](../backend/app/services/rag.py)、[services/retrieval.py](../backend/app/services/retrieval.py)、[adapters/lexical.py](../backend/app/adapters/lexical.py) |
| 工具执行与最终文本保护 | [services/agent.py](../backend/app/services/agent.py)、[services/tools.py](../backend/app/services/tools.py) |
| 业务写边界 | [services/workflow.py](../backend/app/services/workflow.py)、[schemas/business.py](../backend/app/schemas/business.py) |
| 前端模式和事件 | [services/api.ts](../frontend/src/services/api.ts)、[stores/chat.ts](../frontend/src/stores/chat.ts)、[WorkbenchView.vue](../frontend/src/views/WorkbenchView.vue) |

## 运行和验证基线

日常为本地 Conda campus-smart、本地 Node、本机 MySQL、已有 Docker Redis；位置以 .env 为准。Python 命令使用 D:/condaenv/campus-smart/python.exe -s，避免本机 user-site 包覆盖；Windows 启用本地重排时单 worker、无 --reload。CLI 维护本地 Chroma 前停止所有打开同一目录的后端。迁移 head 为 0004_business，应用不自动建表。安装/启动命令见根 README，容器路径见 deployment.md。不要为了加功能重建现有库或覆盖 .env。

2026-12-15 文档核查时重新回归：Linux 当前源码 **272 passed / 2 skipped / 7 warnings，59.35 秒**，前端 **23 passed**、TypeScript/生产构建通过（Vite 7.47 秒）。此前在线修复还运行过 Windows Agent/业务 SSE 定向 **12 passed**。Linux 跳过未配置的两个专用依赖用例，专用真实 MySQL/Redis 在阶段 6 另有 **2 passed**。阶段历史数字不代表每轮都跑同一套用例；核查修正与本轮命令见 [文档核查记录](documentation-audit.md)。

真实在线功能验收：**9 组场景、15 次实际响应及内容核对通过**，使用真实 LLM/Embedding、BM25、Chroma、本地重排和独立 MySQL/Redis。覆盖普通 SSE、RAG 追问、查询、多轮预览、文字不确认、独立确认、幂等/隔离、确认后自然语言查询、后端重启及新检索；不包含长对话在线摘要、正式质量评测或真实浏览器到供应商的整条链路。阶段 5 浏览器场景使用受控依赖，不能拼成一次全真浏览器验收。细节见 [在线记录](implementation-online.md)。

最终运行 campus-online-8a258ac33f；原始报告在 .data/online-smoke/，属于本机忽略产物。此前 MODEL_AUTH_ERROR、欠费 402 和首轮内部 DSML 标记失败保留为历史；用户充值后完整复验通过。源码已修复跨流式增量标记泄漏；交接前未重启用户现有 8000 后端，也未重建默认 Docker 镜像，不能把旧运行实例当作已加载最新代码。下次启动/构建后生效。

后续修改按 README 运行回归；新增在线请求会产生费用，沿用用户授权范围及独立验收方式。不要仅为重开会话就重新调用整套付费模型，也不要把 /health=ok 当作模型可用证明。

## 工作区与交付边界

- 分支为 codex/phase6-delivery；本轮结束时有前期交付、启动兼容、在线修复和文档整理的未提交改动/新文件，尚未创建提交。新会话可读取相同工作区；不要 reset、清理未跟踪文件或把它们当成无关残留。
- 当前可用于同一工作区继续开发；这不等于已有 Git 提交可供另一台机器完整拉取。跨机器需另行保存/提交已审阅文件并配置依赖，.env/数据/模型不随仓库交付。
- .data/rag/eval 的旧 demo 标注和脚本仅本机存在；尚未整理为版本化评测资产，不阻塞当前意图路由模块。可交付资料为 demo/knowledge，两份各 3 块的验收结果只属于当时独立导入。
- 用户保留正式质量测评后置决定；可选 local-rag 镜像、正式认证、压力测试、备份导入演练仍未验收。公开部署必须先完成正式认证。

## 给新会话的开场指令

> 请先阅读 智能客服.md、AGENTS.md、docs/HANDOFF.md、docs/ROADMAP.md、docs/PRD.md 和 docs/design/intent-routing.md，并核对相关代码。阶段 1–6 主线和真实在线功能验收已有记录，当前模块按用户选择开发“意图识别与自动路由”。用户要求先做路由，专业 Agent 与多 Agent 执行后续实现；路由草案已经形成，先确认用户是否已审阅接口范围、意图目录和分类方案，不重复从零设计。遵循先文档后跨模块接口、TDD、独立确认/幂等和服务端身份边界，兼容现有 chat/knowledge/tools。正式质量测评与优化继续后置；不要重做已完成模块，保留当前未提交改动，不引入复杂多 Agent/MCP/arXiv，未经我要求不启用子代理。
