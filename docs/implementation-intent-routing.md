# 意图识别与独立路由实施记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

更新日期：2026-12-16。用户已确认采用独立路由接口、四类意图、严格简单表达规则 + 一次 LLM 多标签识别。接口、定向验证、最终源码 Linux 全量回归、前端测试/构建及真实模型功能抽样均已通过。设计见 [intent-routing](design/intent-routing.md)，计划见 [实现计划](superpowers/plans/2026-12-16-intent-routing.md)。

## 影响范围

- 新增 POST /api/v1/intent/route，输入 conversation_id/message，复用服务端开发身份与资源归属检查。
- 新增 IntentRequest/IntentScores/IntentClassification/IntentRoute、IntentClassifier 协议、分类提示和 IntentRoutingService；OpenAIModel 新增 classify_intent 方法。模型只输出分数及歧义标志，静态映射产生目标，结果固定 execution_status=not_dispatched。
- 新增 INTENT_ENABLED/INTENT_TIMEOUT_SECONDS/INTENT_MIN_CONFIDENCE/INTENT_INPUT_MAX_TOKENS；.env.example 与可选 Compose 同步。没有新依赖或数据库结构变更，迁移 head 仍为 0004_business。
- 当前聊天 chat/knowledge/tools、SSE、幂等、工具白名单、业务预览和独立确认保持原协议。前端页面不自动调用路由，专业 Agent 和多 Agent 执行后续实现。

路由没有业务工具访问，也不创建消息、ChatRun、草稿、预览、预约或账单。API 测试逐表比较 Base.metadata 中所有表的记录数，重复请求也没有新增状态。SQL 权限检查先于纯表达快捷返回与模型调用；失败/未完成运行的消息不传给分类模型。

## 调用方式

保留已有 .env，按需增加 INTENT_ENABLED=true，然后重启源码后端；其余配置沿用 LLM_*。默认开关关闭，关闭时返回 INTENT_NOT_CONFIGURED。工作区 .env 本轮没有修改，用户原有后端进程也没有重启。

开发环境先通过 POST /api/v1/conversations 创建会话，然后在 API 文档或 HTTP 客户端提交：

```http
POST /api/v1/intent/route
Content-Type: application/json
X-Demo-User-Id: demo-user

{
  "conversation_id": "<刚创建的会话 UUID>",
  "message": "查一下我的场馆预约和待缴账单"
}
```

成功响应沿用 data/error/request_id。以上请求的预期 data.route_type 为 multi_agent，target_agents 为 venue_agent/billing_agent。只有单意图时为 single_agent；不明确或全部分数低于门槛为 clarification，目标列表为空。结果不是后续执行的授权凭据。完整字段见设计文档。

## 测试先行与离线验证

使用本机 D:/condaenv/campus-smart/python.exe -s。先分别运行新测试，确认因缺少服务/模型方法/HTTP 端点失败，再实现。

- 服务/Schema 第一批：38 failed → 38 passed。
- 模型协议第一批：24 failed → 新旧模型协议合计 44 passed。
- API 第一批：修正系统临时目录权限后 16 failed（端点未注册）→ 16 passed，70.12 秒。
- 复查补充：旧版 function_call 与分类器未预期异常的失败测试触发两个缺口，修复后服务/分类协议合计 65 passed，3.17 秒。

API 测试使用临时 SQLite；不依赖用户业务库、已有 Redis 或本机向量目录。系统 Temp 的 pytest 用户目录拒绝访问，因此显式设置 --basetemp 到忽略目录 .data 下的新路径；不删除或重用已有运行产物。

定向命令（工作目录 backend；basetemp 每次换新目录）：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest tests/test_intent.py tests/test_intent_model.py -q --tb=short
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest tests/test_intent_api.py -q --tb=short --basetemp=../.data/pytest-intent-green-20261216-a
```

后端全量命令（工作目录 backend）：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest -q --tb=short --basetemp=../.data/pytest-intent-full-20261216-a
```

