# 四专业 Agent 与单意图自动聊天实施记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

日期：2026-12-16。用户确认技术设计和多意图“提示拆分，本轮不执行任何 Agent”后，要求实现代码。本阶段已实现并通过行为回归及小规模真实模型功能抽样。原有未提交改动保留，未提交、推送、创建 PR、修改用户 .env 或重启已有后端。

现行契约见 [技术设计](design/specialist-agents-and-auto-chat.md)，任务状态见 [实施计划](superpowers/plans/2026-12-16-specialist-agents-auto.md)。独立路由的历史证据见 [路由记录](implementation-intent-routing.md)；本阶段结果另行记录，不沿用前阶段数字。

## 已实现行为

- 静态 AgentRegistry 注册 general_agent、knowledge_agent、venue_agent、billing_agent。单目标执行器校验运行活动/租约、类型化事件、工具对应关系、来源和预览结果，不运行多目标列表。
- 聊天新增 answer_mode=auto，默认仍 chat。先接受一次幂等运行并创建消息，再直接调用 IntentRoutingService 分类一次，前端不预先请求独立路由端点。重复 key、会话忙碌或越权不会重复分类/执行。
- 单意图执行对应 Agent；多意图保存固定拆分提示，completed/needs_split/skipped；路由澄清保存正常追问，completed/needs_clarification/skipped。这两个分支均不调用 Agent、工具或回答模型。
- 普通 Agent 复用记忆和回答流；资料 Agent 复用检索、证据预算和引用检查，无证据不生成校园事实。依赖失败保留结构化错误，不自动改派通用回答。
- venue 只允许四项场馆工具，billing 只允许两项账单工具。模型工具定义与实际执行层双重限制，越界调用记录 blocked，业务零执行。显式 tools 保留六项工具。
- BusinessAgent 用有界队列桥接既有 AgentService.stream，复用原有步数、工具次数、超时、审计、内部工具标记保护和取消行为；通过成功预览结果决定结构化回答状态，不从自然语言推断。
- 业务预览 ID 在完成前查询 SQL：必须匹配本轮成功 preview_* 审计，属于当前用户/会话、类型正确、未过期且仍待确认。伪造预览编号或工具事件不能生成成功终态。审计 result_summary 只增加安全 preview_id，不保存业务字段。
- “确认”“确认预约”“确认创建账单”和英文 confirm 等严格整句确认短语进入专业业务 Agent 后，直接提示核对预览并点击确认按钮，不调用工具或回答模型。最终预约/账单仍只能由独立 HTTP confirmed=true + preview_id + idempotency_key 创建。
- auto 助手 metadata 为 schema_version=2，保存安全 routing/execution、嵌套 knowledge 和 preview_ids；显式 knowledge 保留 v1。新增 routing_result/agent_start SSE，auto done 附终态与引用。正文和最终 metadata 同事务提交后才发送 done。
- 取消、总超时、租约过期、保存失败均更新执行终态；已提交但丢失确认时查询 SQL 恢复 done，不重跑。进程内耗时从 Agent 开始计算；进程崩溃的租约恢复只保留最后已测值，无值用 0，不把分类耗时计入 Agent。
- 工作台增加“自动”选项和能力/执行状态显示，默认普通对话。来源合并到 auto.knowledge，业务预览通过当前会话 GET 恢复；断流、损坏事件或 RESULT_PERSIST_FAILED 查询快照，不自动重发 POST。

复用 payload_hash_version=2、现有 JSON 列和 Alembic 0004_business；没有新增数据库结构、框架或第三方依赖。memory.py 的预算与记忆接口直接复用，没有为 auto 重写记忆服务。

## 开发过程发现与修复

新增后端行为先编写失败测试，再实现。首轮分别观察到协议模块、策略接口、专业封装缺失及 auto 被请求校验拒绝。前端先观察到新事件不支持，再接入处理。后续安全/生命周期回归发现以下缺口，并分别补充失败测试：

1. 将 asyncio.timeout_at 跨生成器 yield 使用，遇到 ChatService 在不同任务中读取下一事件时会破坏截止时间。改为每次 anext 使用父阶段剩余时间的 wait_for，验证超时会关闭上游。
2. 任意 Agent 结果中的预览编号曾能标为待确认。增加 SQL 审计/用户/会话/类型/状态/过期校验，覆盖伪造事件、外人预览、错误会话和审计不匹配等情况。
3. 真实 SDK usage 含嵌套明细/null，直接传入 dict[str,int] 会使已有正文最终变成 AGENT_UNAVAILABLE。通过真实 SDK + HTTP 替身复现后，在回答边界只提取三个有效非负整数 token 计数，保留严格 AgentResult。
4. 在线文字“确认”虽没有创建业务结果，模型仍重复查询并替换预览。增加专业业务 Agent 的严格整句确认分支，真实复验达到零工具/零新预览。
5. 业务适配器在流创建前抛异常时，生产任务可能退出而消费者继续等待。将流创建纳入异常传递，测试确认消费者立即收到异常；聊天执行器再转换为安全错误。
6. 前端原先收到 RESULT_PERSIST_FAILED 后只显示本地失败。改为读取运行快照核对最终 SQL 状态，保留一次 POST 边界；新增损坏 metadata/越能力完成事件校验。

## 自动化验证

最终源码后端全量：**433 passed / 2 skipped / 7 warnings，66.90 秒**。相对独立路由阶段新增 **80 项**后端测试，位于 test_specialist_contracts.py、test_specialist_tools.py、test_specialist_answers.py、test_auto_chat.py、test_auto_integration.py。

