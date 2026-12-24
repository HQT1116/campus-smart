# 部署与运行交接

2026-12-21新增四领域MCP源码入口与学术Agent，默认关闭。安装、四进程启动、服务凭据/开关、公共索引所有权和回退步骤见 [实施记录](implementation-mcp.md#本地安装和启动)。继续使用本机MySQL/已有Redis；当前Compose尚未加入四Server，未重新验收Linux镜像。MCP本轮无迁移；当前源码迁移头为 0008_profile_memory，现有开发库仍为 0007_three_level_memory，加载新代码前必须备份并执行迁移。

**2026-12-21画像后续增量需要新迁移0008_profile_memory。** 每用户五批成功摘要后独立提取开放类别画像，无新env字段，沿用MEMORY_COMPACTION_*预算与MEMORY_MAX_PREFERENCE_CANDIDATES。现有库本轮未改，加载本版前先备份并执行Alembic upgrade head，核对current为0008，再加载前后端代码。已有成功摘要后续维护会参与分组；GET/启动/迁移不调模型。见 [画像设计](design/profile-memory-cadence.md) 与 [实施记录](implementation-three-level-memory.md)。下方“无需新迁移”仅指较早统一检索增量。

2026-12-21统一retrieve_memory已接入，无新迁移或外部依赖；现有三级记忆已开启时加载新代码即可使用。THREE_LEVEL_MEMORY_ENABLED默认仍false；关键词/时间/list只读SQL，semantic/hybrid沿用私人Embedding/Chroma。前端新增“检索记忆”活动，旧查询/来源活动兼容。见 [统一技术契约](design/unified-memory-retrieval.md) 和 [实施记录](implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)。本轮未修改真实.env、重启后端或重建容器。

统一检索可选配置如下，未填写时使用相同Settings默认值，.env.example与Compose已同步。MAX_TOKENS沿用项目命名，实际按完整结果JSON的UTF-8估算字节计量。每消费者/父run额度还受原有专业步骤、父动作与总超时限制。

~~~dotenv
MEMORY_RETRIEVAL_PER_CONSUMER=4
MEMORY_RETRIEVAL_MAX_CALLS_PER_RUN=8
MEMORY_RETRIEVAL_MAX_TOKENS=8000
MEMORY_RETRIEVAL_TIMEOUT_SECONDS=5
MEMORY_RECALL_MAX_OUTPUT_TOKENS=768
~~~

召回决策原默认256已提高到768，用于生成多个有类型参数；已有.env若显式设256会覆盖新默认，建议调整为768。旧MEMORY_SEARCH_*/MEMORY_HISTORY_*仅保留兼容路径，不控制统一检索。此次无需重新压缩、回填原文向量或重建索引，Alembic 源码 head 为 0008_profile_memory；现有数据库仍需按上文迁移。已有进程是否加载新代码须在实际重载后核验；本轮测试不证明真实LLM决策质量或大规模MySQL查询性能。

历史阶段（2026-12-17至18）：三级记忆已实现，源码和开发库当时为 0007_three_level_memory，并按授权完成过一次迁移。本段只保留当时的操作记录；当前源码已增加 0008_profile_memory，现有库状态以本文开头的实际检查为准。配置、维护、验证和回退见 [实施记录](implementation-three-level-memory.md)。

更新日期：2026-12-17。设计边界见 [交付设计](design/delivery.md)，实测证据见 [交付实施记录](implementation-delivery.md)。Docker 用于可选的交付复现，日常开发继续按 README 使用现有 Python、Node、本机 MySQL 和已有 Redis。

Windows 源码开发启用本地重排时，使用 README 的单进程启动命令，不加 --reload；事件循环不支持子进程会使重排不可用，详见 [排障记录](troubleshooting.md)。Docker Linux 运行方式不受这一 Windows 启动限制影响。

## 1. 运行方式与配置

| 方式 | 应用 | MySQL / Redis | 配置 |
| --- | --- | --- | --- |
| 源码开发 | 宿主机 Python / Node | 本机、虚拟机或已有容器 | 根目录 .env，见 README |
| 数据服务容器化 | 宿主机 Python / Node | Compose mysql / redis | .env 连接宿主机映射端口 |
| 全栈演示 | Compose backend / frontend | Compose 内网服务名 | .env → Compose 显式 environment 映射 |
| 隔离验收 | 全栈 + HTTP 供应商替身 | 独立项目、空卷、*_test 库 | scripts/delivery/acceptance.env，不读取业务 .env |
| 真实在线功能验收 | 宿主单进程后端，HTTP/SSE 调用 | 随机测试 MySQL/Redis 容器、独立 Chroma | scripts/online/run.py，读取真实模型配置，会产生费用 |

前置条件：Docker 引擎可连接，Compose 支持长格式 bind 的 create_host_path；本次环境为 Docker 29.10.1 / Compose 5.8.1。首次构建需要网络及足够磁盘。镜像不含 .env、宿主机数据或模型权重。backend 使用非 root 用户 10001。默认镜像安装 requirements.txt 并使用 requirements-linux.lock.txt 固定已验收的 Python 3.11/Linux 依赖版本；源码环境继续使用 requirements.txt，前端使用 package-lock.json。锁文件不承诺不同 CPU 架构、基础镜像 tag 或原生模型权重逐字节相同。

新环境先复制配置（已有 .env 时不要覆盖）：

~~~powershell
Copy-Item .env.example .env
~~~

填写 LLM_*；需要校园服务对话时设置 AGENT_ENABLED=true。RAG_ENABLED=true 还需要独立 EMBEDDING_* 和显式 RAG_MAX_COSINE_DISTANCE。使用已有功能冒烟阈值时记录其来源；正式质量校准仍后置。开启重排必须配置可达的 HTTP 服务或选择第 4 节本地模型方案。Linux 容器不能使用 Windows 解释器路径。

默认端口均只绑定 127.0.0.1：

| 覆盖变量 | 默认端口 | 用途 |
| --- | --- | --- |
| MYSQL_HOST_PORT | 3307 | 避开本机 MySQL 3306 |
| REDIS_HOST_PORT | 6380 | 避开已有 Redis 6379 |
| BACKEND_HOST_PORT | 8000 | API、OpenAPI |
| FRONTEND_HOST_PORT | 8080 | nginx 前端及 /api 代理 |

源码连接 Compose 数据服务时使用 127.0.0.1:3307 / :6380。全栈容器固定连接 mysql:3306 / redis:6379，忽略宿主机 MYSQL_URL、REDIS_URL。账号由 MYSQL_DATABASE / MYSQL_USER / MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD 配置；连接串中的账号密码需采用 URL 可安全表示的字符。已有卷不会因修改变量自动重建账号。

Compose显式映射聊天预算、三级记忆、摘要、超时、Agent、Embedding、RAG、改写、BM25和重排参数。私人索引使用memory_data卷挂载/app/.data/memory，公共索引使用独立rag_data卷。RAG_MAX_COSINE_DISTANCE 未填时传空字符串并归一为 None；启用 RAG 会拒绝启动。LLM_EXTRA_BODY 使用 JSON 对象。结构检查使用 config -q，完整配置可能包含密钥，不要公开输出。

## 2. 首次构建、迁移和启动

每一步成功后再继续：

~~~powershell
docker compose config -q
docker compose build backend frontend
docker compose up -d --wait mysql redis
docker compose run --rm --no-deps backend python -m alembic -c alembic.ini upgrade head
docker compose run --rm --no-deps backend python -m alembic -c alembic.ini current
docker compose up -d --wait backend frontend
docker compose ps
~~~

迁移代码 head 现为 0008_profile_memory（包含 0004_business、0005_tool_task_id、0006_agent_steps 和 0007_three_level_memory）。新 ORM 读取工具 task_id/step_no、会话 memory_policy/working_archived_through_seq 及画像任务表；即使相关开关关闭，也须先迁移后启动。应用不会自动建表；首次导入资料也必须在迁移之后。健康接口只检查存活，数据库、模型和检索可用性需要通过真实场景验证。

- 前端：<http://127.0.0.1:8080>
- API 文档：<http://127.0.0.1:8000/docs>
- 经 nginx 的 API：<http://127.0.0.1:8080/api/v1/health>

受限网络可覆盖基础镜像地址；本次 Docker Hub 超时，使用官方公共镜像 ECR 副本继续构建：

~~~powershell
$env:PYTHON_IMAGE='public.ecr.aws/docker/library/python:3.11-slim'
$env:NODE_IMAGE='public.ecr.aws/docker/library/node:20-alpine'
$env:NGINX_IMAGE='public.ecr.aws/docker/library/nginx:1.27-alpine'
$env:MYSQL_IMAGE='public.ecr.aws/docker/library/mysql:8.4'
$env:REDIS_IMAGE='public.ecr.aws/docker/library/redis:7.4-alpine'
~~~

这些变量只影响本终端后续 Compose 命令，不修改 Docker 全局网络配置。pip 下载过慢时可显式设置 PIP_INDEX_URL（默认 https://pypi.org/simple）；本次重建使用 https://pypi.tuna.tsinghua.edu.cn/simple。

本地 Compose 的 MySQL URL 显式设置 allow_public_key_retrieval=true，配合 cryptography 完成 MySQL 8 caching_sha2_password 认证；该设置只用于隔离演示网络。asyncmy 0.3 默认拒绝在未配置 TLS 的连接上获取公钥。源码开发连接遵循本机数据库配置；公开部署需配置验证服务器身份的 TLS 或固定服务器公钥。

## 3. RAG 数据与资料导入

| 数据 | 容器路径 | 保存方式 |
| --- | --- | --- |
| MySQL 事实数据 | /var/lib/mysql | mysql_data 命名卷 |
| Redis AOF / 缓存 | /data | redis_data 命名卷 |
| 原件、版本正文、Chroma、解析缓存 | /app/.data/rag | rag_data 命名卷 |
| 待导入资料 | /imports | RAG_HOST_IMPORT_DIR 只读目录 |
| 可选重排权重 | /models/reranker | 第 4 节只读挂载 |

默认输入目录为 demo/knowledge，两份资料均为虚构校园规则。RAG_HOST_IMPORT_DIR 可指向自己的目录，目录必须存在。容器固定 RAG_IMPORT_ROOT=/imports、RAG_DATA_DIR=/app/.data/rag、CHROMA_PERSIST_DIR=/app/.data/rag/chroma，避免沿用宿主机路径。

Chroma 本地模式下，离线维护前停止 backend，完成后再启动。首次可在启动应用前导入：

~~~powershell
docker compose stop backend
docker compose run --rm --no-deps backend python -m app.cli.knowledge import --file /imports/venue-policy.md --source-key demo/venue-policy --title '校园体育场馆演示规则'
docker compose run --rm --no-deps backend python -m app.cli.knowledge import --file /imports/library-policy.md --source-key demo/library-policy --title '校园图书馆演示规则'
docker compose run --rm --no-deps backend python -m app.cli.knowledge status --source-key demo/venue-policy
docker compose up -d --wait backend frontend
~~~

import/rebuild/disable/recover 的语义见 [RAG 实施记录](implementation-rag.md)。更换 Embedding 模型、维度或端点会改变 profile，需要按知识库重建流程处理，不能只修改参数复用旧索引。

## 4. 可选本地 PDF / 重排环境

默认镜像支持文本资料、Chroma、在线 Embedding 与 HTTP 重排。添加 docker-compose.local-rag.yml 后构建 local-rag target，在 /opt/rag 独立虚拟环境安装 MinerU 3.4.5、Transformers 4.57.6 和 CPU PyTorch。Web 环境保持独立。这一镜像较大，构建及模型下载时间取决于网络。

先把 BAAI/bge-reranker-base 权重完整放入 RERANK_HOST_MODEL_DIR（默认 .data/rag/reranker-model），包含 safetensors、tokenizer 和 config；目录必须存在。下载步骤见 RAG 实施记录。设置 RAG_RERANK_ENABLED=true；overlay 覆盖 provider 和解释器路径。

以下每条命令都需带同一组 -f：

~~~powershell
docker compose -f docker-compose.yml -f docker-compose.local-rag.yml build backend
docker compose -f docker-compose.yml -f docker-compose.local-rag.yml stop backend
docker compose -f docker-compose.yml -f docker-compose.local-rag.yml run --rm --no-deps -e MINERU_TOOLS_CONFIG_JSON=/app/.data/rag/mineru-config.json -e MODELSCOPE_CACHE=/app/.data/rag/model-cache -e HF_HOME=/app/.data/rag/huggingface-cache backend /opt/rag/bin/python -m mineru.cli.models_download --source modelscope --model_type pipeline
docker compose -f docker-compose.yml -f docker-compose.local-rag.yml run --rm --no-deps backend python -m app.cli.knowledge import --file /imports/policy.pdf --source-key demo/pdf-policy --title '校园规则 PDF'
docker compose -f docker-compose.yml -f docker-compose.local-rag.yml up -d --wait backend frontend
~~~

不要直接复制 Windows 的 mineru-config.json：模型目录必须是容器内路径。重排超时或初始化失败时记录降级，检查日志和 retrieval_result.degraded_steps。TORCH_INDEX_URL 可显式选择可达的 CPU wheel 仓库，默认 https://download.pytorch.org/whl/cpu；不关闭 TLS 校验。可选镜像的实际验证范围见实施记录。

## 5. 可重复交付验收

脚本仅使用 Python 标准库调度 Docker，应用在镜像内运行。选择随机 campus-delivery-* 项目，端口 13317/16389/18017/18087、专用 *_test 库、独立卷和假密钥；不读取业务 .env，不调用付费供应商。

~~~powershell
python -s scripts/delivery/run.py
# 受限网络使用可达的官方公共副本：
python -s scripts/delivery/run.py --registry-prefix public.ecr.aws/docker/library/
# 已构建默认镜像时：
python -s scripts/delivery/run.py --skip-build --registry-prefix public.ecr.aws/docker/library/
~~~

覆盖空库迁移与重复迁移、文本发布、真实 MySQL/Redis/Chroma、nginx SSE、RAG 来源/改写/混合检索/重排、Agent 多轮预览、明确确认、幂等、资源权限、错误返回、应用重建与数据服务重启后的恢复。现有 MySQL 行锁和 Redis 原子版本/TTL 测试也在隔离栈执行。

默认结束后删除本次生成的容器、网络和卷，保留 .data/delivery/<project>/result.json 和 compose.log。--keep 用于排障并保留独立栈，报告记录项目名；之后使用相同配置和 -p <project> 清理。端口占用时不停止无关开发服务。

交付脚本中的 HTTP 替身仅验证连通性和协议。真实供应商 function calling、自然语言抽取、在线改写及实际回复已在独立在线验收通过 9 组场景，复现见 [在线脚本](../scripts/online/README.md)，证据见 [在线记录](implementation-online.md)。正式 Recall/MRR、答案评分和门槛优化仍后置。

## 6. 升级、停止与备份恢复

升级顺序：备份 → 停止应用 → 构建 → 一次性迁移 → 启动验证。迁移失败保留备份和日志，不盲目降级数据库或反复写入。前端恢复不会重放业务确认。

~~~powershell
docker compose logs --tail 100 backend
docker compose stop frontend backend
docker compose build backend frontend
docker compose run --rm --no-deps backend python -m alembic -c alembic.ini upgrade head
docker compose up -d --wait backend frontend
docker compose down
~~~

down 保留命名卷；down --volumes 清空该项目数据。交接同时记录 project、镜像版本、配置来源和三个卷名。不要使用未指定项目的清理命令处理其他项目数据。

一致性备份需停止所有写入者，包括 Web 和离线导入任务。保存同一时点 MySQL 备份及完整 rag_data 卷（版本正文、原件和索引）。Redis 可由 MySQL 重建。密码通过环境注入，不写入命令行或版本库。可使用 Docker Desktop 卷导出或既有备份工具，恢复前在独立项目验证。

恢复顺序：启动独立数据服务 → 导入 SQL 与对应 RAG 卷，核对 UID 10001 权限 → 检查 Alembic 版本 → 使用相同模型/profile 启动 → 验证历史、来源正文、实时检索、本人业务和幂等结果。检索命中但来源正文缺失不算恢复成功。

## 7. 故障排查与公开部署边界

| 现象 | 检查 |
| --- | --- |
| 镜像拉取超时 | Docker 网络及基础镜像覆盖变量 |
| 端口冲突 | 修改 *_HOST_PORT；已有 Redis 常用 6379，Compose 默认 6380 |
| DATABASE_UNAVAILABLE | MySQL 健康、容器服务名、迁移版本 |
| 健康 200 但业务不可用 | /health 仅存活；验证真实 API 与依赖 |
| 502 | backend 健康、日志、nginx 解析和连接 |
| 回答一次性出现 | SSE 代理关闭 buffering/cache，外层代理同样配置 |
| LLM_NOT_CONFIGURED / MODEL_AUTH_ERROR | 配置及供应商认证；修改后 up -d backend 重新注入，不输出密钥 |
| RAG 配置验证失败 | Embedding、显式阈值、预算、重排端点 |
| EMBEDDING_PROFILE_MISMATCH | 端点/模型/维度改变，按知识库重建流程处理 |
| PDF_PARSER_NOT_CONFIGURED | 可选 local-rag 镜像或源码独立 MinerU 环境 |
| rerank_unavailable | 模型目录、解释器、初始化和超时，检查降级标志 |
| RAG 卷不可写 | named volume 与 UID 10001，不以 root 日常启动 |

日志按 10 MiB × 3 轮转。nginx 对 SSE 关闭缓冲，读写超时 300 秒；增大聊天总超时需同步代理。

当前使用演示身份，仅适合本地演示。公开部署前接入正式登录、服务端身份、TLS、最小权限数据库账号、生产密钥和资源限制。APP_ENV 非 development 会拒绝演示身份。本阶段不代表公网生产部署完成。

## 多 Agent M1 启用补充（2026-12-16）

MULTI_AGENT_ENABLED 默认 false。运行库先备份并通过 Alembic upgrade head 迁移到当前源码 head（0008_profile_memory），再部署可读取 metadata v1–v5 的前端/后端；需要多任务时开启 INTENT_ENABLED 与 MULTI_AGENT_ENABLED，按任务启用 AGENT_ENABLED/RAG_ENABLED 并配置 LLM。预算默认值见 .env.example，Settings 在启用时检查父运行超时覆盖。源码迁移可在仓库根目录运行 D:/condaenv/campus-smart/python.exe -s -m alembic -c backend/alembic.ini upgrade head；容器沿用第 2 节命令。

关闭新开关可停用新多任务请求，保留 task_id 列和 v3 历史读取能力。已有多任务记录时，不直接删列或换成无法解码 v3 的旧前端/后端。M1历史代码阶段仅自动化验证，当时未迁移开发库、启用真实配置、重启现有进程、付费抽样或重建Docker交付镜像；后续本机0006迁移已完成，见 [M2a实施记录](implementation-planner-react.md)。不能将旧镜像的阶段6成绩当作新增编排的交付验收。M1测试、启用和回退见 [实施记录](implementation-multi-agent.md)。
