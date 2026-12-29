# 实施与验证记录

本文件合并原13份模块实施记录、专项审计和交付证据。只保存可追溯的结果、重要问题及限制；现行规则在 [模块设计](README.md)，安装/迁移/维护命令在 [运行手册](deployment.md)。历史全量的测试数是当时源码范围，不能累加成当前覆盖数；历史模型/本机数据库/容器通过也不代表当前环境自动可用。

## 本次文档整理复验

本次仅整理技术 Markdown，没有修改应用代码、配置、数据库或索引，没有启动用户服务、执行迁移/付费模型请求。`智能客服.md` 保持原字节；文档数量、字数与链接检查见 [整理报告](documentation-audit.md)。工作区原有代码修改是此前任务保留，不属于本次文档改动。

| 检查 | 本次结果 | 证据和范围 |
| --- | --- | --- |
| 后端全量 pytest | 978 passed / 34 failed / 12 skipped / 13 warnings，319.67秒 | 本机Python3.11环境，-s；唯一系统TEMP目录；.data/documentation-pytest.xml与.log |
| 前端 npm test | 66 passed，无失败/跳过 | Node测试，包括组件编译/渲染与协议/store；.data/documentation-frontend-test.log |
| vue-tsc/Vite | 通过，Vite 9.28秒；既有JS bundle约1.36MB、大于500kB提示 | .data/documentation-frontend-build.log |
| 本地链接、锚点、围栏、字数、diff | 见整理报告 | 静态检查不执行文档中的维护命令 |

后端命令从根目录运行：

~~~powershell
$taskTestTemp=Join-Path $env:TEMP ('campus-docs-' + [guid]::NewGuid().ToString('N'))
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short --basetemp $taskTestTemp --junitxml=.data/documentation-pytest.xml
npm --prefix frontend test
npm --prefix frontend run build
~~~

34项失败与上一轮保留记录的未解决类别一致，本次未为它们改代码：

| 失败组 | 数量 | 实际涉及与解读 |
| --- | ---: | --- |
| 迁移 | 6 | test_agent_steps的4种部分DDL重入、test_memory_profiles迁移、test_memory_repository迁移；包含固定旧head及旧恢复序列与0009不匹配的问题，不能据此推定目标运行库损坏 |
| 历史范围 | 1 | test_chat_history_query的scope/owner/current/failed过滤 |
| 记忆决策预算 | 1 | test_memory_adapters的小窗口/服务端时间保留 |
| 私人索引核验 | 2 | test_memory_dependencies与test_private_memory；不能因为文档说有核验就宣称环境核验通过 |
| 情景原文回查 | 23 | test_memory_source；多项在当前会话过滤后没有命中，旧fixture/授权范围需逐例核查，不能统一放宽权限 |
| 跨会话集成 | 1 | test_three_level_memory_integration；预期跨会话内容未进入提示 |

12项跳过的具体原因以JUnit/pytest报告为准，包括未配置的真实MySQL/Redis/专用迁移或MCP Redis、Windows符号链接，以及不适用的Planner review组合。13条warning来自故意非法Embedding样本的Pydantic序列化提示及Chroma legacy配置弃用。未连接业务数据库核验版本、未执行真实模型/论文上游/浏览器端到端或重建镜像；这次测试不能覆盖这些验收层次。

本次通过978项只说明已运行用例的结果，不足以声明“后端全量通过”。尤其私人记忆功能应结合上述失败评估，不以历史某次全绿覆盖当前失败。

## 证据分层与复现原则

| 证据层 | 能证明 | 不能证明 |
| --- | --- | --- |
| Schema/单元 | 类型、不变量、错误分支和局部预算 | 自然语言意图和答案忠实度 |
| HTTP模型替身 + ASGI + 临时SQL | 真实传输、SSE/持久化/权限和恢复链路 | 供应商实际延迟/模型选择能力 |
| 真实Chroma/Embedding替身 | 索引读写、过滤、版本与正文回查 | 真实语义相关性 |
| 真实MySQL/Redis | 特定事务、锁、原子领取/TTL | 所有生产负载下的一致性 |
| 真实MinerU/重排 | 指定环境和样例的模型加载/解析/评分 | 任意版式质量、整套检索质量 |
| 真实在线功能抽样 | 固定合成样例在该时点的端到端功能 | 总体路由准确率/Recall/P95或长期稳定性 |
| 容器交付 | 对应镜像、配置和场景可复现 | 后续新增模块已纳入镜像 |
| 前端Node测试/构建 | 状态/组件/协议及TS可构建 | 真浏览器网络、交互和兼容性 |