使用已有 campus-smart-backend 镜像提供依赖，当前 backend 源码只读挂载到 /workspace/backend，无网络、不重建镜像、不访问用户业务库。在仓库根目录执行：

~~~powershell
$autoBackendSource = (Resolve-Path -LiteralPath 'backend').Path
docker run --rm --network none --mount "type=bind,source=$autoBackendSource,target=/workspace/backend,readonly" --workdir /workspace/backend -e PYTHONDONTWRITEBYTECODE=1 campus-smart-backend python -m pytest -q --tb=short -p no:cacheprovider --basetemp=/tmp/specialist-auto-verified
~~~

2 个跳过项是未配置 TEST_MYSQL_URL/TEST_REDIS_URL 的专用外部依赖用例。7 个警告沿用现有用例：1 个故意构造非法 Embedding 数据的 Pydantic 序列化警告、6 个 Chroma 配置弃用警告。没有新增失败。

Windows 本机也执行过新旧聊天/RAG/工具回归 **64 passed**、专业工具与原工具回归 **38 passed**；最终全量以上述 Linux 结果为准。测试用例采用临时 SQLite 或真实 Alembic 迁移，业务集成使用真实模型 SDK + HTTP 替身，覆盖两轮预约/账单补槽、文字不确认、独立 HTTP 确认与重复确认只创建一条结果。旧显式模式、权限、幂等、RAG 来源和独立只读路由均包含在全量回归中。

前端在 frontend 目录执行 npm test 与 npm run build：最终 **30 passed**，vue-tsc 和 Vite 生产构建通过（Vite 5.84 秒）。相对前阶段新增 7 项自动模式测试；已有业务确认、来源、迟到事件和会话切换用例全部通过。构建保留原有大于 500 kB 的 chunk 提示，本阶段未进行打包拆分。

## 真实模型功能抽样

最终运行 cbe7fb7a30：**9/9 场景通过**，真实供应商请求 **22 次**：分类 8 次、回答流 6 次、工具决策 8 次；纯问候使用规则分类，纯确认不调用回答/工具。各调用零自动重试。

| 场景 | 结果 |
| --- | --- |
| 普通问候 | general_agent，answered |
| 校园资料预约规定 | knowledge_agent，真实回答含有效 S1 引用 |
| 查询场馆列表 | venue_agent，实际调用 list_venues |
| 查询本人账单 | billing_agent，实际调用 list_bills |
| 同时查询场馆与账单 | multi_agent，needs_split/skipped，无 Agent/工具/回答流 |
| 无上下文“那个呢” | clarification，needs_clarification/skipped |
| 预约只给场馆 | venue_agent，草稿补槽追问 |
| 第二轮补充日期/时段 | venue_agent，本轮审计对应有效待确认预览 |
| 第三轮文字“确认” | 固定按钮提示，无工具调用、无新预览、无业务结果写入 |

独立 Alembic SQLite 最终为 **Reservation=0、Bill=0、BusinessPreview=1**。本次没有发送业务 confirm 请求；独立确认幂等由上述集成测试验证。对话和草稿/预览允许在验收隔离库内持久化。

范围是 ASGI HTTP/SSE + 真实分类/回答/function calling + 独立 SQL。知识检索输入为受控虚构证据，不能称为真实 Embedding/Chroma/重排全链路验收；本轮未驱动浏览器、真实 MySQL/Redis 或重新构建交付镜像。回答非空/引用/工具及业务状态通过检查，未进行正式语义质量评分。

保留两次失败历史：f4c6d86be7 因 SDK usage 边界错误仅 2/9，通过修复后 36952c5656 为 8/9（文字确认重复生成预览，Reservation/Bill 仍为 0）；增加纯确认固定分支后完整复验达到 9/9。它们是发现问题后修复复验，不是忽略失败挑选成功。原始脱敏报告和验收库位于 .data/specialist-auto-online/，不会提交。

三次运行合计 66 次真实模型请求（19 + 25 + 22）；22 次仅指最终通过的运行。没有用正式业务数据或付费评审模型。

可复跑入口为 [scripts/online/auto.py](../scripts/online/auto.py)，使用说明见 [在线脚本说明](../scripts/online/README.md)。它由本轮一次性隔离脚本整理，补充非零失败退出与配置检查，已进行语法验证；避免仅因整理脚本再次产生付费请求。显式运行会读取模型配置并产生费用，每轮最多 35 次请求。

## 使用与后续

现有 .env 未自动更新。配置有效 LLM_* 与 INTENT_ENABLED=true 后重启源码后端，在工作台选择“自动”；场馆/账单还需 AGENT_ENABLED=true，资料还需有效 RAG 配置和 RAG_ENABLED=true。未选中的服务关闭不影响 general。没有新增 AUTO_ENABLED，配置组合已同步 .env.example、可选 Compose 与 README。

**历史阶段说明（2026-12-16）**：当时尚未实现跨 Agent 任务分配、依赖执行、并发、汇总和部分失败；后续 M1/M2a 已按新的 Planner/ReAct 设计实现。正式 Accuracy/F1、置信度/距离校准、P95、认证、公开部署及新增 auto 的真实浏览器验收继续单列。用户已有后端与默认交付镜像没有加载本轮源码，不能把旧进程当作新功能运行证据。当前状态以 [MCP/编排实施记录](implementation-mcp.md) 与 [交接](HANDOFF.md) 为准。

文档收尾检查：18 份变更 Markdown 的 192 个本地链接、围栏闭合与 NUL 检查通过；变更 Python 文件通过 AST/语法检查，git -c core.whitespace=cr-at-eol diff --check 通过。Git 的 LF/CRLF 转换提示没有作为功能失败；未修改 .env、迁移目录和依赖清单。
