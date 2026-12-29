# 安装、运行与维护

本手册是操作命令的统一入口。当前功能见 [PRD](PRD.md)，数据和 API 见 [领域设计](design/api-and-domain-model.md)，真实验证边界见 [验证记录](implementation.md)。以下命令是操作说明，文档整理没有替用户执行迁移、重启、导入或付费请求。

## 运行方式与前提

| 方式 | 应用 | MySQL/Redis | 适用范围 |
| --- | --- | --- | --- |
| 推荐源码开发 | 宿主机 Python/Node | 本机 MySQL、已有可达 Redis | 最新能力，包括独立 MCP Server |
| 仅数据服务容器 | 宿主机 Python/Node | Compose mysql/redis | 没有现成依赖时的替代 |
| 全栈 Compose | backend/frontend/mysql/redis | Compose 内网 | 本地演示；当前未集成四 MCP Server |
| 隔离交付脚本 | 新随机 Compose 项目 | 独立测试库和卷 | 协议/恢复验收，供应商替身 |
| 在线验收脚本 | 隔离宿主后端 | 随机测试容器、独立索引 | 真实模型功能，会产生费用 |

源码要求 Python3.11、Node.js22.18+（前端测试直接运行 TS）、MySQL8、Redis6+。Docker 和可选模型环境不是普通聊天的安装前提。后端基础依赖 backend/requirements.txt；PDF 和本地重排分别用 requirements-pdf.txt / requirements-rerank.txt，避免把重型推理依赖混入 Web 环境。前端使用 package-lock.json 与 npm ci。

本机示例解释器为 D:/condaenv/campus-smart/python.exe，其他机器替换路径。Python 命令统一带 -s 或设置 PYTHONNOUSERSITE=1，防止用户目录旧包覆盖选定环境。Windows 本地重排需要支持异步子进程的事件循环，使用单 worker、不带 --reload 的启动方式。

## 配置与开关

首次且没有 .env 时复制 .env.example；已有文件只补必要项。所有密钥只保存在 .env 或运行环境，不提交、不输出完整 docker compose config。Settings 默认值以 backend/app/core/config.py 为准，示例注释和历史快照不是运行配置。

~~~powershell
Copy-Item .env.example .env
& 'D:/condaenv/campus-smart/python.exe' -s -m pip install -r backend/requirements.txt
npm --prefix frontend ci
~~~

至少填写 MYSQL_URL、REDIS_URL、LLM_BASE_URL、LLM_API_KEY、LLM_MODEL；连接串中特殊字符 URL 编码。开发使用已有 MySQL/Redis，地址以环境配置为准，不停止已有 Redis 去换端口。默认模型为 OpenAI-compatible 适配器，额外请求参数 LLM_EXTRA_BODY 必须是 JSON 对象。

| 开关/配置 | 默认和依赖 | 启用结果 |
| --- | --- | --- |
| INTENT_ENABLED | false；需要有效 LLM，语义使用 Embedding | 三路并行决策；独立 route 接口仍不执行 |
| AGENT_ENABLED | false；LLM 与业务仓储 | 自然语言查询/预览，HTTP 业务表单独立可用 |
| RAG_ENABLED | false；独立 EMBEDDING_*、显式 RAG_MAX_COSINE_DISTANCE | 公共资料检索、上传与来源 |
| MULTI_AGENT_ENABLED | false；意图及可用领域能力 | 普通多意图 M1/M2a 路径 |
| PLANNER_LOOP_ENABLED | false；多 Agent 及足够父预算 | M2a 闭环，否则 M1 |
| THREE_LEVEL_MEMORY_ENABLED | false；LLM/Embedding、独立私人索引 | 15/5工作归档、情景和画像 |
| MCP_ENABLED | false；Redis、各已启用域独立非空凭据 | 平台通过网关访问领域服务 |
| ACADEMIC_ENABLED | false；MCP_ENABLED 和 INTENT_ENABLED | arXiv 搜索/摘要、第五目标、metadata v5 |

工作台固定 auto，不提供四模式选择；旧请求省略 answer_mode 仍按 chat。auto 在意图关闭/未装配时返回503 INTENT_NOT_CONFIGURED；工作台必须明确开启 INTENT_ENABLED 才能发送聊天。只开入口不能代替领域配置，未启用能力应给结构化错误，不暗中切换供应商。

