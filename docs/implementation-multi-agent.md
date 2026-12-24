# 多 Agent M1 实施记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

更新日期：2026-12-16。用户授权按已编写方案实现多 Agent 编排。本轮完成 M1 独立任务的 Planner、并发执行、部分失败、持久化和前端展示。设计见 [multi-agent-orchestration](design/multi-agent-orchestration.md)，逐项原计划及实际差异见 [计划](superpowers/plans/2026-12-16-multi-agent-orchestration.md)。默认开关仍关闭，开发环境尚未迁移或启用。

## 实现范围

- PlannerService 通过可替换 PlannerModel 调用一次模型，严格 JSON 校验、16 KiB 限制、目标集完整覆盖、原文片段校验，服务端生成 t1–t4。重复键、非有限数、额外字段、依赖数组、未知能力均拒绝。明确条件、数据依赖、同域多笔预览先保守提示拆分，其他语义由 Planner 判断；不宣称覆盖所有自然语言依赖。
- AgentExecutor 从单目标 dispatcher 提取，共享事件顺序、目标、来源、预览与 deadline 校验。专业 Agent 接收原问题及分配范围；RAG 仅用分配片段检索。业务底层重建 system 时再次加入范围，保留工具白名单和独立确认边界。
- PreparedMemory 一次加载/摘要后冻结为 tuple，各消费者生成独立消息列表；Planner、RAG、业务和普通问答复用快照。父轮次结束才刷新缓存。摘要规则保留失败、未执行和待确认限定。
- MultiAgentOrchestrator 每运行独立实例，默认并发 2、最多 4 个不同目标，单协调者写 metadata。worker 队列有界；开始状态提交后才放行工具；工具额度互斥共享，消耗后不退款。
- 子回答先缓冲并验证，快照提交后发 task_result/task_error，最后按计划顺序确定性汇总。一个任务失败不取消兄弟；所有失败为父错误。局部超时尽量保留成功结果，父取消/审计/存储/归属故障停止整轮。
- metadata v3 保存任务结果、来源和真实预览，兼容旧 v1/v2，幂等指纹仍 v2。Repository 拒绝改写已落库计划身份和终态任务；异常清理只使用最近已确认提交的快照。租约恢复保留完成任务，仅中断未完成任务，不重放 Planner/工具。
- Alembic 新增 0005_tool_task_id，增加可空 tool_calls.task_id 和 (run_id,task_id,created_at,id) 索引。旧调用 null；新调用校验属于正在运行的父计划。历史、快照与工具 SSE 保留归属；预览检查匹配 task_id，防止兄弟冒领。任务关闭后以 SQL 审计结算尚未发终态的工具状态。
- 预览成功但回答失败时，按成功审计回收并验证 preview_ids；失败卡明确提示存在已保存预览。前端业务面板通过授权 GET 获取完整预览，逐份确认。聊天阶段不创建 Reservation/Bill。
- 前端严格解码 v3，维护规划/任务状态，分组显示工具、来源和可展开结果。局部错误不结束流；断线/停止/父错误走 GET 恢复，不自动重发 POST。旧显式模式及 auto 单目标兼容。
- Settings、.env.example、可选 Compose 同步预算和默认关闭开关。没有新增依赖、框架、队列或子运行。

当前 usage 无法覆盖分类、摘要、工具决策等全部调用，整轮 usage=null、usage_breakdown.complete=false，不把未知值计为零。当前 Planner 适配器也不报告 usage。

## 验证及失败修正

后端新增 8 个测试文件：test_multi_contracts、test_planner、test_multi_memory、test_multi_tools、test_multi_dispatch、test_multi_orchestration、test_multi_chat、test_multi_integration；扩展迁移及原有审计/超时测试。前端新增 multi.test.ts 和实际组件渲染测试，沿用已有业务确认交互测试。

TDD 先运行缺少类型/入口的测试，再实现；已有方法的新约束先观察具体断言失败，包括工具归属未拒绝、迁移缺列、记忆缺 prepare、终态可篡改、审计失败未结构化、未提交状态无隔离、未结算工具、历史假完成和 Planner 超时映射。定向通过后运行全量。

测试不连接真实供应商。集成使用真实模型 SDK + HTTP 替身、生产专业 Agent/工具服务、真实 SQL、Alembic 临时 SQLite 和 ASGI HTTP，覆盖两份独立业务预览、部分失败、预览后回答失败、引用归属、权限隔离、独立确认/重复确认、历史恢复及父取消。同步屏障验证并行与并发槽，不靠耗时推断。

失败修正：

