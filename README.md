# 校园智能服务平台

2026-12-21 MCP与学术模块已实现，默认关闭：venue/billing/knowledge/academic 四领域独立 Server，平台内 ToolGateway + 官方 MCP Client，新增 academic_agent 做检索、摘要阅读及摘要比较。单目标 auto、M1/M2a、路由 v2 / metadata v5 和前端来源恢复已接入。安装、四进程启动、配置与实际验证见 [实施记录](docs/implementation-mcp.md)，契约见 [MCP设计](docs/design/mcp-tools.md) 与 [学术设计](docs/design/academic-agent.md)。下方旧阶段记录按各自时间范围阅读。

2026-12-21同日画像增量：每用户跨会话累计五次成功情景摘要后独立提取画像，支持六类以外的稳定偏好，空结果和同值去重继续保留。见 [画像设计](docs/design/profile-memory-cadence.md) 和 [实施记录](docs/implementation-three-level-memory.md)。源码head现为0008_profile_memory；本机库本轮未迁移，加载新代码前先备份再upgrade head。没有新增必填env字段。下方0007/无需迁移均为此前阶段记录，MCP实现及验证以开头实施记录为准。

2026-12-21记忆阶段已收尾，用户决定保持现有能力，质量与规模优化暂缓。先读 [交接](docs/HANDOFF.md) 与当前MCP设计；[原准备计划](docs/superpowers/plans/2026-12-21-mcp-tools-next-session.md)已接续为分阶段计划。六业务工具现已提供MCP入口，关闭MCP时仍用原进程内路径。

2026-12-21记忆检索已统一为模型主动调用retrieve_memory：选择semantic/keyword/time/hybrid/list，生成改写、关键词、时间范围、角色、会话范围、条数和返回字段；有界结果提供分页、数量和覆盖提示。关键词/时间/list可批量读取本人保留的SQL原文；语义原文来自命中情景的来源消息。默认每页10条、最多50条，MEMORY_RETRIEVAL_*均有默认值；召回决策输出默认调到768。无需新迁移，加载新后端代码后生效；本轮未修改真实.env、重启或调用付费模型。见 [统一检索设计](docs/design/unified-memory-retrieval.md) 和 [实施记录](docs/implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)。

**三级记忆已实现，代码默认关闭。** 单条completed消息达到15条时，严格归档最早5条；偏好允许为空，相同值不重复写入。Planner与专业Agent初始仅见工作原文，长期情景/偏好主动检索。见 [方案](docs/design/three-level-memory.md)、[实施记录](docs/implementation-three-level-memory.md) 和 [交接](docs/HANDOFF.md)。当前源码head为0008_profile_memory；已有数据库若仍是0007，必须先备份并执行 Alembic upgrade head，再启动新代码。

2026-12-17已实现 [Planner闭环与结构化ReAct（M2a）](docs/design/planner-react-orchestration.md)：规划、分批并行、批后复评、跨批绑定、有界重规划和最终合并。专业动作含业务tool、公共RAG retrieve、finish及后续私人记忆动作，metadata v4与0006步骤审计；默认PLANNER_LOOP_ENABLED=false。验证见 [实施记录](docs/implementation-planner-react.md)。本机库先于2026-12-17迁移到0006，后于12-18备份升级0007；此前用户已开启M2a并简单试用，配置快照和验收范围见交接，本次未改运行环境。其他环境启动前仍须核对迁移。

本项目是校园智能服务平台，采用 FastAPI 后端与 Vue 3 前端。已实现聊天与记忆、文本/PDF 导入、混合检索/重排及带来源问答，见 [RAG 实施记录](docs/implementation-rag.md)。“校园服务”支持受控查询、多轮预约/账单预览和用户按钮幂等确认，见 [业务说明](docs/implementation-business.md)。阶段 6 默认 Docker 交付已通过构建、空卷迁移、全栈核心流程、真实 MySQL/Redis 测试及重启恢复，见 [交付记录](docs/implementation-delivery.md)。2026-12-15 真实在线功能验收已通过 9 组场景、15 次聊天响应，覆盖在线改写、混合检索/本地重排、function calling、多轮预览/确认和重启后实时检索。期间修复最终回复内部工具标记泄漏，充值后完整复验通过，见 [在线验收记录](docs/implementation-online.md)。可选本地 RAG 容器与正式质量测评仍单列。