Embedding 配置独立于回答模型：BASE_URL/API_KEY/MODEL/DIMENSIONS，是否发送 dimensions 由 EMBEDDING_SEND_DIMENSIONS 决定。端点、模型或维度改变会影响 embedding_profile，不能继续混用旧库。RAG 的距离阈值没有可靠的通用默认值，需在自己的资料与模型上校准；历史冒烟阈值不是质量门槛。

### 超时与预算

| 范围 | 主要默认值 | 操作注意 |
| --- | --- | --- |
| 聊天 | 总时限120s、租约150s | 租约应覆盖总时限及保存；SSE代理也要同步 |
| 路由 | 总5s、LLM3.5s、语义2s | 并行，慢分支取消，不串行相加 |
| M1 | Planner8s、子任务35s、最多4任务/并发2、保存预留5s | 启用时 Settings 校验父预算 |
| M2a | 最多3批、8任务、每批4、并发2、复评8s、合并12s、保存8s | 默认完整预算下最小父时限280.6s，建议300/330 |
| 普通工具 | 单次5s、逻辑最多3次、起始退避0.5s | 父运行同规范化读请求累计最多2次物理执行 |
| RAG/补读 | 初检12s；补读总12s、最多3次 | 还受父/工具 deadline 约束，超时不保证读完整篇 |
| 导入/PDF | 导入900s、租约960s；解析300s | 提前下载模型，导入不是后台持久队列 |

启用 M2a 的常用配置为 CHAT_TOTAL_TIMEOUT_SECONDS=300、RUN_LEASE_SECONDS=330；并非所有用户都应提高超时，先确认路由和具体阶段。模型首字前瞬态恢复和 Planner 共享恢复额度已有预算约束，增加重试不是无限等待。代理读超时应大于有效父运行及结算时间，现有 nginx 300s 在长任务场景需要评估。

模型窗口默认32768，聊天输入8192、输出2048、单消息4000、保护余量1024；项目估算器按 UTF-8 字节近似计量，不是模型官方 tokenizer。知识切片的500/800/80则是 Unicode 字符，与这些预算不同。

## 数据库准备与升级

数据库先由维护者创建，Alembic 只管理结构：

~~~sql
CREATE DATABASE campus_platform CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
~~~

已有数据先做一致性备份、暂停写入者，再在项目根执行：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini current
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini upgrade head
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini current
~~~

源码 head 为 0009_knowledge_import，文件名 0009_knowledge_import_idempotency.py；完整链见 API 设计。0007为三级记忆、0008画像、0009导入收据。不要将历史“本机0007”当当前状态；文档和源码 head 不证明运行库已升级。即使关闭功能，新 ORM 也可能读取新列。应用不自动迁移或建表，不能用健康200代替版本核对。

迁移失败保留日志与备份，核对 current 和实际对象。MySQL DDL 可部分提交，特别是旧0006外键/排序规则问题；用已有修复迁移核验重入，不 stamp、不删业务表、不关闭外键。不要为适配当前环境修改已发布历史迁移。隔离迁移测试需要专用 *_test 库，不能指向开发库。

## 源码进程与验证

在项目根目录启动平台：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
~~~

在另一个终端启动前端：

~~~powershell
npm --prefix frontend run dev
~~~

等待 Application startup complete；前端默认 <http://127.0.0.1:5173>，API <http://127.0.0.1:8000/docs>，Vite 将 /api 代理至8000。健康检查：

~~~powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
~~~

data.status=ok 仅说明存活。再通过创建会话、普通问答、资料问答、读取来源、本人业务查询/预览测试所需依赖；测试预览不要当成已预约/已创建账单。窗口 Ctrl+C 停止对应进程。不要为重启平台而停止现有 MySQL/Redis。

### MCP 领域进程

没有额外“网关进程”：ToolGateway 在平台内，领域 Server 独立。开启 MCP 时配置 MCP_VENUE_SERVICE_TOKEN、MCP_BILLING_SERVICE_TOKEN；RAG/学术启用时另填对应 token，必须域间不同。平台和对应服务共享该域值，令牌不放命令行或前端。URL 仅允许回环 HTTP、精确 /api/v1/mcp，无用户凭据/查询/片段。

分别在 backend 目录的不同终端运行所需服务：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.mcp venue
~~~

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.mcp billing
~~~

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.mcp knowledge
~~~

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.mcp academic
~~~

默认端口8101/8102/8103/8104，可由对应 MCP_*_URL 指定。venue/billing 为基础域；knowledge 仅在 RAG 启用时需要，academic 仅在学术启用时需要。先准备数据/配置并迁移，再启动所需 Server、平台和前端。Server 使用独立 app factory，不以导入 app.main 替代。

