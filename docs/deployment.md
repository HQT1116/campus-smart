# 部署与运行方式

本文说明本地开发、Docker 全栈运行和未来上线的差异。结论先说：**把代码上传 GitHub 和是否使用 Docker 没有关系**，仓库里放不放 Docker 文件都不影响别人克隆代码；Docker 解决的是“换一台机器怎么把服务跑起来”的问题。

## 三种运行方式

| 方式 | 适用场景 | 命令 | 说明 |
| --- | --- | --- | --- |
| 源码运行 | 日常开发、调试后端或前端 | 见 README 第 3～6 节 | MySQL、Redis 用本机或虚拟机里的已有实例，后端和前端都在宿主机跑 |
| 数据服务容器化 | 本机没有 MySQL/Redis，或想隔离数据 | `docker compose up -d mysql redis` | 只起数据库和缓存，应用仍在宿主机跑 |
| 全栈容器化 | 演示、交付、换机器复现 | `docker compose up -d --build` | frontend + backend + mysql + redis 都在容器里 |

## 全栈 Docker 启动

前置条件：安装 Docker Desktop，并确认 `docker version` 能连上引擎。首次构建需要联网拉取 `python:3.11-slim`、`node:20-alpine`、`nginx:1.27-alpine` 等基础镜像。

```powershell
cd "D:\study file\实习文件\校园智能服务平台"
Copy-Item .env.example .env     # 已存在则跳过，至少填好 LLM_* 三个字段
docker compose up -d --build
docker compose ps
```

启动后：

- 前端：<http://127.0.0.1:8080>
- 后端 API 文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/api/v1/health>

### 首次启动必须先执行迁移

后端启动时不会自动建表，也不会 `create_all`。第一次全栈启动后，用一次性容器执行 Alembic：

```powershell
docker compose run --rm backend python -m alembic -c alembic.ini upgrade head
```

`backend` 镜像里已经包含 `alembic.ini` 和 `migrations/`，容器内的 `MYSQL_URL` 指向 `mysql:3306`，所以这条命令不需要额外参数。跳过这一步时接口会返回 `DATABASE_UNAVAILABLE`，日志里会出现缺少数据表的告警。

### 常用运维命令

```powershell
docker compose ps                      # 查看状态和健康检查结果
docker compose logs -f backend         # 跟踪后端日志
docker compose up -d --build backend frontend   # 只重建应用
docker compose restart backend
docker compose down                    # 停止并保留数据卷
docker compose down -v                 # 停止并删除数据卷（会清空数据）
```

## 配置怎么进容器

- 镜像里**不包含** `.env`。`backend/.dockerignore` 和 `frontend/.dockerignore` 都会排除 `.env`。
- `docker compose` 会自动读取仓库根目录的 `.env` 做变量插值，`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` 等通过 `environment:` 传给 backend 容器。
- 容器内连接数据库一律使用服务名：`mysql:3306`、`redis:6379`。写成 `127.0.0.1` 会指向容器自己。
- `.env.example` 里的 `MYSQL_URL`、`REDIS_URL` 是给源码运行方式用的；全栈容器的连接串由 compose 生成，不受这两行影响。

可用的覆盖变量：

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `MYSQL_HOST_PORT` | `3307` | 容器 MySQL 映射到宿主机的端口 |
| `REDIS_HOST_PORT` | `6379` | 容器 Redis 映射到宿主机的端口 |
| `BACKEND_HOST_PORT` | `8000` | 后端映射端口 |
| `FRONTEND_HOST_PORT` | `8080` | 前端映射端口 |
| `MYSQL_DATABASE` / `MYSQL_USER` / `MYSQL_PASSWORD` / `MYSQL_ROOT_PASSWORD` | 见 compose | 容器 MySQL 的库名和账号 |
| `MYSQL_IMAGE` / `REDIS_IMAGE` | `mysql:8.4` / `redis:7.4-alpine` | 本地已有其它 tag 时覆盖 |

四个端口都只绑定 `127.0.0.1`，同一局域网的其他机器访问不到。

## 数据持久化

- `campus-smart_mysql_data`：MySQL 数据目录。
- `campus-smart_redis_data`：Redis AOF 文件。Redis 只缓存近期上下文，丢失后可由 MySQL 重建。
- Chroma 已在本地 RAG 3A 使用，代码默认持久化目录是 `.data/rag/chroma`。当前 `docker-compose.yml` 未挂载该目录、也未注入 `EMBEDDING_*`/`RAG_*` 配置，因此容器内 RAG 尚不可用；要做全栈 RAG 需补数据卷和这些环境变量。