最终源码 Linux 全量 **353 passed, 2 skipped, 7 warnings，60.03 秒**。跳过未配置 TEST_MYSQL_URL/TEST_REDIS_URL 的两个专用依赖测试；警告为既有 Embedding 错误样本序列化与 Chroma 配置弃用提示。运行方式为复用已有依赖镜像，只读挂载当前 backend 到 /workspace/backend，禁用网络、字节码写入与 pytest 缓存，临时文件仅在容器 /tmp。命令从仓库根目录运行：

```powershell
$intentBackendSource = (Resolve-Path -LiteralPath 'backend').Path
docker run --rm --network none --mount "type=bind,source=$intentBackendSource,target=/workspace/backend,readonly" --workdir /workspace/backend -e PYTHONDONTWRITEBYTECODE=1 campus-smart-backend python -m pytest -q --tb=short -p no:cacheprovider --basetemp=/tmp/intent-final
```

第一次 Linux 补充检查将 backend 挂载到 /app，破坏迁移测试所需仓库层级，因此 /backend/alembic.ini 不存在，出现 1 failed/21 setup errors。修正挂载路径后在最终源码全量通过；该失败属于验证命令配置，不修改应用迁移代码。

Windows 全量也已结束：**349 passed, 3 skipped, 7 warnings**。该进程较早启动，收集了 352 项，未包含最后补充的 3 项测试和对应修正；第三个跳过项为 Windows 符号链接权限测试。期间发生会话/宿主长时间中断，报告的总墙钟时长不能用作应用性能数据。最终源码验证以 Linux 全量 355 项和补充定向验证为准。

前端（工作目录 frontend）：npm test **23 passed**；npm run build 的 vue-tsc 与生产构建通过，Vite 7.88 秒。现有大于 500 kB 的 chunk 提示仍存在，本轮没有调整打包方案。

## 真实模型功能抽样

通过当前源码应用的 ASGI HTTP 接口调用真实供应商，单独从配置中取得 LLM_*，明确关闭本次应用的 RAG/Agent 和 Redis。在 .data/intent-online/fb414921fd/ 创建独立 SQLite，使用 Alembic upgrade head 建表；不访问本机业务数据库、已有 Redis 或 Chroma。原始合成问题及决策在该目录 result.json，不随仓库提交；没有把真实密钥/模型端点或完整提示复制到记录。

| 场景 | 预期与实际结果 | 本次接口耗时 |
| --- | --- | --- |
| 你好 | general 单目标，prefilter，无模型调用 | 16 ms |
| 学校体育馆预约规定 | knowledge 单目标 | 2030 ms |
| 查询空闲时段并预约 | venue 单目标 | 953 ms |
| 查询本人待缴账单 | billing 单目标 | 734 ms |
| 查询本人预约和账单 | venue + billing 多目标 | 1217 ms |
| 预约规则，再帮我预约 | knowledge + venue 多目标 | 1000 ms |
| 无上下文的“那个怎么弄” | clarification，无目标 | 688 ms |

7/7 场景通过，共 6 次真实模型请求，未重试。调用路由前后所有表计数一致；准备阶段创建会话和迁移种子不算路由写入。上述耗时只是功能样本，不代表 P95 或性能验收。

后续状态（2026-12-16）：四专业 Agent 与聊天 auto 已实现，见 [实施记录](implementation-specialist-agents-auto.md)。下列限制描述独立路由阶段，本独立接口继续只读。

## 已知限制与后续接入

- 当前是路由决策能力，前端仍手选模式；目标 Agent 没有执行，multi_agent 不代表已经拆分、并发或聚合任务。
- 使用一次 LLM 分类，只有纯简单表达走规则。模型失败为结构化错误，不做 Embedding/关键词融合降级或自动重试。
- 门槛 0.70 是开发初始值，分数是模型自评；正式 Accuracy/Macro-F1、置信度校准和压测未执行。
- 真实抽样采用 SQLite 和 ASGI HTTP；Linux 回归复用镜像依赖并挂载源码，没有为本轮重新验收专用 MySQL/Redis、浏览器或构建新的 Docker 交付镜像。既有功能证据仍按原记录保留。
- 身份仍是开发演示上下文，公开部署前需要正式认证。路由不扩展私人数据权限或业务写权限。
- 当前分支和所有未提交改动保留，未创建提交、推送或 PR。
