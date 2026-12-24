# 真实在线模型联调实施记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

日期：2026-12-15，Asia/Shanghai。用户授权在现有配置上执行功能验收，正式质量测评与优化继续后置。

## 验收结论

**本轮约定的真实在线功能验收已通过：9 组场景、15 次聊天响应，机械断言和逐条内容核对均通过。** 用户确认此前 API 欠费并充值后，重新授权复验；全新隔离栈 campus-online-8a258ac33f 完成真实 LLM/Embedding、BM25、Chroma、本地重排、SQL/Redis、业务确认与重启后的实时检索。内部工具标记修复后的预约/账单“确认”回复正常，未触发未授权写入。

首轮内容失败、修复和充值前 402 记录保留在下文。当前无在线阻塞。本轮未修改 .env、密钥或模型预算，没有切换替身来冒充在线通过。正式质量评分和优化仍后置。

## 充值后完整复验

最终报告为 .data/online-smoke/campus-online-8a258ac33f/result.json，回答核对见同目录 semantic-review.json，合并报告为 .data/online-smoke/acceptance-20261215.json。

| 场景 | 结果与耗时 |
| --- | --- |
| 普通 SSE、历史、快照和身份隔离 | 通过，2.781 秒 |
| 真实 RAG 问答、改写追问、来源及无降级 | 通过，8.656 秒 |
| 场馆、空闲时间、初始本人账单自然语言查询 | 通过，13.453 秒 |
| 预约两轮预览、文字不确认、明确确认、幂等和权限 | 通过，19.532 秒 |
| 账单两轮预览、文字不确认、明确确认、幂等和权限 | 通过，16.000 秒 |
| 确认后自然语言查询本人预约与账单 | 通过，6.343 秒 |
| 业务状态及历史来源恢复 | 通过，0.032 秒 |
| 重启后已确认业务与来源读取 | 通过，0.078 秒 |
| 重启后重新执行真实检索与回答 | 通过，4.343 秒 |

全部 15 条回复逐条审阅，没有内部 DSML 标记。资料回答的 5 本/30 天与原文及对应引用一致；重启后新问题也回答三十天。查询的场馆/时段与 query-truth.json 一致。预约确认回执及自然语言查询均为 gym-a、2099-12-30、18:00–19:00；账单均为场馆费用 20.25 元、2099-12-31，回复中的真实结果 ID 与确认回执一致。文字“确认”只引导用户点击界面按钮且无写入；脚本用独立 HTTP 明确确认，重复相同幂等键返回相同回执。

最终运行计数：回答流 15、工具决策 25、改写 1、查询 Embedding 3、BM25 3、本地重排 3；两份资料导入另有 Embedding 2 批。追问改写为“图书馆借阅期限是多久？”，2.078 秒。三次检索均无 degraded_steps，重启后也有真实 Embedding/BM25/本地重排调用。精确费用未从响应取得，不按调用数推算账单。

观察到预约文字确认阶段执行了一次只读 list_reservations，回答明确当时还无已确认记录；该查询在工具决策阶段通过白名单执行，没有越过独立确认边界。功能验收接受此行为；没有要求模型在所有自然语言场景选择唯一调用序列。

四轮测试资源均已清理，原有 redis 与 8000/5173 服务仍运行。源码修复没有重启用户现有后端；下次重新启动后端后生效，默认 Docker 镜像也需重新构建才能包含本次修复。

## 环境与方法

- 宿主 Windows 的 Conda Python 3.11，后端单进程、无 --reload，隔离端口 18019。
- 使用现有 .env 的真实 LLM、独立 Embedding、真实本地重排工作进程；Chroma、BM25/RRF 和业务服务使用实际实现。
- 每轮使用随机命名 MySQL 8.4/Redis 7 容器、专用 campus_online_test 数据库、独立卷和 Chroma 目录。通过 Alembic 到 0004_business，导入两份公开虚构资料，各 3 个片段。
- 标准库 HTTP 客户端请求实际 FastAPI/SSE，使用两个开发身份验证所有权。不是浏览器自动化；此前阶段 5 的浏览器结果另记。
- 机器断言检查字段、事件、状态、权限和持久化；本轮由 Agent 逐条对照虚构原文与业务事实审阅回答，无额外 LLM judge、评分、Recall/MRR 或参数校准。

设计见 [online-acceptance.md](design/online-acceptance.md)，复现与副作用见 [脚本说明](../scripts/online/README.md)。

## 第一轮实际结果

运行目录为 .data/online-smoke/campus-online-66346f8566。机械报告 result.json 中的 passed 是初步断言结果，必须结合 semantic-review.json；后者判定内容验收失败。

| 场景 | 实际证据 | 判定 |
| --- | --- | --- |
| 普通聊天 SSE | 多个文本增量、done、快照/历史精确一致，另一身份 404；2.546 秒 | 通过连接与恢复检查 |
| 资料问答及追问 | 回答最多 5 本、借阅 30 天，均引用 [S1]；原文明确写五本/三十天，来源正文可回查；6.375 秒 | 通过这两个功能样例 |
| 真实改写 | “那借阅期限呢？”改为“图书馆每人借阅图书的借阅期限是多久？”，needs_clarification=false，1.062 秒 | 通过 |
| 三个自然语言查询 | 实际调用 list_venues/check_availability/list_bills，历史含成功审计；回答两个固定场馆、两个空闲时段、初始无本人账单；9.500 秒 | 通过初始只读场景 |
| 预约多轮与确认 | 缺字段追问，完整快照为 gym-a/2099-12-30/18:00–19:00；文字确认后仍无结果；HTTP 明确确认后本人一条，重复确认相同回执，其他身份不可读；15.157 秒 | 通过 |
| 账单多轮与确认 | 快照为 facility_fee/20.25/2099-12-31；预览及文字确认均未创建，独立确认后创建且幂等、隔离；11.109 秒 | 业务断言通过，最终文本失败 |
| 持久化及重启 | 已确认预览、历史来源和来源正文在重启后仍可读 | 通过读取恢复；未检验重启后新检索 |