涉及真实依赖的测试只使用显式专用 *_test 数据库、独立Redis DB/随机namespace、临时Chroma；未配置时跳过。在线验收另外读取真实模型配置并计费，不混入普通回归。所有本地报告在.data忽略目录，不是可随仓库保证存在的公开工件。

## 2026-12-28：共享文档结构切片

对应 [RAG设计](design/rag.md)。统一MD/TXT/PDF切片，解析/切片指纹升级，位置、哈希、顺序与前后链接仍由真实来源生成。变更不调整路由、目录召回权重、章节定位和阅读预算；旧文件不会因重启自动重切。

离线对比读取已归档“长期记忆”PDF的parsed.json，56块（15标题、41正文），正文3359字符，参数500/800/80；不调用OCR/在线Embedding，不写业务SQL/Chroma：

| 指标 | 原切片 | structured-v2 |
| --- | ---: | ---: |
| 片段数 | 41 | 10 |
| 中位字符长度 | 36 | 250.5 |
| 少于80字符 | 29 | 0 |
| 少于200字符 | 38 | 3 |
| 最大长度 | 454 | 776 |

忽略排版空白逐块核对，正文均保留；4片跨相邻物理页。旧归档代码已是普通text，本对比没有猜回代码类型；只有原件重新解析才能使用PDF code处理。该结果证明组织与内容保留，没有证明召回率或答案完整性提升。

受影响13个后端文件组合162 passed / 4 skipped / 4 warnings（51.97秒），前端66 passed、类型与生产构建通过。跳过为Windows符号链接和3种不适用Planner review组合；warning来自临时Chroma旧配置。覆盖共享切片、SQL版本升级/位置/失败保留、上传、MCP、阅读、检索与聊天。真实OCR/Embedding、业务重导入和浏览器未在该增量执行。

关键回归：围栏内井号/管道不误判、缩进/空行/行尾保持、长代码完整行拆片且平衡围栏、不重叠代码、表格表头重复、后续含管道标题不被吞、公式/单行超限明确拒绝；TXT不解释Markdown，PDF仅同章相邻页正文合并。新流水线相同原件创建新版，随后同指纹unchanged，失败保留旧活动版本。

## 2026-12-28：连续对话、补读和规划恢复

路由继续三路并行，分支截止后保留已完成结果并取消慢分支；近期8条completed跨归档读取，旧版/v5引用提供保守焦点，明确新任务优先。活动目录只提供标题和ID、15秒缓存/0.3秒可选等待；没有正文授权。知识阅读统一装配到本地/远端、显式knowledge、单Agent、M1和两版ReAct，最多3次补查、同版本/hash校验，10块与9000字节结果限制，局部覆盖必须披露。

回答模型在首字前瞬态失败最多额外一次；首字后保留文本、不重放。错误提示分清路由、规划、检索/阅读、生成和保存，只有真实预览才提示核对业务。流式拉取按每次anext计时，不跨yield持有任务绑定超时上下文，兼容聊天传输对不同异步任务的增量拉取。

用户首问“设计agent，如何设计长期记忆”曾进入全部五类且首次规划失败，已核对记录为零批/零任务、总耗时约16秒；用户体感约3–4秒不足以定位实际阶段。当时没有每路状态/分数，不能断言具体哪一路返回了什么。代码反例确认余弦从[-1,1]平移抬高弱相关，以及“如何设计”关键词缺失；修复后保留原始余弦、低于阈值不贡献，并补通用设计表达。四/五类、LLM超时、语义失败/可用的回归均选择general，真实ASGI链路不触发编排。

v4/v5共享planner_recovery，初始规划/复评合计一个额外瞬态请求，8秒每次、带退避抖动及父额度。首次耗尽明确零子任务；批后耗尽停派发、复核已提交报告、固定合并，保留预览/引用和termination.error，不再调用合并模型或重放业务。默认最小父预算从272调至280.6秒。日志intent_branches/planner_attempt_failed只含安全类别/阶段/次数/耗时。

| 当时验证批次 | 结果 | 注意 |
| --- | --- | --- |
| 首轮受影响27文件 | 372 passed，97.59秒 | 后续192/62项复验有重复，不能相加 |
| 追问与传输边界 | 192 passed，50.86秒；62 passed，25.50秒 | 含聊天/来源/权限和首字边界 |
| 首规划补修14文件 | 216 passed / 3 skipped，71.10秒 | 真SQL预览后复评超时、MCP知识引用后复评超时、快照、额度和取消 |
| 分类日志/五类与真实截止 | 132 passed，15.92秒 | 与前批重叠；离线供应商替身 |
| 前端 | 66 passed、构建通过 | 既有大bundle提示 |
| 当时后端全量 | 909 passed / 35 failed / 9 skipped / 13 warnings，309.62秒 | 其中1项旧提示词测试桩已修正并定向通过，其余34项保留，见本次全量 |