**新会话从 [开发交接](docs/HANDOFF.md) 开始。** 独立意图识别与路由接口已实现，识别 general/knowledge/venue/billing，返回单 Agent、多 Agent 或澄清决策；四专业 Agent 与聊天 auto 已接入，见 [实施记录](docs/implementation-specialist-agents-auto.md)。当前状态以 [ROADMAP](docs/ROADMAP.md) 为准；[文档索引](docs/README.md) 区分现行契约、历史记录与原始设想。

[专业 Agent 与单意图自动聊天](docs/design/specialist-agents-and-auto-chat.md) 已实现：自动模式先分类，单意图交给通用、资料、场馆或账单 Agent，多意图在新开关关闭时提示拆分，开启MULTI_AGENT_ENABLED后，按PLANNER_LOOP_ENABLED选择M1或M2a。工作台新增“自动”，默认仍为普通对话；旧 chat/knowledge/tools 兼容。见 [实施计划](docs/superpowers/plans/2026-12-16-specialist-agents-auto.md) 和 [实施记录](docs/implementation-specialist-agents-auto.md)。

[多 Agent M1](docs/design/multi-agent-orchestration.md) 已实现：一次核心 Planner 分配独立任务，服务端默认并发 2，部分失败保留成功结果，前端按事项恢复来源、工具和预览。默认 MULTI_AGENT_ENABLED=false；启动新代码前须应用当前 Alembic head（0008_profile_memory）。M2a闭环与跨批依赖已实现，默认关闭；M2b同批复杂DAG/同域多预览后置。

## 目录结构

- `backend/`：FastAPI 应用、领域服务、适配器、Alembic 迁移和后端测试
- `frontend/`：Vue 3 + TypeScript 前端、聊天工作台和前端测试
- `docs/`：PRD、模块设计文档和接口说明
- `.data/`：本地资料、解析产物和 Chroma 索引，不提交

## 环境要求

- Python 3.11，使用独立 Conda 环境 `campus-smart`
- Node.js 22.18 及以上（前端测试使用原生 TypeScript 执行；Docker 构建只编译产物）
- MySQL 8（本机已安装，聊天模块的事实来源）
- Redis 6+（复用已有可达实例；当前工作区为已有 Docker 容器，虚拟机实例也可通过 REDIS_URL 配置）
- 一个兼容 OpenAI 协议的模型服务（本地或云端均可）

Docker 是可选的：没有现成 MySQL/Redis 时可以用 Compose 起数据服务，也可以用 Compose 全栈运行，对照说明见 [部署与运行方式](docs/deployment.md)。

## 1. 准备配置

首次运行且没有 .env 时复制配置模板并填写；已有配置时保留原文件：

```powershell
cd "D:\study file\实习文件\校园智能服务平台"
Copy-Item .env.example .env
```

至少填写以下字段，密码中的特殊字符需要 URL 编码：

- `MYSQL_URL`：本机 MySQL，例如 `mysql+asyncmy://root:<密码>@127.0.0.1:3306/campus_platform?charset=utf8mb4`
- `REDIS_URL`：已有 Redis 的实际地址；当前工作区映射到本机 6379，虚拟机实例则填写可达虚拟机 IP。用户名、密码按实例认证方式填写。
- `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`：模型服务地址、密钥和模型名

`.env` 不要提交，仓库只提交 `.env.example`。

独立意图路由通过 INTENT_ENABLED=true 开启，复用 LLM_*；可选 INTENT_TIMEOUT_SECONDS=5、INTENT_MIN_CONFIDENCE=0.70、INTENT_INPUT_MAX_TOKENS=6000。现有 .env 不会自动更新。修改配置后重启后端，在 API 文档调用 POST /api/v1/intent/route，正文为已存在的 conversation_id 和 message。独立接口只返回决策。工作台选择“自动”，或聊天请求传 answer_mode=auto，即可在同一次幂等运行内分类并执行单个 Agent。业务目标还需 AGENT_ENABLED=true，资料目标还需配置并启用 RAG_ENABLED；未选中的能力关闭不影响普通自动问答。文字“确认”只提示核对预览并点击确认按钮。详见 [完整请求/响应及限制](docs/design/intent-routing.md)。

## 2. 创建数据库

在 MySQL 中创建数据库（Alembic 只建表，不建库）：