平台不直接打开 MCP 公共 Chroma；knowledge Server 负责导入、检索、补读、来源正文和状态。私人记忆索引仍在平台，目录不能与公共索引相同。服务发现失败返回安全状态，不能偷偷切回同目录的本地持有者。停用 MCP 时先停止其公共索引持有者，再让平台以本地配置启动；保留数据库、原件和索引，不删除已保存历史。

内部管理导入/列表/收据/目录使用领域服务认证及 Host/Origin 检查；不需要普通工具调用票据。source-read 有专门票据。普通工具另外绑定运行/任务/步骤/用途、单次领取和审计，不能用服务令牌模拟任意用户工具权限。

### 修改后重启范围

| 修改内容 | 需要加载的进程 |
| --- | --- |
| 平台路由、Planner、回答恢复或私人记忆 | 平台后端；涉及前端展示时更新前端 |
| 文档解析/切片/导入 | 本地模式平台；MCP模式 knowledge Server；已有版本要重导入 |
| MCP工具Schema/上下文协议 | 平台和对应领域 Server 同步 |
| 业务服务规则或表结构 | 共享该规则的进程；先迁移再加载 |
| 前端TS/Vue | dev 自动更新；静态部署重新 build 并替换产物 |
| .env中的配置 | 所有读取该项的进程，不能只刷新页面 |
| 仅技术文档 | 无需重启 |

## 在线上传、版本与重导入

工作台“知识库”支持 .md/.txt/.pdf；source_key 空白时根据文件名生成合法 ASCII，中文名回退 document-<hash>，标题仍可中文。手工标识1–191字符，以字母/数字开头，只含字母数字及 /_-.；标题1–200；来源URL为无凭据 HTTP(S)。该地址只记录来源，不抓取网页。

默认上限20MiB，PDF200页，正文200万字符、5000片段，启用资料最多100。API上传配置可设更大，但当前导入服务仍固定20MiB，不应靠调大上传值绕过。PDF 的 pypdf 仅检查容器/加密/页数，正文依赖 MinerU，不以简单提取替代 OCR。

上传过程保存原件→解析→结构切片→Embedding→写索引并核验→原子发布。页面只将 active=true 且 ready 的版本标为可检索。失败保留旧活动版本，列表/收据保留安全 error_code；API201 本身不等于新版本必然可检索，仍看返回状态。

工作台每次新请求生成 UUID Idempotency-Key；重复点击复用在途 key。网络/超时后先 GET /knowledge/imports/{key}，不能直接重复 POST；远端代理也遵循此规则。相同 key 对应同文件hash/元数据返回原收据，已成功或失败的收据不会因为重发变成新任务；同 key 不同内容返回冲突。服务端当前是有界读取文件到内存再 multipart 转发，不是端到端流式上传。

新版 structured-v2 重新处理旧资料：先确定上一请求已终止，在同 source_key 下新建上传请求/新 key，重新上传原件；发布后核对新 version_id、chunk_count、状态和位置。解析器 text-v2/lines-v2/pdf-blocks-v2 与切片流水线共同参与指纹，相同原件遇到新流水线可产生新版本。重启、复用旧成功 key 或只改文件名不会自动重切旧活动版本。

原件与 PDF 标准产物位于 .data/rag/versions/{version_id}/，含 source.ext、parsed.json、parsed.txt 及 mineru 目录。保留结构化归档和原件；旧 parsed.txt 已丢失的代码类型不能可靠恢复，需重新解析。日志用 version_id/error_code 定位，不公开全文和本机路径。

### 离线知识库 CLI

CLI 直接维护本地索引，不通过 MCP。先停止索引唯一持有进程（本地为平台，MCP为 knowledge Server），避免同时打开 Chroma；其他业务服务可继续。文件必须位于配置 RAG_IMPORT_ROOT 内，默认 .data/rag/import，相对目录均以项目根解析。

在 backend 目录运行：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge import --file '../.data/rag/import/policy.md' --source-key 'campus/policy' --title '校园规则'
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge status --source-key 'campus/policy'
~~~

| 子命令 | 行为 |
| --- | --- |
| import --file --source-key --title [--source-url] | 导入，完全相同原件/流水线可 unchanged；失败不覆盖旧版 |
| rebuild（参数同import） | 进入同一摄取实现，按版本指纹处理，不是全库清空 |
| status --source-key | 资料版本、活动状态和错误 |
| disable --source-key | 停用资料，新检索和来源读取受启用状态约束 |
| recover | 标记已过租约的导入失败并清理对应向量 |