没有真实付费模型质量抽样。执行前上下文融合和既有Planner不是运行时任意跨Agent转移机制，general仍没有知识工具权限。

## 2026-12-27至28：上传、MCP导入与解析环境

工作台增加公共资料分区，允许上传MD/TXT/PDF并查看版本状态；MCP模式改为平台代理到唯一Knowledge Server，导入与检索在同一知识域内完成。服务端claim_import使用UUID请求key和载荷指纹，0009保存幂等状态；响应不明先GET收据，不自动重发写入。平台有界读取bytes后multipart转发，文档不能再称端到端流式上传。

修复纯中文文件名无法作为source_key的问题：前端稳定生成document-<hash>，手动标识仍按ASCII正则。修复平台根目录/backend不同cwd导致两套.data目录，四个受控路径统一项目根。MinerU环境需纯英文目录；six加入可选依赖，空图片说明占位忽略，真实不可读正文仍报质量错误，不通过降低校验发布空文档。

上传增量聚焦后端15 passed、前端64 passed、生产构建/compileall/Alembic heads通过，head为0009_knowledge_import。上传流程覆盖成功、元数据/类型/大小、临时文件清理、Embedding失败、同key恢复/冲突、不同原件版本、远端未知结果GET恢复、service身份/大小检查。此记录不是已替用户在开发库执行0009的证据；运行版本要独立核对。

后续阅读和结构切片的回归包含上传/MCP的实际服务装配；不代表前端上传压测、后台持久任务队列、私人上传ACL、完整容器和真实OCR已全部验收。

## 2026-12-24：Markdown与统一自动入口

前端assistant正文改用统一markdown-it渲染，支持流式残片、标题/列表/引用/表格/代码；用户纯文本，原始HTML关闭，链接仅HTTP(S)并带安全rel。测试覆盖危险协议、HTML转义、围栏/不完整流和真实组件；与SSE/store测试分开看待。

工作台移除四模式选择，固定发送auto，后端旧接口兼容保留。分类LLM失败使用另外两路，语义不可用再只用关键词，全部不可用进入多Agent；三路始终并行，不能按文档误写为逐级串行调用。工具恢复集中到统一策略：参数修正、瞬态读退避和父尝试账本，写预览零自动重放；后续各模块测试验证该行为。当前具体默认值和错误白名单见Agent设计，历史“工具失败立即终止”已废止。

## 历史验证摘录的阅读方法

以下按最初模块交付日期保留独有证据，移除重复安装命令、旧进程状态和全部失败重跑流水账。段落里的测试结果只属于该时点；现行预算/接口/迁移看模块设计。曾经全绿不覆盖本次34项失败，曾未实现的MCP也不能继续列为当前待开发。
## 2026-12-07：聊天持久化、SSE与缓存

2026-12-07，在本机离线环境执行：

结果：`59 passed, 2 skipped`。跳过的两项是需要 `TEST_MYSQL_URL`、`TEST_REDIS_URL` 的真实外部集成用例。该阶段新增24个后端回归用例（含参数化场景）。

结果：前端 `7 passed`；生产构建成功（仅有 chunk 体积提示）。

后端测试使用独立 SQLite 和可注入的模型/缓存替身，不连接用户的 MySQL、Redis 或付费模型。

## 2026-12-15：受控业务工具

2026-12-15 后续真实在线验收：真实 list_venues/check_availability/list_bills/list_reservations 及预约/账单预览决策通过；最终文本内部标记泄漏已修复并完成跨增量失败回归，用户充值后的 9 组在线场景、15 次响应及内容核对通过。见 [在线实施记录](implementation.md)。以下替身结果及 MODEL_AUTH_ERROR 是原阶段历史记录。

测试使用真实 SQL/业务服务/权限与审计，模型使用 HTTP 替身，无付费 API 请求。已覆盖正常路径、参数错误、权限错误、外部依赖失败、超时/取消、审计不可用、越界结果、执行预算、协议解析、SSE 及历史恢复。SQLite 升降级和 MySQL 离线 DDL 使用既有迁移测试；真实 MySQL 本机迁移单独验证。

复查补充两个先失败后修复的边界：聊天跨任务消费流式回答时总截止时间仍有效；历史/快照读取审计复用同一 SQL 会话，在仅一个连接的池中可完成。外部适配器即使使用已知错误代码，也只能得到固定安全文案，不回显其原始异常信息。

验证命令：

    & 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --basetemp .data/test-tmp/full-tools-reviewed --tb=short
    npm --prefix frontend test
    npm --prefix frontend run build

