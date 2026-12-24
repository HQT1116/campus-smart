# MCP 四领域工具与学术 Agent 实施记录

日期：2026-12-21。用户已授权在批准设计后实现代码。四个独立领域 Server、应用内 ToolGateway、论文适配和 academic_agent、路由 v2 / metadata v5、前端来源与恢复均已接入，默认关闭。设计见 [MCP](design/mcp-tools.md)、[学术 Agent](design/academic-agent.md)，进度映射见 [总计划](superpowers/plans/2026-12-21-mcp-tools.md)。

## 已实现范围

| 层 | 实现与边界 |
| --- | --- |
| 四领域 Server | venue 四工具、billing 两工具、knowledge_search、academic 的 search_papers/get_paper；各自独立 CLI/进程，Streamable HTTP |
| 平台网关 | 本地静态契约与发现准入、Agent/purpose 白名单、严格输入/输出、父预算、期限、SQL 审计；无动作自动重试、无静默本地回退 |
| 最终授权 | 各域独立服务凭据、Host/Origin/并发限制；Redis 短期单次票据绑定域/工具/参数/期限；业务/知识域 SQL 复核 owner/run/task/step |
| 业务预览 | 复用原领域服务；同事务关联准确 tool_call_id，响应丢失读已存 SQL；confirm 继续仅用户 HTTP 明确确认与幂等 |
| 知识库 | RemoteRagService 保留检索接口；knowledge_server 拥有公共索引/重排；工作历史最多 8 条/4000 UTF-8 字节，改写先占父模型预算；独立原文读取票据 |
| 论文 | 固定 arXiv Atom 元数据端点、有界读取、实际版本与日期、分页/容量和摘要片段标记；公共缓存、Redis 跨实例单请求与至少 3 秒起始间隔 |
| 学术 Agent | 最多 4 步含 finish、3 次论文工具、60 秒并受父期限约束；已观察/原文 ID 绑定、真实引用、比较至少两篇不同论文；私人记忆留平台内 |
| 编排与恢复 | 单目标 auto、M1、M2a；M1 五目标拆分零执行；M2a 支持五目标且保持每批 4/总任务 8/并发 2/最多 3 批/父动作 16/模型 40 |
| 版本与前端 | 旧 v1–v4 严格协议保持，新增独立 v5 三形态及五意图路由 v2；论文来源卡、任务状态、断流 GET 恢复与安全投影 |

MCP 本轮没有新增迁移；源码 head 为 0008_profile_memory。本次运行检查确认现有开发库仍为 0007，尚未升级；加载当前源码前需备份并执行 Alembic upgrade head，核对数据库到 0008 后再启动。

## 关键代码入口

- [网关](../backend/app/services/tool_gateway.py)、[本地九工具契约](../backend/app/services/tool_registry.py)、[官方 SDK Client](../backend/app/adapters/mcp_client.py)、[调用票据](../backend/app/adapters/mcp_context.py)。
- [领域装配](../backend/app/bootstrap/mcp.py)、[知识库生命周期](../backend/app/bootstrap/rag.py)、[独立启动 CLI](../backend/app/cli/mcp.py)、[内部传输及业务授权](../backend/app/mcp_servers/common.py)。
- [arXiv 适配](../backend/app/adapters/arxiv.py)、[论文服务](../backend/app/services/papers.py)、[公共缓存及限流](../backend/app/adapters/paper_cache.py)、[学术运行时](../backend/app/services/academic_runtime.py)。
- [v5 元数据](../backend/app/schemas/chat_metadata_v5.py)、[版本感知 SQL 授权](../backend/app/schemas/run_state.py)、[学术来源卡](../frontend/src/components/AcademicSources.vue)、[前端严格解析](../frontend/src/services/academic.ts)。

为保持旧协议严格性，v5 Planner/ReAct/状态模型和服务使用独立模块，没有全局扩宽旧枚举。后续可在不改变版本约束的前提下提取共享实现；当前存在维护重复代码的成本。

## 本地安装和启动

本轮以隔离环境 .data/mcp-venv 验证，未升级原 Conda 环境。官方 mcp 锁定 1.30.0；requirements.txt 及 Linux 约束文件已同步。实际运行应在选定 Python 3.11 环境安装依赖，不混用解释器。