```sql
CREATE DATABASE campus_platform CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

## 3. 安装后端依赖

项目使用独立 Conda 环境 `campus-smart`。如果 Conda 激活正常：

```powershell
conda activate campus-smart
python -c "import sys; print(sys.executable)"
```

输出应包含 `D:\condaenv\campus-smart\python.exe`。如果不激活环境，可直接使用绝对路径解释器：

```powershell
& "D:\condaenv\campus-smart\python.exe" -m pip install -r backend\requirements.txt
```

## 4. 执行数据库迁移

应用启动不会自动建表，必须先执行迁移：

```powershell
& "D:\condaenv\campus-smart\python.exe" -s -m alembic -c backend\alembic.ini upgrade head
```

迁移脚本读取 `.env` 中的 `MYSQL_URL`。尚未填写时迁移会明确报错。

## 5. 启动后端

激活环境后执行：

```powershell
python -s -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

未激活环境时使用等价的绝对路径命令：

```powershell
& "D:\condaenv\campus-smart\python.exe" -s -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

必须带 `-s`，关闭 Python 的 user site（`%APPDATA%\Python\Python311\site-packages`）。本机该目录存在旧版 `protobuf 6.31.1`、`pydantic 2.12`、`fastapi`、`uvicorn` 等包，会排在 Conda 环境之前并覆盖 `campus-smart` 的依赖，典型症状是资料检索报 `VECTOR_STORE_UNAVAILABLE`，日志里 `error_type=VersionError`（protobuf `gencode ... runtime ...` 不兼容）。等价做法是先执行 `$env:PYTHONNOUSERSITE = '1'` 再启动。后端的所有命令（启动、迁移、测试、`app.cli.knowledge`）都应带 `-s` 或设置该变量。

参数说明：

- `app.main:app`：加载 `backend/app/main.py` 中的 FastAPI 应用对象
- `--app-dir backend`：把 `backend/` 加入 Python 模块搜索路径
- Windows 使用本地重排时保持单 worker，不加 `--reload`：当前 Uvicorn 的重载模式使用不支持异步子进程的事件循环，会导致重排启动 `NotImplementedError`。修改代码后手动重启；启动成功需看到 `Application startup complete` 和服务监听日志。
- `--host 127.0.0.1`：仅允许本机访问
- `--port 8000`：后端监听 8000 端口

启动后可以访问：

- API 文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/api/v1/health>

若 Vite 显示 `http proxy error` / `ECONNREFUSED`，先确认后端已成功启动。后端启动失败时，开发代理可能返回空的 HTTP 500；旧前端随后解析 JSON 会显示 `Unexpected end of JSON input`，应先处理后端终端中的首个异常。

## 6. 启动前端

打开第二个 PowerShell 窗口：

```powershell
cd "D:\study file\实习文件\校园智能服务平台\frontend"
npm install
npm run dev
```

前端默认运行在 <http://127.0.0.1:5173>，Vite 会把 `/api` 代理到 `http://127.0.0.1:8000`。

## 7. 验证和停止服务

保持后端窗口运行，在第三个 PowerShell 窗口执行：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
```

返回 `data.status=ok` 只说明 API 进程存活，不证明数据库、模型、Embedding 或重排可用；功能可用性需另查实际接口。在运行后端或前端的窗口按 `Ctrl + C` 即可停止。

## 测试

后端测试使用独立 SQLite 与可注入的模型/缓存替身，不会连接真实 MySQL、Redis 或付费模型：

```powershell
& "D:\condaenv\campus-smart\python.exe" -s -m pytest backend\tests -q
```

前端测试与生产构建：

```powershell
cd frontend
npm test
npm run build
```

真实外部依赖的集成测试需要显式提供测试专用连接串（数据库名必须以 `_test` 结尾，Redis 建议用独立 DB）：

```powershell
$env:TEST_MYSQL_URL='mysql+asyncmy://root:<密码>@127.0.0.1:3306/campus_platform_test?charset=utf8mb4'
$env:TEST_REDIS_URL='redis://<用户>:<密码>@<测试Redis地址>:6379/15'
& "D:\condaenv\campus-smart\python.exe" -s -m pytest backend\tests\test_external_integration.py -q
```

## 本地基础设施：三选一

聊天与记忆模块需要 MySQL 和 Redis。前两种方式后端和前端都在宿主机运行，第三种把整个项目放进容器。

### 方式 A：本机 MySQL + 已有 Redis（推荐）

- MySQL：本机 `mysqld` 已在 `3306` 运行，在 `.env` 填好账号密码即可。
- Redis：只要 `127.0.0.1:6379` 能 `PING` 通（虚拟机端口转发或已有容器都算），直接用 `redis://127.0.0.1:6379/0`。

快速确认：