独立功能冒烟使用 Alembic 迁移后的临时 SQLite、真实业务服务/权限/SQL 审计和模型 HTTP 替身，三个工具各完成 accepted→tool_start→tool_result→message_delta→done；验证快照、历史恢复及其他用户 404。耗时 7.19 秒，9 次替身模型请求，无在线付费调用。脚本和结果位于忽略目录 .data/tools-smoke/run_smoke.py、result.json，不触碰业务 MySQL 或真实账单。MySQL 另完成本机 0003 迁移及表结构只读检查；不把这次结构检查视为专用真实 MySQL/Redis 自动化验收。

本机 .env 已追加上述 6 项配置，原字节前缀和已有密钥/连接保留。配置读取、AGENT_ENABLED=true 和真实 MySQL 表结构检查通过；重启后端生效。

阶段 4 当时最终验证：后端 243 passed、3 skipped、7 warnings，365.58 秒；前端 15 passed，TypeScript 检查及生产构建成功，Vite 5.75 秒。跳过的是专用真实 MySQL/Redis 两项及 Windows 符号链接权限一项；warning 为非法 Embedding 测试的一条序列化提示和 Chroma 六条旧配置提示。前端保留既有大 bundle 提示。git diff --check 通过。当时在线 LLM 在 3C 的认证验证返回 MODEL_AUTH_ERROR，阶段 4 未改变凭据或重试在线调用，因此当时未完成真实供应商工具调用验收；后续充值复验结果见本文开头。最终回答的事实忠实性仍依赖模型提示词约束，功能回归不代替质量测评。usage 沿用最终文本生成计数，暂不合并额外决策调用的 token/费用。公共部署前仍需正式认证。

阶段4当时的下一阶段为5，现已完成，见 [业务记录](implementation.md)；阶段6与在线验收、三级记忆及统一检索也已完成。历史记录（2026-12-21）：用户当时选定下一会话推进MCP工具；四领域 MCP 已在后续增量实现，当前范围和限制见 [实施记录](implementation.md) 与 [开发交接](HANDOFF.md)。

## 2026-12-15：预览、幂等与真实业务事务

新增 test_business_api.py、test_business_tools.py、test_business_chat.py、frontend/tests/business.test.ts，先验证失败后实现。覆盖持久化、过期/取消、重复/并发确认、时段争抢、幂等冲突、权限、数据库失败、审计失败回滚、锁定读取缓存、多轮草稿与重置、工具输出校验、SSE/历史、前端错误/重复点击/切换会话及迟到请求。

最终后端全量 **264 passed, 3 skipped, 7 warnings**（701.81 秒），包含全部类型/缓存边界修复。跳过两项未配置的专用聊天 MySQL/Redis 测试及一项 Windows 符号链接权限测试；警告为一项故意无效的 Embedding 测试数据序列化及六项既有 Chroma legacy config 提示。前端 **20 passed**，TypeScript/生产构建通过（5.77 秒），仅保留既有大 bundle 提示。git diff --check 通过。

真实 Chrome + Vite + FastAPI + Alembic 独立 SQLite：账单预览无结果、按钮确认、可用性查询、预约预览无结果、预约按钮确认、刷新恢复共 6 个场景通过，运行时异常 0。记录/截图在忽略目录 .data/business-smoke/browser-result.json、bill-confirmed.png、reservation-restored.png。模型 HTTP 替身另验证两轮补全→SSE→预览→用户确认→本人查询/历史的真实后端链路。

临时独立 MySQL 库完成升级：并发预约仅一方成功、同预览并发确认只创建一个账单、私人资源隔离、参数改变后旧预览失效，共 4 场景通过（36.75 秒），测试库已清理，记录 .data/business-smoke/mysql-result.json。开发库仅迁移/只读检查，无测试预约和账单。此前专用聊天 MySQL/Redis 自动化环境仍单独验收，本轮业务 MySQL 不能替代 Redis 验收。

## 2026-12-16：独立路由真实抽样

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

后续状态（2026-12-16）：四专业 Agent 与聊天 auto 已实现，见 [实施记录](implementation.md)。下列限制描述独立路由阶段，本独立接口继续只读。

## 2026-12-16：专业Agent单目标真实抽样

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

范围是 ASGI HTTP/SSE + 真实分类/回答/function calling + 独立 SQL。知识检索输入为受控虚构证据，不能称为真实 Embedding/Chroma/重排全链路验收；该阶段未驱动浏览器、真实 MySQL/Redis 或重新构建交付镜像。回答非空/引用/工具及业务状态通过检查，未进行正式语义质量评分。