~~~powershell
# backend 目录；python 指向选定环境
python -s -m pip install -r requirements.txt
~~~

继续使用本机 MySQL 和已有、后端可访问的 Redis，连接以 MYSQL_URL / REDIS_URL 为准，无需先启动整套 Compose。复制配置示例时保留自己的连接和模型配置；本轮没有修改真实 .env。

开启完整 MCP/学术能力时设置 MCP_ENABLED=true、ACADEMIC_ENABLED=true、INTENT_ENABLED=true，并分别填写四个互不相同的 MCP_*_SERVICE_TOKEN。业务 Agent 沿用 AGENT_ENABLED；知识库需要 RAG_ENABLED 及原 Embedding/索引配置。多目标沿用 MULTI_AGENT_ENABLED 与 PLANNER_LOOP_ENABLED。ACADEMIC_ENABLED 依赖 MCP_ENABLED 和 INTENT_ENABLED；所有字段及默认限制见 [.env.example](../.env.example)。服务凭据只在本机环境中填写，不放进命令参数、代码或日志。

四个终端分别执行，各命令只启动所选领域，不自动迁移或启动聊天/记忆后台任务：

~~~powershell
# 每个终端都在 backend 目录，使用同一个 Python 环境
python -s -m app.cli.mcp venue
python -s -m app.cli.mcp billing
python -s -m app.cli.mcp knowledge
python -s -m app.cli.mcp academic
~~~

默认地址分别是 http://127.0.0.1:8101/api/v1/mcp 至 8104；路径固定 /api/v1/mcp。平台使用现有 FastAPI / Vue 启动方式，后端不会替用户拉起 Server 子进程。只启用业务 MCP 时可以关闭 RAG/学术，不必启动对应 Server。学术问题从工作台 auto 模式进入，不增加第五个 answer_mode。

公共 Chroma 目录只由 knowledge_server 持有；导入/重建公共索引前先停止该 Server，再运行原维护 CLI，完成后重新启动。后端私人记忆向量资源保持独立。知识域在 ASGI lifespan 内获取资源，构造或重排启动失败时按逆序释放已获取资源。

关闭顺序为停止新聊天请求/等待或取消活动运行，停止后端，再停止四个领域进程。切回旧进程内路径需关闭开关并重新装配后端；运行中 Server 故障不会自动调用本地函数。已经写入的 v5 历史在关闭学术开关后仍可 GET 展示，GET 不重检、不调用模型。

现有 Docker Compose 尚未加入四个 MCP 进程及配置映射；本轮仅交付并验证源码入口。Linux 锁文件已做静态格式与顶层约束一致性检查，未重新构建 Linux 镜像，不能据此声称容器部署已验证。四个内部服务仅允许回环地址，正式认证和公开部署另做。

## 自动化验证

最终后端全量 **842 passed、9 skipped、13 warnings，274.31秒**；前端 **59 passed**，vue-tsc与Vite生产构建通过，后续修复仅涉及后端与文档，前端未再次变更。真实回环TCP与独立Redis **4 passed，6.19秒**，包含连接/响应期限回归。工作历史、上下文裁剪和连续取消修复及新增用例均已纳入本次后端全量；之后未改业务源码。pip check、compileall和alembic heads通过，head为0008_profile_memory。此前799/829项数字只作中间记录。

9项跳过涉及未配置外部MySQL/Redis及专用迁移地址、MCP Redis未在全量设置（随后单独通过）和Windows符号链接权限。13条警告来自已有Embedding非法响应序列化与Chroma配置弃用提示；构建保留单chunk大于500KB提示。真实模型/浏览器/部署验收不能由这些测试代替。

测试命令均在隔离依赖环境运行，SQLite/临时 Chroma 放独立临时目录，不指向开发业务库，不调用付费模型或真实 arXiv：

~~~powershell
# backend 目录：Windows 项目磁盘写入慢，数据库使用系统临时目录
$mcpTestRoot = Join-Path $env:LOCALAPPDATA ('Temp/campus-mcp-' + [guid]::NewGuid().ToString('N'))
& '../.data/mcp-venv/Scripts/python.exe' -s -m pytest -q -ra --basetemp $mcpTestRoot
& '../.data/mcp-venv/Scripts/python.exe' -s -m pip check
& '../.data/mcp-venv/Scripts/python.exe' -s -m alembic heads
# frontend 目录
npm test
npm run build
# 仓库根目录
git diff --check
~~~