执行结果为 data/error，非零退出保留旧版。离线导入成功后再启动索引持有者，并问一个已知事实、打开来源，确认不是仅SQL状态正确。不要同时用不同程序维护同一公共目录。更换 Embedding profile 需要一致的库重建/迁移方案，不是对某份文件运行 rebuild 就可以混合所有旧向量。

## PDF 与本地重排环境

PDF 可选环境独立安装在纯英文路径（FastText 原生依赖可能无法从中文环境目录加载），文档和缓存可仍放中文项目目录：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m venv D:/condaenv/campus-mineru
& 'D:/condaenv/campus-mineru/Scripts/python.exe' -s -m pip install -r backend/requirements-pdf.txt
~~~

首次单独下载 pipeline 模型，避免下载计入解析300秒。项目根目录：

~~~powershell
$env:PYTHONNOUSERSITE='1'
New-Item -ItemType Directory -Force '.data/rag' | Out-Null
$env:MINERU_TOOLS_CONFIG_JSON=Join-Path (Get-Location) '.data/rag/mineru-config.json'
$env:MODELSCOPE_CACHE=Join-Path (Get-Location) '.data/rag/model-cache'
& 'D:/condaenv/campus-mineru/Scripts/python.exe' -s -m mineru.cli.models_download --source modelscope --model_type pipeline
~~~

在本地配置 MINERU_PYTHON=D:/condaenv/campus-mineru/Scripts/python.exe、MINERU_TIMEOUT_SECONDS=300、MINERU_MODEL_SOURCE=local、MINERU_MODEL_REVISION=local-v1。支持 modelscope/huggingface/local；使用预下载资源时 local 更明确。适配器按 RAG_DATA_DIR 设缓存基准，从 backend 启动仍指向项目 .data/rag。更换模型资源更新 revision；MinerU 版本须与适配器/标准块测试匹配，不能直接升级大版本。requirements-pdf 已包含实际 OCR 需要的 six。

PDF_PARSER_UNAVAILABLE 表示进程/依赖/模型不可用；PDF_PARSE_QUALITY_FAILED 表示输出未达到正文/页码/编码质量检查，二者处理不同。空的图片说明占位不再单独判错，但真实乱码、不可读正文/表格/公式不能以跳过校验强行发布。

本地重排可复用兼容的独立模型环境或另建：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m venv D:/condaenv/campus-rerank
& 'D:/condaenv/campus-rerank/Scripts/python.exe' -s -m pip install -r backend/requirements-rerank.txt
& 'D:/condaenv/campus-rerank/Scripts/modelscope.exe' download --model BAAI/bge-reranker-base --local_dir .data/rag/reranker-model --exclude '*.bin' '*.onnx' 'onnx/*' '*.msgpack' '*.h5'
~~~

配置 RAG_RERANK_ENABLED=true、RERANK_PROVIDER=local、RERANK_PYTHON 指向该环境、RERANK_MODEL_PATH=.data/rag/reranker-model；超时默认3秒、启动默认60秒。目录必须有完整 safetensors、tokenizer/config，不只下载文件索引。也可配置 HTTP 重排，无需本地 torch。原始重排 logit 不是置信概率，阈值仍需校准。

## 长期记忆维护

启用前迁移到当前 head，配置 LLM/Embedding，私人 Chroma 默认 .data/memory/chroma，不能等于公共目录。工作原文15条触发归档最早5条，是单条 completed 消息，不是15轮。聊天尾部每次最多处理一批，失败有10/60秒有限重试后 blocked；启动/GET/迁移不自动调用付费模型补齐历史。

跨会话累计5批成功情景后产生独立画像任务，一次聊天尾部最多一次尝试；历史未处理任务用显式 CLI。以下在 backend，先 dry-run：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory process-compactions --limit 10 --dry-run
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory process-profiles --limit 10 --dry-run
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory repair-index --limit 10 --dry-run
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.memory expire --limit 10 --dry-run
~~~