保留两次失败历史：f4c6d86be7 因 SDK usage 边界错误仅 2/9，通过修复后 36952c5656 为 8/9（文字确认重复生成预览，Reservation/Bill 仍为 0）；增加纯确认固定分支后完整复验达到 9/9。它们是发现问题后修复复验，不是忽略失败挑选成功。原始脱敏报告和验收库位于 .data/specialist-auto-online/，不会提交。

三次运行合计 66 次真实模型请求（19 + 25 + 22）；22 次仅指最终通过的运行。没有用正式业务数据或付费评审模型。

可复跑入口为 [scripts/online/auto.py](../scripts/online/auto.py)，使用说明见 [在线脚本说明](../scripts/online/README.md)。它由该阶段一次性隔离脚本整理，补充非零失败退出与配置检查，已进行语法验证；避免仅因整理脚本再次产生付费请求。显式运行会读取模型配置并产生费用，每轮最多 35 次请求。

## 2026-12-16：M1独立并行

最终当前源码 Linux 全量：**482 passed / 2 skipped / 7 warnings，78.35 秒**。实际命令使用上述只读/禁网容器方式，basetemp=/tmp/multi-final-verified。两个跳过项为未配置专用 MySQL/Redis；七条警告来自既有无效 Embedding 测试输入和 Chroma 配置弃用。前端 **37 passed**，vue-tsc 与 Vite 生产构建通过（5.94 秒）；大 chunk 提示仍存在。最后应用代码变更为 Planner 供应商超时映射，定向通过后再次完成此全量；之后仅同步文档。

文档最终检查覆盖当前变更的 23 份 Markdown、253 个本地链接、新设计/计划的 2 个 JSON 与 4 个 Python 代码块，围栏/示例语法/占位符检查均通过。命令为 D:/condaenv/campus-smart/python.exe -s .data/check-multi-final.py（本机忽略的辅助脚本）；上述 diff --check 退出码为 0。检查器读取实际换行及链接，不沿用文档准备阶段的检查结论。

## 2026-12-17：Planner/ReAct闭环

M2a编码收尾时后端：**535 passed、2 skipped、7 warnings，94.04秒**；后续迁移修正后的最终回归见下节。此处跳过的是未配置TEST_MYSQL_URL/TEST_REDIS_URL的专用依赖测试；警告来自既有Embedding反例与Chroma配置弃用。使用现有依赖镜像，无网络、源码只读，测试只用临时SQLite/Alembic及模型HTTP替身，没有连接开发服务。

前端 **42 passed**，npm run build通过（包含vue-tsc）；保留既有Vite大chunk提示。组件测试编译/渲染真实组件，验证批次/步骤、失败、缺信息、预览提示和HTML转义；状态测试覆盖正常终止、未知版本/越界引用拒绝、断流后GET恢复且POST不重发。

真实SDK+MockTransport+ASGI SSE+Alembic隔离SQL集成覆盖：查询可用性/账单并行、后批绑定时段准备预览、三次decide与一次compose、合并失败降级、子查询失败、预览后回答失败、提交后响应丢失且prepare仅一次、条件不成立零预览、预览后断线保留前批结果并结算步骤、GET零执行。迁移测试覆盖SQLite升降级及MySQL离线DDL；审计测试覆盖归属、唯一step与恢复。同步屏障验证并行及整批复评，不用耗时猜测并行。

TDD/调试记录：先观察缺少新模块的失败，再补具体反例断言；预算的成功读防重放、worker预留、否定预约授权等新增约束先出现断言失败再实现。集成发现上下文上限不足、候选快照别名、取消回执等待，以及最终partial计算过早读取半成品状态，均修正并重新回归。Windows本机测试受文件系统开销影响，曾出现5秒审计超限，全量中止后改用已有Linux镜像；未放宽生产审计预算来使测试通过。

收尾新增两项回归，先观察具体断言失败，再修复：结构化澄清问题必须进入可见答复；超容量合并缩短正文时仍保留失败、缺信息和独立确认提示。提示逐项有界、为正文预留剩余容量，完整事项报告仍保存在任务卡。定向service/integration共13项通过，再完成上述535项最终全量。检查工作区中26份变动Markdown的308个本地链接与代码块语法均通过，77份未跟踪文本文件无尾随空白；真实.env和0001–0005五份历史迁移与基线哈希一致。上述文件统计含前期保留改动，不代表本阶段新增数量。

## 2026-12-17至21：三级记忆回归

在仓库根目录执行：

在frontend目录分别执行npm test、npm run build。结果：