1. Windows pytest 默认临时目录权限不足，定向测试改用项目 .data 隔离目录；最终全量复用已有 Linux 依赖镜像、只读挂载源码、禁用网络，临时文件在 /tmp，没有重建用户服务。
2. 首个业务集成误用同一测试确认幂等键，两份预览按既有规则返回 409。改为每个预览独立键，保持真实业务边界。
3. 旧超时用例的 50ms 可能在 SQLite 读写时耗尽，没进入分类器。改成进入分类器时重调实际父 timeout deadline，可靠验证取消和持久化，不放宽生产预算。
4. 审查补上未提交候选与已提交快照隔离、终态不可改写、审计故障父级终止、取消后的工具审计结算、前端完成状态一致性、适配器输出复验及供应商超时映射。

前端最终 npm test 为 **37 passed**，npm run build 通过，保留 Vite 既有大 chunk 提示。后端最终全量结果以本记录末尾为准。

~~~powershell
# 仓库根目录，源码只读挂载，复用已有依赖镜像；不使用业务库或网络
$multiBackendSource = (Resolve-Path backend).Path
docker run --rm --network none --mount "type=bind,source=$multiBackendSource,target=/workspace/backend,readonly" --workdir /workspace/backend -e PYTHONDONTWRITEBYTECODE=1 campus-smart-backend python -m pytest -q --tb=short -p no:cacheprovider --basetemp=/tmp/multi-final
~~~

~~~powershell
# frontend
npm test
npm run build
# 仓库根目录
git -c core.whitespace=cr-at-eol -c core.safecrlf=false diff --check
~~~

迁移测试包含 MySQL 离线 DDL 编译、SQLite base→head→0004→head→base；业务集成通过真实 Alembic 建库，没有把 create_all 当迁移验证。

## 启用与回退

代码 head 为 0005_tool_task_id，开发数据库未执行本轮迁移，原有进程未重启。新后端工具 ORM 会读取 task_id，因此即便开关关闭，也应先迁移再启动新代码。

1. 在准备启用的环境备份并执行 D:/condaenv/campus-smart/python.exe -s -m alembic -c backend/alembic.ini upgrade head。
2. 部署兼容 v3 的前端及后端；设置 LLM_*、INTENT_ENABLED=true，按目标启用 AGENT_ENABLED/RAG_ENABLED。
3. 设置 MULTI_AGENT_ENABLED=true 后启动新后端，在工作台选择“自动”。默认 chat 不变。预算见 .env.example，实际配置须满足父超时交叉约束。
4. 回退新多任务请求可关闭开关，保留 v3 解码与审计列以读取历史；不要在有多任务记录时直接删除列或使用无法读取 v3 的旧客户端。

以上为运行步骤，本轮没有代执行。开发库实际版本以 alembic current 为准，不把代码 head 当作已应用版本。

## 已知限制与后续

- M1 仅独立任务、每域一个任务；依赖/条件、同域多笔预览、DAG、重规划、自由融合回答仍属于 M2。
- Planner 只做来源子串和类型/覆盖校验，不能证明语义完全正确。保守条件规则可能多拒绝，隐含依赖仍有模型遗漏风险，需要后续真实模型功能抽样。
- 本轮没有付费在线调用、真实 MySQL 并发/Redis 专用复验、浏览器端到端验收、Docker 交付镜像重建或正式质量评测。组件测试编译并渲染真实 MultiAgentStatus，不代替浏览器交互验收。
- 未配置 TEST_MYSQL_URL/TEST_REDIS_URL 的两个专用依赖测试跳过。SQLite 不等于 MySQL 并发验证，既有阶段依赖验收不当成本轮多任务验收。
- 未修改真实 .env，未迁移/重启现有环境，未创建提交或推送。所有既有未提交改动保留在同一工作区。

## 最终验证结果

最终当前源码 Linux 全量：**482 passed / 2 skipped / 7 warnings，78.35 秒**。实际命令使用上述只读/禁网容器方式，basetemp=/tmp/multi-final-verified。两个跳过项为未配置专用 MySQL/Redis；七条警告来自既有无效 Embedding 测试输入和 Chroma 配置弃用。前端 **37 passed**，vue-tsc 与 Vite 生产构建通过（5.94 秒）；大 chunk 提示仍存在。最后应用代码变更为 Planner 供应商超时映射，定向通过后再次完成此全量；之后仅同步文档。

文档最终检查覆盖当前变更的 23 份 Markdown、253 个本地链接、新设计/计划的 2 个 JSON 与 4 个 Python 代码块，围栏/示例语法/占位符检查均通过。命令为 D:/condaenv/campus-smart/python.exe -s .data/check-multi-final.py（本机忽略的辅助脚本）；上述 diff --check 退出码为 0。检查器读取实际换行及链接，不沿用文档准备阶段的检查结论。