| 操作 | 去掉 dry-run 后 | 范围与限制 |
| --- | --- | --- |
| process-compactions | 调模型/Embedding、提交情景和工作边界 | 可带 user-id/conversation-id；reset-blocked 必须两者都指定 |
| process-profiles | 按用户聚合五批情景、提取画像 | user-id 可选；拒绝 conversation-id；reset-blocked 必须 user-id |
| repair-index | SQL记录和向量核验，必要时重嵌入 | 使用 --after 分页，不重写有效聊天原文 |
| expire | 到期记录失效和有限清理 | 删除/到期 SQL 状态先约束交付，索引清理可补偿 |

limit 范围1–100，默认10；dry-run 只读计数、零模型/Embedding/索引调用。非 dry-run 会产生写入和可能费用，要在指定测试/维护环境执行。维护命令不等于用户授权跨会话阅读；Agent 的范围仍由当前用户消息、query_id 和消费者审计控制。清理重试只处理已记录操作，不能扫描删除整个目录。

修改记忆开关不需重切公共文档，修改公共切片也不需重建私人记忆。管理面板更正/删除使用 expected_version 和 UUID 幂等键；删长期记录不删 SQL 聊天原文。

## 可选 Docker 运行

当前 Compose 只有 mysql、redis、backend、frontend，默认不启动 MCP。显式 environment 不是读取 .env 的全部变量：新 MCP/学术、工具恢复和知识阅读等配置未完整映射，缺项会回到 Settings 默认。需要最新 MCP 先用源码方式；没有经过设计/验收的服务映射不能在文档中视为已支持。

默认后端镜像以 UID10001 运行，基础 requirements 受 requirements-linux.lock.txt 约束；镜像不含 .env/宿主数据/模型权重。源码依赖后续有增量，锁文件的历史通过不保证最新干净构建仍通过，应重新构建验收。

| 变量 | 宿主默认 | 容器连接 |
| --- | --- | --- |
| MYSQL_HOST_PORT | 3307 | mysql:3306 |
| REDIS_HOST_PORT | 6380 | redis:6379 |
| BACKEND_HOST_PORT | 8000 | backend:8000 |
| FRONTEND_HOST_PORT | 8080 | nginx:80 |

源码连接数据服务时用宿主映射端口；全栈使用服务名，不沿用宿主 MYSQL_URL/REDIS_URL。已有卷不会因修改 MYSQL_* 变量自动重建账号。只起数据服务可执行 docker compose up -d --wait mysql redis，继续宿主源码启动，不需全栈重建。

全栈首次运行，每步成功再继续：

~~~powershell
docker compose config -q
docker compose build backend frontend
docker compose up -d --wait mysql redis
docker compose run --rm --no-deps backend python -m alembic -c alembic.ini upgrade head
docker compose run --rm --no-deps backend python -m alembic -c alembic.ini current
docker compose up -d --wait backend frontend
docker compose ps
~~~

前端 <http://127.0.0.1:8080>，代理健康 <http://127.0.0.1:8080/api/v1/health>。迁移命令运行于同配置镜像，不自动从应用启动执行。MySQL8在本地隔离网络的公钥获取选项用于演示，公开环境需验证服务器身份的 TLS 或固定公钥。

受限网络可以为当前终端设置 PYTHON_IMAGE/NODE_IMAGE/NGINX_IMAGE/MYSQL_IMAGE/REDIS_IMAGE 为可达官方公共副本，或设置 PIP_INDEX_URL；不关闭 TLS，不修改全局 Docker 网络。config -q 仅结构检查，不证明镜像、数据库或模型可用。

### 卷、资料和 optional local-rag

| 数据 | 容器路径/卷 | 注意 |
| --- | --- | --- |
| MySQL | /var/lib/mysql，mysql_data | 事实数据 |
| Redis | /data，redis_data | AOF/缓存/票据，不替代SQL |
| 公共原件/版本/索引 | /app/.data/rag，rag_data | 必须整体备份 |
| 私人索引 | /app/.data/memory，memory_data | 与公共分离 |
| 导入目录 | /imports，RAG_HOST_IMPORT_DIR 只读挂载 | 宿主目录必须存在，默认 demo/knowledge |

默认导入示例是虚构校园规则。容器内使用 /imports、/app/.data/rag 等路径，不能拷贝 Windows 绝对路径配置。离线操作停止 backend 后运行一次性 CLI，再启动：

~~~powershell
docker compose stop backend
docker compose run --rm --no-deps backend python -m app.cli.knowledge import --file /imports/venue-policy.md --source-key demo/venue-policy --title '校园体育场馆演示规则'
docker compose run --rm --no-deps backend python -m app.cli.knowledge status --source-key demo/venue-policy
docker compose up -d --wait backend frontend
~~~