| 检查 | 实际结果 |
| --- | --- |
| 后端全量 | **563 passed、8 skipped、8 warnings，153.41秒** |
| 前端测试 | **46 passed，0 skipped** |
| vue-tsc与Vite生产构建 | 通过；保留既有大chunk提示 |
| Compose配置 | config -q通过；未构建新镜像/启动栈 |
| 独立真实MySQL记忆 | **2 passed，257.13秒**；正常/部分DDL重入、压缩、并发首次手动更正、downgrade/upgrade |
| 独立真实MySQL既有迁移 | **2 passed**，与下方Redis/Chroma共4项通过 |
| 真实Redis v2 | **1 passed**；奇数消息、游标、版本、TTL/CAS |
| 真实持久化Chroma | **1 passed**；documents、owner过滤、错误owner删除无效、正确删除 |

独立真实依赖通过安全配置读取注入TEST_MYSQL_MIGRATION_URL/TEST_REDIS_URL，连接信息未打印。MySQL使用随机campus_memory_*_test/campus_migration_*_test临时库，finally删除；结束后只读核对残留临时schema数量为0，没有向现有开发schema写测试数据。首次旧实现组合运行结果2 failed/4 passed（452.20秒），随后修复记忆并单独重跑为2 passed；不能把最初失败隐去或说组合首跑全通过。

全量8项跳过：旧TEST_MYSQL_URL与TEST_REDIS_URL各1项；新Redis1项、记忆MySQL参数化2项、迁移MySQL参数化2项；Windows主机不支持符号链接1项。后五项真实依赖另行执行通过；旧通用外部集成2项本轮未另行运行。8条warnings为既有非法Embedding响应序列化和Chroma配置弃用提示，不影响结果。

## 2026-12-14至15：真实PDF、重排与在线RAG

真实解析使用Windows/Python3.11、独立MinerU3.4.5 pipeline/auto/ch与预下载CPU模型。生成两份虚构校园规则PDF，各2页；文本版每页可提取50字符，扫描版逐页栅格、可提取文字为0。两份均得到6个标准块、物理页1/2正确；分别44.38/41.74秒。临时SQL与真实Chroma发布ready、来源页码/重复导入unchanged均核对，Embedding使用HTTP替身。该时点旧切片4片，不能直接当structured-v2的片数。

产物在.data/rag/pdf-smoke/的smoke-result.json、pipeline-result.json、run_smoke.py和样例。没有修改业务SQL/既有索引。结果证明这些样例的OCR/发布/定位，不代表复杂表格、图片、跨栏、手写或所有扫描质量。模型/依赖已在独立环境pip check；本次文档整理没有重新运行这些模型。

本地重排使用BAAI/bge-reranker-base，真实权重加载约8.94秒、句对评分约0.11秒，原始分数-5.3534/7.8939，相关句在前。raw logit不是概率，不能把7.89解释为789%或当校准置信。另一次Windows启动专项使用ProactorEventLoop，含加载/两句评分8.77秒，隔离18018健康200；不加reload后真实启动可用。

RAG增强覆盖改写、BM25、RRF、重排及一层邻接；改写失败/歧义、单路失败、rerank_unavailable回退与来源保存由替身回归。正式标注集、Recall/MRR、答案评分和阈值校准尚未执行，demo虚构资料不能代替质量数据集。

## 2026-12-15：真实在线全链路

最终随机隔离栈campus-online-8a258ac33f完成9组场景、15次聊天响应，机器断言和逐条对照来源/合成业务核对通过。使用真实LLM/Embedding、本地重排、BM25/Chroma与真实MySQL/Redis；脚本经HTTP/SSE，不驱动浏览器。场景覆盖普通问答、资料改写与来源、function calling、两轮槽位预览、明确确认/重复确认、身份隔离和重启后新问题实时检索。

初轮回答泄露内部工具标记；补充输出校验/回答规则后复验。期间402费用问题曾阻塞，用户充值并重新授权后完整复验，不能把阻塞轮当通过或反复挑选成功轮次。最终“确认”回复引导按钮，未因自然语言执行写入。

产物位于.data/online-smoke/<run>/result.json、semantic-review.json、stream-*.json、calls*.json、query-truth.json、reservation-confirmed.json和bill-confirmed.json；只使用合成数据。模型/调用计数表示路径执行，不是费用总账或性能P95。新旧报告与模型/资料版本须一起判断，不能从当时15次响应推导今天的路由准确率。

脚本创建独立测试库/卷和Chroma，不修改开发业务库/既有Redis/真实.env；结束清理自身容器/后端进程，保留诊断。没有真实预约、真实支付、正式认证、压力测试或浏览器端到端。后续Planner/MCP/学术新增不在该轮范围；复现入口见scripts/online/README.md。

## 2026-12-15：默认容器交付与optional local-rag