## SSE 与反向代理

聊天接口 `/api/v1/chat/stream` 是 SSE。前端容器里的 nginx 对这个路径单独设置：

- `proxy_buffering off`、`proxy_cache off`：否则 nginx 会攒够缓冲才下发，流式效果消失。
- `proxy_read_timeout 300s`：比 `CHAT_TOTAL_TIMEOUT_SECONDS`（默认 120 秒）宽裕。
- `resolver 127.0.0.11` + 变量形式的 `proxy_pass`：容器重建换 IP 后 nginx 能重新解析 `backend`，不会一直 502。

自己加一层网关时，同样要关闭缓冲并放宽读超时，否则会出现“回答一次性蹦出来”或“流被截断”。

## 上线前必须处理的事

当前实现只适合本地和演示环境，公开部署前至少要做到：

1. **统一认证**。现在非 `development` 环境下所有业务接口因为没有认证直接返回 401，前端靠 `X-Demo-User-Id` 传演示身份。上线前需要接入真实登录，把用户身份改成从服务端会话或令牌里取。
2. **密钥管理**。`.env` 只用于本地。生产环境用平台注入的环境变量或密钥管理服务，不要把密钥写进镜像层，也不要写进 Git。
3. **迁移流程**。保持用一次性容器或部署步骤执行 `alembic upgrade head`，不要改成应用启动时自动建表，避免多副本同时改结构。
4. **数据库账号**。给应用建独立的最小权限账号，不要用 root；MySQL 使用 `utf8mb4` 和 `utf8mb4_unicode_ci`。
5. **对外暴露方式**。容器端口现在只绑 `127.0.0.1`。对外服务需要用既有的反向代理或负载均衡，并在那一层终止 TLS。
6. **资源与日志**。给容器设 `mem_limit`、日志轮转（`logging.options.max-size` / `max-file`），并确认日志不含密钥和完整提示词。
7. **镜像体积**。`backend/requirements.txt` 里包含 pytest 等测试依赖，生产镜像可以拆成 `requirements.txt` + `requirements-dev.txt` 以减小体积。
8. **模型可用性**。`LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL` 任一为空时模型不可用，聊天接口返回 `LLM_NOT_CONFIGURED`（503），其它接口正常。

## 关于把项目上传 GitHub

- 需要提交：源码、`docker-compose.yml`、`backend/Dockerfile`、`frontend/Dockerfile`、`frontend/nginx.conf`、`.env.example`、`docs/`。
- 不要提交：`.env`、`.data/`、`frontend/node_modules/`、`frontend/dist/`、`__pycache__/`。这些已经在 `.gitignore` 里。
- 别人克隆后有一条最短路径：`Copy-Item .env.example .env` → 填 `LLM_*` → `docker compose up -d --build` → 执行一次迁移。这个体验是 Docker 带来的主要收益。

## 常见问题

- **`docker compose up` 报端口被占用**：本机 MySQL 已用 3306、已有 Redis 已用 6379 时会冲突。只起需要的服务（`docker compose up -d mysql`），或改 `MYSQL_HOST_PORT`、`REDIS_HOST_PORT`。
- **Windows 上 `docker` 命令报 `permission denied ... docker_engine`**：Docker Desktop 没启动或当前用户不在 `docker-users` 组，先把 Docker Desktop 起来。
- **前端能打开但接口 502**：backend 还没健康。看 `docker compose ps` 里 backend 的状态，再看 `docker compose logs backend`。
- **接口返回 `DATABASE_UNAVAILABLE`**：没执行迁移，或容器 MySQL 还没就绪。
- **聊天返回 `LLM_NOT_CONFIGURED`**：`.env` 里 `LLM_*` 没填全，改完执行 `docker compose up -d backend` 重新注入环境变量。
- **首次构建很慢**：`pip install` 和 `npm ci` 都要联网下载，第一次几分钟属正常，之后有构建缓存会快很多。
- **`pip install` 阶段编译失败（例如 `asyncmy`）**：多数情况是取不到预编译 wheel，把 `backend/Dockerfile` 的基础镜像换成 `python:3.11`，或在安装前加一行 `RUN apt-get update && apt-get install -y --no-install-recommends gcc g++`。
- **需要清理构建缓存重来**：`docker compose build --no-cache backend frontend`。