默认镜像不含 MinerU/本地重排重型环境。可选 docker-compose.local-rag.yml 使用 local-rag target，在 /opt/rag 单独安装解析/CPU推理依赖，挂载完整 RERANK_HOST_MODEL_DIR。后续每条命令须带相同 -f：

~~~powershell
docker compose -f docker-compose.yml -f docker-compose.local-rag.yml build backend
docker compose -f docker-compose.yml -f docker-compose.local-rag.yml run --rm --no-deps -e MINERU_TOOLS_CONFIG_JSON=/app/.data/rag/mineru-config.json -e MODELSCOPE_CACHE=/app/.data/rag/model-cache -e HF_HOME=/app/.data/rag/huggingface-cache backend /opt/rag/bin/python -m mineru.cli.models_download --source modelscope --model_type pipeline
docker compose -f docker-compose.yml -f docker-compose.local-rag.yml up -d --wait backend frontend
~~~

下载/离线维护前停止实际索引持有者。mineru-config.json 的模型路径必须是容器内路径，不能直接复制 Windows 配置。该 overlay 历史结构检查通过，真实构建曾因依赖下载失败，尚无完成的 Linux PDF/本地重排交付证据；源码环境历史成功不等于该镜像成功。

## 测试与验收入口

普通回归在项目根目录执行，临时数据库放新系统临时目录，避免复用 pytest 会清理的旧路径：

~~~powershell
$taskTestTemp=Join-Path $env:TEMP ('campus-tests-' + [guid]::NewGuid().ToString('N'))
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short --basetemp $taskTestTemp
npm --prefix frontend test
npm --prefix frontend run build
git -c core.safecrlf=false diff --check
~~~

后端有些测试需要显式 TEST_MYSQL_URL、TEST_REDIS_URL、TEST_MYSQL_MIGRATION_URL 或 MCP_TEST_REDIS_URL，未配置会跳过；数据库必须专用 *_test，Redis 用独立 DB/命名空间。不要为了减少跳过项连接业务库，不 flush 既有 Redis。普通测试不会自动调用真实付费模型/论文上游，仍应检查本终端是否遗留测试连接环境变量。

隔离交付 scripts/delivery/run.py 使用假配置/HTTP供应商替身、随机项目和独立卷，验证真实SQL/Redis/Chroma/nginx链路；在线 scripts/online/run.py/auto.py 读取真实模型配置并计费，只能在明确需要在线验收时执行。脚本参数、副作用、产物和清理见各自 README。历史通过结果见验证记录，不能据此宣称最新代码全部通过。

## 升级、停止、备份与恢复

升级顺序：核对变更/配置 → 一致性备份 → 停止全部写入者 → 构建/安装 → 一次迁移 → 启动领域服务/平台/前端 → 核对历史、来源和业务。SSE/GET恢复不重放业务确认，模型错误不能成为再次写入理由。

~~~powershell
docker compose logs --tail 100 backend
docker compose stop frontend backend
docker compose build backend frontend
docker compose run --rm --no-deps backend python -m alembic -c alembic.ini upgrade head
docker compose up -d --wait backend frontend
~~~

源码用 Ctrl+C 和对应启动命令；不要 kill 所有 Python 或停止无关 Redis。Compose down 保留命名卷，删除卷会丢数据。操作前核对项目名/配置/卷，不对未明确的项目执行清理。

一致性备份要暂停平台、知识 Server、CLI及其他写入者，保存同一时点 MySQL、完整公共 .data/rag（原件/解析/版本/索引）和私人索引目录。Redis 不是事实数据备份；恢复丢失会话缓存/票据应按 SQL 和正常初始化处理，不能重放旧调用。密码使用环境/安全配置，不放命令行和仓库。

恢复先在独立项目导入 SQL 和对应卷，核对 UID/文件权限、迁移、embedding_profile、模型资源，再启动唯一索引持有者和平台。检查会话/来源正文/新检索、本人预约账单、预览状态和同key幂等结果。只有向量命中、没有可核对正文不算恢复成功。历史验收只证明保留卷重启，完整灾备恢复仍需单独演练。

当前仅开发演示身份，APP_ENV 非 development 会拒绝请求。公开部署前实现正式认证、TLS、最小权限账号、服务凭据管理、上传权限、资源/流量限制和备份演练；这些尚未作为当前交付完成项。错误诊断流程见 [故障排查](troubleshooting.md)。