新测试覆盖官方 SDK 发现/调用、关键 Schema 漂移隔离、服务凭据/票据重放/错域/参数绑定、并发身份隔离、预算一次预占、预览精确关联/丢响应恢复、缓存与跨实例限流、Atom 版本/分页来源校验、引用/两篇对比、取消结算、v5 SQL 任务权限/租约恢复/终态不回退、前端真实组件渲染与断流恢复。

[知识库跨层测试](../backend/tests/test_mcp_rag_chat.py) 覆盖显式 knowledge、单目标 auto、M1、M2a 的有证据/空证据/依赖失败 12 组合；[学术混合测试](../backend/tests/test_academic_mixed.py) 覆盖 M1/M2a 的成功/论文上游失败，确认已提交预览保留、尚未确认账单为零、历史与快照一致且 GET 零重放。这里的上游和模型均为替身，MCP Client/Server、SQL、HTTP/SSE 是真实实现。

独立真实依赖用例：回环 TCP 启动临时官方 Server；已有 Redis 的 DB15 中用随机 namespace 和有期限的键测试单次票据并发领取及两实例限流，只删除本测试创建的键，不 flush、不读取业务配置。运行命令：

~~~powershell
# backend 目录，仅显式配置的测试 Redis
$env:MCP_TEST_REDIS_URL='redis://127.0.0.1:6379/15'
& '../.data/mcp-venv/Scripts/python.exe' -s -m pytest tests/test_mcp_loopback.py tests/test_mcp_redis_live.py -q
Remove-Item Env:MCP_TEST_REDIS_URL
~~~

## 本轮定位与修复

- 发现准入只禁用关键 Schema 不匹配或重名的工具，不让一个漂移工具阻断同域其他合规工具。
- 改写历史必须有父模型预算；知识原文内部 HTTP 也经过统一 Host/Origin/服务身份检查。
- 学术筛选使用任务原文片段，避免把混合问题的账单到期日误当论文日期；显式筛选锁定后不允许模型改写。
- v5 SQL 授权除 owner/task/step 外，还从已存 Agent/purpose 核对工具能力；私人记忆步骤保持本地授权路径。
- finish 引用失败和取消都会结算学术步骤；重复取消不会取消正在执行的有界 SQL 结算。
- MCP HTTP 连接/写入/连接池等待与响应读取分开计时，响应仍受工具和父运行绝对期限约束；真实 TCP 延迟响应成功、到期失败且不重试均已覆盖。
- 学术模型接收冻结工作历史和旧摘要，按输入预算裁剪可选背景；当前问题保留，历史不进入论文 Server 票据，也不能给论文 ID/版本授权。
- 网关连续三次取消仍等待同一有界审计结算任务，避免后续取消打断 SQL 清理。
- arXiv 新旧 ID 拒绝非法月份，Atom startIndex 必须匹配请求，单篇读取不接受多条/错误总数。
- 同一运行多条待执行审计时，预览仍关联准确 tool_call_id；丢响应不得重放 prepare。
- 项目所在磁盘 10 次 SQLite 提交约 4.1 秒，系统临时目录约 0.03 秒；最终全测改用独立系统临时目录，没有放宽生产超时来规避问题。

## 实际限制

学术硬筛选的确定性绑定目前支持显式 author:/作者：、cs.CL 一类分类、ISO 日期及方向/范围、中文年份，不能声称覆盖任意自然语言作者/时间表达。分类校验为有界格式检查，未内置完整 arXiv 分类 taxonomy；上游无效分类按无结果/安全错误处理。ID 校验包含新旧结构和月份，不代表论文实际存在。

引用存在性、论文版本与最少两篇比较可以确定性校验；回答是否忠于摘要、有没有凭空补实验细节，仍需真实模型质量抽样。未验真实 arXiv 连通性、真实 LLM 学术质量、浏览器端到端、四进程长时间负载和 Linux 镜像交付。首版没有 PDF/全文、论文向量库、动态工具准入或正式用户认证。

本轮未改真实 .env、未迁移现有开发库、未重启用户服务、未提交或推送。测试与源码修改保留在当前工作分支，原有未提交文档内容按增量更新。