默认backend/frontend干净镜像构建、空卷迁移、非root导入、真实MySQL/Redis/Chroma与nginx代理通过；最终空卷项目campus-delivery-4293dba7f1。模型/Embedding/重排由HTTP替身，11组场景覆盖迁移重复执行、资料发布、SSE增量、来源、工具多轮预览、明确/重复确认、参数与身份错误、供应商401、应用重建、数据服务重启及pip check。该轮head为0004_business，是历史事实，不是当前head。

历史Windows后端266 passed/3 skipped，Linux267/2，前端20项；真实专用MySQL/Redis另2 passed。镜像UID10001、无.env、冻结依赖检查通过，原件/解析/索引使用rag_data，默认Redis映射6380避免冲突。构建网络曾通过显式官方ECR副本和可配置pip源恢复，未关闭TLS。镜像ID是本机构建证据，不是公开可拉取版本。

后续源码修改未重新完整构建该交付镜像，当前Compose新增能力映射需核查。不能继续使用“全部Settings已映射”的旧结论：现在没有四个MCP服务，部分新字段不在environment。

optional local-rag结构检查通过，真实构建曾遇到Debian包大小/下载和PyTorch CPU wheel SSLEOFError，后停止，未产出通过完整验收的镜像。需要重新完成构建、/opt/rag内pip check、Linux模型准备、真实PDF导入和本地重排；Windows源码成功不能替代该证据。历史只验证保留卷重启恢复，未做完整SQL/索引灾备恢复演练。

## 2026-12-17至18：MySQL0006/0007迁移与记忆落库

用户当时明确授权备份/升级。0006之前整库备份和旧字段hash保留在.data/migrations/20261217-144030-before-0006/。首次创建agent_steps外键3780：旧chat_runs utf8mb4_bin，新表继承不同默认排序规则，部分DDL已经提交而revision仍0005。修复0006指定兼容引擎/字符集/排序规则，检查已创建对象结构后补齐，不stamp、不关外键、不删业务表；0001–0005保持。

隔离MySQL直接升级、部分DDL重入、降至0005再升通过；最终开发库升级0006，15张旧表行数不变，14张聊天/业务/知识表原字段hash一致，新增agent_steps为空，旧工具审计保留。迁移修正后后端540 passed/4 skipped/7 warnings，另真实MySQL参数场景2 passed/106.79秒，前端42项和构建通过。该证据是当时特定运行库，不意味着任意环境迁移无需备份。

12-18另按授权升级0007，先备份、活动run为0，再核对Alembic；未在该操作中批量回填历史或调付费模型。之后只读核查曾见3批成功情景、3条有效记录存入SQL及私人Chroma，管理GET可见。提取故障时原文仍保留，严格15/5按单消息计算；真实模型主动召回与最终忠实度当时没有成功证据。

这段没有证明0008/0009当前应用到开发库，本次文档整理也未查询业务库。部署前核对目标current与源码head0009，历史升级报告不能直接抄为“已完成全部迁移”。

## 2026-12-20至22：私人来源、统一检索与画像

来源原文读取增加同消费者/父run已检索授权、SQL来源/hash/版本/状态复核、5条消息分页和2400字节限制；公开活动只含操作/数量/错误，不暴露原文或memory_id。关键词/时间/list路径直接查SQL保留原文，semantic/hybrid沿用情景/偏好索引后回源；不新增逐消息向量。跨会话授权后来收紧为当前用户明确表达，因此老fixture不能直接作为当前权限预期。

历史来源增量全量631 passed/8 skipped/12 warnings、前端48；首问定位修复后644/8/12、前端48。真实SQL只读验证能按seq返回起点消息及超长片段标记，没有重新压缩/调用Embedding/模型。默认小窗口、最新来源优先保留、source查验撤销、分页和SSE零正文由替身集成覆盖。后续统一retrieve_memory、query_id交付复核和scope规则接续，因此旧search/query_history只是兼容，不应在新模型能力表并列暴露。

画像从每批直接提偏好改为每用户5批成功情景后独立任务，0008增加job与关联；空结果完成、同值无新版、人工优先、删除屏障和开放类别均有回归。管理面板按当前会话情景+全局偏好，切换重置详情/分页，未在GET/启动执行付费维护。历史本机.env为15/5的核查只是当时配置，当前值不能由文档保证。

已解决工程问题包括：UTF-8字节上限与供应商token区分、动态提取Schema约束、输出截断/JSON/来源失败细分、向量写后正文核验、原始第一批消息定位、预算裁剪不丢当前问题、查询返回完整性提示。仍缺真实记忆语义质量和规模性能，且当前全量存在来源/范围/索引/小窗口失败，见开头，不能把上述历史全绿当当前验收。

## 2026-12-21：MCP、学术和v5协议