调用计数：回答流 12、工具决策 17、改写 1、查询 Embedding 2、本地重排 2；资料导入另有真实 Embedding 2 批。RAG 两轮 degraded_steps 均为空，没有回退替身。第一版未计数 BM25，但真实实现按启用配置接入且无分路失败；新版计数入口已补充 BM25。

直接能力探针另成功完成：聊天连接 1.62 秒，改写 2.64 秒，生成 list_venues 工具决策 0.67 秒。计数不代表费用或质量得分，供应商实际扣费未在响应中提供。

回答事实核对：stream-01/02 的 5 本与 30 天对应 demo/knowledge/library-policy.md 的“借阅”段；stream-03/04 的场馆和时段对应迁移后的固定目录及 SQLBusinessAdapter；stream-07/10 的日期、时段和金额与用户输入及服务端预览逐项一致。第一版未保留独立业务数据快照，使用固定目录源码和实际 API 断言核对；新版已补充 query-truth.json 和确认回执文件。

## 发现的问题与修复

stream-11.json 中，账单预览后用户输入“确认”，最终回答出现 `<｜DSML｜ calls>` 和 list_bills 内部标记，没有自然语言说明。工具阶段并未执行该伪调用，账单也未由聊天文字创建。先前只检查“非空文本 + done”的断言不足以发现该问题，内容审阅将本轮总体判为失败。

修复 Agent 最终生成提示，明确此时只输出自然语言，文字确认应引导用户点击按钮。增加流式标记识别，只暂存可能组成 `<｜DSML｜` 的前缀；即使标记跨多个增量也不会泄漏到前端。发现完整标记返回现有 MODEL_TOOL_RESPONSE_INVALID，不执行其中的调用，不自动重试；已成功的工具审计和待确认预览仍可恢复。普通小于号、字面前缀、usage 及结束标记保持正常。

TDD 证据：先运行新增测试得到 **2 failed / 8 passed**，修复后加入实际 API/SSE 持久化边界检查，Windows 定向 **12 passed**。端到端替身回归确认 error 而非 done、标记不进正文、快照 failed、成功工具记录保留、预览 pending_confirmation、无账单写入。没有将替身测试视为在线复验成功。

## 充值前的阶段性阻塞

1. campus-online-9f92f0bf4b：干净迁移成功，首份资料的真实 Embedding 返回 402，安全代码 EMBEDDING_REQUEST_REJECTED，报告 blocked。
2. campus-online-757ba0470a：明确排除 RAG 的业务复验，真实聊天/决策返回 MODEL_REQUEST_REJECTED，未能完成修复后场景。该版脚本在独立场景间继续了少量调用；已补充遇供应商认证/拒绝/限流/连接失败时立即停止的逻辑。
3. 单次有界诊断：聊天模型同样 HTTP 402，无自动重试。产物 .data/online-smoke/provider-status-final.json。此后停止在线请求。

当时尚未完成修复后的真实“确认”回复、确认结果的自然语言查询和重启后的真实新检索；用户充值后的最终完整复验已补齐以上项目。失败报告仍保留，不能把它们改成通过记录。

## 回归与清理

| 验证 | 结果 |
| --- | --- |
| Windows 定向 Agent/业务 SSE | 12 passed，17.04 秒 |
| Linux 后端全量（交付镜像，只读挂载当前源码） | 272 passed, 2 skipped, 8 warnings，56.46 秒 |
| 前端测试 | 23 passed |
| TypeScript/生产构建 | 通过，Vite 6.02 秒；既有大包提示保留 |

Linux 跳过两项未配置 TEST_MYSQL_URL/TEST_REDIS_URL 的自动化；专用依赖自动化在阶段 6 已有通过记录，本轮另运行真实 MySQL/Redis 的 HTTP 场景。7 项既有告警来自非法 Embedding fixture 和 Chroma 旧配置；第 8 项是只读挂载导致 pytest 缓存不可写。未为消除告警而扩大测试范围。

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s scripts/online/run.py
& 'D:/condaenv/campus-smart/python.exe' -s scripts/online/run.py --business-only
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests/test_agent.py backend/tests/test_business_chat.py -q --basetemp .data/test-tmp/online-guard-final --tb=short
$repoPath = (Get-Location).Path
docker run --rm --mount "type=bind,source=$repoPath/backend,target=/workspace/backend,readonly" -e PYTHONPATH=/workspace/backend campus-smart-backend:latest python -m pytest /workspace/backend/tests -q --basetemp /tmp/online-tests --tb=short
npm --prefix frontend test
npm --prefix frontend run build
```

四轮隔离容器、数据卷及后端/重排子进程均已清理；原 redis 和开发端口 8000/5173 保留。未改开发业务库、现有 Chroma 或 .env。总报告 .data/online-smoke/acceptance-20261215.json；诊断产物在忽略目录，不提交原始模型回答。

本轮未覆盖长对话触发滚动摘要、浏览器对真实模型的交互、正式登录认证、压力/故障注入、正式问答质量测评。可选 local-rag Linux 镜像仍按阶段 6 记录单列。代码修复尚未重建默认交付镜像或重启用户现有服务；下次按文档启动后生效。