```powershell
Test-NetConnection 127.0.0.1 -Port 3306 -InformationLevel Quiet
Test-NetConnection 127.0.0.1 -Port 6379 -InformationLevel Quiet
```

### 方式 B：用 Docker 起 MySQL 和 Redis

只起数据服务时，显式写出服务名，避免把后端和前端也一起拉起来。启动前先确认端口占用：

```powershell
cd "D:\study file\实习文件\校园智能服务平台"
Test-NetConnection 127.0.0.1 -Port 3306 -InformationLevel Quiet   # 本机 MySQL
Test-NetConnection 127.0.0.1 -Port 6379 -InformationLevel Quiet   # 可能已有 Redis
Test-NetConnection 127.0.0.1 -Port 3307 -InformationLevel Quiet   # Docker MySQL 用的端口
docker compose up -d mysql redis
docker compose ps
```

如果准备复用已有的 Redis，就只起 MySQL；Compose 新 Redis 默认映射 6380，与已有 6379 隔离：

```powershell
docker compose up -d mysql
```

并把 `REDIS_URL` 指向已有的 Redis。查看已有容器：

```powershell
docker ps --format "{{.Names}} {{.Image}} {{.Ports}}"
```

说明：

- MySQL 映射到宿主机 `3307`，避免与本机 `3306` 冲突；可用 `MYSQL_HOST_PORT` 覆盖。
- 两个端口只绑定 `127.0.0.1`，不对局域网暴露。
- MySQL 镜像为 `mysql:8.4`，首次运行会拉取；Redis 若已有镜像但 tag 不同，可用 `$env:REDIS_IMAGE='你的tag'` 覆盖，或先 `docker tag` 成 `redis:7.4-alpine`。
- 数据保存在命名卷 `campus-smart_mysql_data` 和 `campus-smart_redis_data`。

源码应用连接上述 Compose 数据服务时，对应的 `.env`（复用已有 Redis 则保留原连接串）：

```dotenv
MYSQL_URL=mysql+asyncmy://campus:campus_dev_password@127.0.0.1:3307/campus_platform?charset=utf8mb4&allow_public_key_retrieval=true
REDIS_URL=redis://127.0.0.1:6380/0
```

上面的 MySQL 公钥获取参数仅用于本地隔离演示，适配 asyncmy 0.3 与 MySQL 8 的默认认证；公开部署应使用验证服务器身份的 TLS 或固定公钥。

重置数据（会删除数据卷，谨慎使用）：

```powershell
docker compose down -v
```

### 方式 C：全栈容器化（frontend + backend + mysql + redis）

适合换机器复现和演示。前端、后端、MySQL、Redis 全部在容器里，宿主机不需要安装 Python、Node 或数据库：

```powershell
cd "D:\study file\实习文件\校园智能服务平台"
docker compose build backend frontend
docker compose up -d --wait mysql redis
docker compose run --rm --no-deps backend python -m alembic -c alembic.ini upgrade head
docker compose up -d --wait backend frontend
```

启动后访问 <http://127.0.0.1:8080>（前端）和 <http://127.0.0.1:8000/docs>（后端文档）。应用不会自动建表。Compose Redis 默认映射 6380，避免已有 6379；RAG 配置、持久化、资料导入、本地模型与隔离验收见 [部署与运行交接](docs/deployment.md)。

Chroma：RAG 默认使用 `.data/rag/chroma` 本地目录。先停止后端再运行离线资料维护命令，配置和导入步骤见 [RAG 实施记录](docs/implementation-rag.md)。

## 文档

- [docs/README.md](docs/README.md)：阅读顺序、文档职责与历史记录边界
- [docs/HANDOFF.md](docs/HANDOFF.md)：当前实现、验证基线与下一模块交接

- `docs/PRD.md`：产品需求和 MVP 验收标准
- [docs/ROADMAP.md](docs/ROADMAP.md)：开发阶段、验收目标、当前进度与下一步
- `docs/deployment.md`：本地开发、Docker 全栈运行和上线注意事项
- `AGENTS.md`：开发与 Agent 约束
- `docs/design/`：API、聊天记忆、RAG、业务工具、编排和前端设计
- `docs/implementation-chat.md`：聊天模块实施记录
- [docs/implementation-delivery.md](docs/implementation-delivery.md)：阶段 6 的运行证据与交付边界
- [docs/implementation-online.md](docs/implementation-online.md)：真实在线功能验收、问题修复及复验结果
- [scripts/online/README.md](scripts/online/README.md)：显式在线功能验收的运行方式与副作用