官方SDK Client/Server、静态契约发现、Redis单次票据、SQL运行/任务/步骤权限、领域令牌、参数摘要、并发与deadline、M1/M2a/v5恢复由隔离服务与上游替身测试。知识跨层矩阵覆盖显式knowledge、单auto、M1、M2a各自有证据/空/依赖失败；学术混合场景检查论文失败保留业务预览、账单未确认为0、历史/run一致且GET零执行。

重要修正：只停用Schema漂移工具而非整个域；票据参数hash/错域/重放与身份并发隔离；预览事务绑定精确tool_call_id，响应丢失查SQL；连续取消等待同一有界审计结算；HTTP连接/写入/池等待与响应截止分开；Atom分页/版本/旧新ID月份校验；显式作者/时间/分类筛选不可被模型改写扩大；学术背景留平台不进入Server票据或论文证据。私人记忆不因MCP新增权限。

独立真实回环TCP Server检验实际协议延迟/截止；显式测试Redis DB15随机namespace测试单次票据并发领取和两实例论文限流，只删除自身键、不flush。普通套件没有设置真实Redis时跳过，真实依赖记录不能代替供应商/arXiv验收。

未验真实arXiv连通性、真实LLM学术摘要忠实度、浏览器、多进程长期负载与最新Linux镜像。论文只读摘要，没有PDF全文/论文向量库；引用/版本可确定性校验但不代表模型没有超出摘要推断。MCP源码可启动不表示Compose已经包括四服务。统一10工具包含后续knowledge_read；初交付“9工具”的旧数字已失效。

## 继续验证的判定标准

后续修复按失败用例和产品权限逐项核查，不能简单更新预期来掩盖实现缺陷，也不能为适配旧fixture放宽身份/跨会话边界。先复验受影响集合，再运行完整后端、前端测试和构建，记录新的失败/跳过变化。文档只写实际命令结果；未执行、未解决和不适用分别标注。

真实路由样例应固定普通首问、明确资料、无“文档”字样的主题、指代追问、多资料歧义、业务切换和混合任务；同时保留完成分支及安全耗时，避免只看最终目标。RAG质量要同时检查初检、补读、最终交付证据和回答范围，单纯放大chunk不等于读完整篇。MCP和写预览故障注入必须检查零重复写及已有结果可恢复。

后续在线/容器验收需要独立数据、明确费用和环境，保存失败证据，不能通过盲目重跑挑选成功结果。当前优先顺序见开发进度；现行契约修改写对应设计，不再新增一份重复的阶段设计/实施流水账。

## 历史专项核查补充

2026-12-18只读存储核查的独有数据：3批committed、3条active episodic、0条preference，工作游标0→5→10→15；首批第3次成功，后两批各1次。3/3私人Chroma document与SQL正文一致，hash/版本/profile一致，向量1024维，来源各严格5条；使用已存向量回查3/3对应记录，管理GET200。这不是自然语言召回率：当时审计只有10条MEMORY_RECALL_UNAVAILABLE/deferred，没有真实模型主动检索成功证据。0偏好符合允许空，不证明画像质量。

同次离线组装13条工作消息复现Recall请求9290>8192，供应商尚未调用；修复只裁剪请求副本，9条进入8102≤8192，冻结快照仍13条、归档游标不变。底层通用错误改保留安全细分码，历史10条不能反推全部是预算错误。向量写后比较documents，故意破坏正文时保留16条原文，修复索引复用草稿后才变11条；保护以内部记忆标识开头的当前输入，避免清除旧Observation时误删用户问题。

该专项初始17 failed/13 passed/1 skipped复现，修复后603 passed/8 skipped/12 warnings、前端46与构建通过；后续源码变更后的全量失败以本文件开头为准，不能用603覆盖当前结果。没有额外真实模型、MySQL/Redis并发、浏览器或所有角色组合验证。

2026-12-21记忆阶段收尾静态核查：确认统一模式、候选范围、SQL交付复核、运行内游标、来源不作业务授权、活动无正文和scope权限；当时711 passed/8 skipped/12 warnings、前端50，Compose config -q与7个记忆默认值对照通过。那时MCP尚未开发、head0007是历史时点，同日后续画像0008/MCP和上传0009均已实现，当前文档不再保留“下一步才实现MCP”的操作指引。

MCP设计阶段的独有核查包括金额legacy/runtime投影、source-read无需活动run但需专用票据、发现不领取调用票据、RAG改写先预占平台额度、v5仓储权限/恢复而非只扩枚举。设计阶段23份文档/451目标检查仅证明静态完整，不是SDK/运行验收；后续代码证据见MCP段，已合并去除空计划与重复核查文档。
