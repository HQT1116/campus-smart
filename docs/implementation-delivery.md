# 阶段 6：交付与运行验收记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

更新日期：2026-12-15。范围为本地演示交付与复现，设计见 [delivery.md](design/delivery.md)，操作手册见 [deployment.md](deployment.md)。正式质量测评继续后置；公开部署、统一认证和 MCP 扩展不在本阶段。

## 交付内容

- Compose 显式注入全部 Settings 配置，包含聊天预算、Agent、独立 Embedding、RAG、改写、BM25/RRF、重排和邻块设置。
- RAG 使用项目命名卷 /app/.data/rag，保存来源原件、版本正文与 Chroma。输入目录只读挂载 /imports；提供两份可随仓库交接的虚构校园 Markdown 资料。
- backend 以 UID 10001 运行；前后端构建上下文排除 .env；应用日志按 10 MiB × 3 轮转。
- Compose Redis 宿主机默认端口调整为 6380，与已有 6379 服务隔离。源码开发连接和真实 .env 未修改。
- 明确构建 → 数据服务健康 → 一次性 Alembic 迁移 → 应用启动 → 功能验收的顺序，应用不自动建表。
- 默认后端镜像支持文本导入、真实 Chroma、独立在线 Embedding 和 HTTP 重排。新增可选 local-rag target/overlay，在独立 /opt/rag 环境安装 PDF 与本地重排依赖；实际验证边界见下文。
- 保存 Python 3.11/Linux 已验收依赖约束 requirements-linux.lock.txt；默认 Docker 构建以此约束 requirements.txt，前端继续 npm ci。
- scripts/delivery/run.py 提供随机隔离项目的自动验收与清理，供应商替身只用于验收 overlay，不接入应用运行时。

## 发现并修复的问题

1. 可选距离阈值未设置时，容器环境为空字符串，原配置解析会失败。先执行两项失败测试，再增加单字段归一化；RAG 启用时仍要求显式阈值，不偷偷提供通过门槛。
2. 新安装 asyncmy 0.3 默认拒绝通过非 TLS 连接获取 MySQL 8 的认证公钥，干净数据卷迁移失败。补充 cryptography，并在隔离本地 Compose URL 显式允许公钥获取。真实迁移重新通过，未修改源码数据库连接或业务库。公网环境必须配置验证身份的 TLS 或固定公钥。
3. Docker Hub 网络超时，改用显式基础镜像覆盖变量访问官方镜像 ECR 副本；未修改全局 Docker 网络配置。pip 下载慢时提供可配置 PIP_INDEX_URL，本次重建使用清华源。

## 验证证据

| 验证 | 结果 |
| --- | --- |
| Windows 后端全量 | 266 passed, 3 skipped, 7 warnings；643.46 秒 |
| Linux 镜像后端全量 | 267 passed, 2 skipped, 7 warnings；52.52 秒 |
| 前端测试 | 20 passed |
| TypeScript 与生产构建 | 通过，9.58 秒；保留既有大包提示 |
| 默认镜像构建 | backend / frontend 均通过；加入 Linux 依赖约束后的 backend 重建与全栈复验通过 |
| 配置结构 | 默认、local-rag overlay、acceptance overlay 均通过 config -q |
| Settings 映射 | 全字段覆盖，非空 JSON 参数与可选阈值装载通过 |
| 隔离全栈 | 11 组场景通过，见下表 |
| 专用真实 MySQL / Redis | 2 passed；最终锁定镜像复验 0.46 秒 |
| 镜像 pip check | No broken requirements found |
| 运行身份与配置排除 | UID 10001；镜像内无 /.env 或 /app/.env |

Windows 跳过项为未配置的两个专用依赖测试和符号链接权限测试；Linux 符号链接用例通过，专用依赖在隔离 Compose 栈另行执行通过。7 项告警来自故意无效的 Embedding fixture 及既有 Chroma legacy configuration，不代表失败。

首次完整通过的隔离栈项目为 campus-delivery-be15bdb66e；加入 Linux 依赖约束后，使用新的空卷项目 campus-delivery-4293dba7f1 再次通过全部场景。最终报告为 [.data/delivery/campus-delivery-4293dba7f1/result.json](../.data/delivery/campus-delivery-4293dba7f1/result.json)。两轮均使用 MySQL 库 campus_delivery_test、Redis DB 0/15、独立 MySQL/Redis/RAG 卷和端口 13317/16389/18017/18087。HTTP 模型、Embedding、重排为供应商替身，MySQL、Redis、Chroma、FastAPI、nginx 和 Vue 产物是真实运行。

最终默认 backend 镜像 ID 为 sha256:ec5fde2a6b7d8b9e1a7f694a017a1a4d48a0d163a81709e5fb3cf6f76de4a972；镜像 pip freeze 与 requirements-linux.lock.txt 一致。镜像 ID 记录本次本机构建产物，不代表可从公共仓库拉取。

| 场景 | 验证内容 |
| --- | --- |
| 1. 干净迁移 | Alembic upgrade head 执行两次，current=0004_business |
| 2. 资料发布 | 非 root 用户从只读目录导入两份资料，SQL/真实 Chroma 发布成功 |
| 3. 代理与流式 | nginx 提供前端与 API，文本增量有实际时间间隔，无积攒后一次性返回 |
| 4. RAG | 来源正文可读，改写、Embedding、HTTP 重排均有实际调用，degraded_steps 为空 |
| 5. Agent | 场馆查询与两轮账单槽位合并，工具状态可恢复 |
| 6. 业务约束 | 预览未写入，明确确认后创建，重复确认相同结果，隔离身份与参数错误 |
| 7. 依赖失败 | 供应商替身返回 401，SSE 给出 MODEL_AUTH_ERROR |
| 8. 应用重建 | backend/frontend force-recreate 后历史、工具记录、业务结果、来源与实时检索仍可用 |
| 9. 数据服务恢复 | 停止并恢复 MySQL/Redis 后重新验证持久状态与检索 |
| 10. 真实依赖测试 | MySQL 并发只接受一个运行，Redis 版本原子更新与 TTL |
| 11. 依赖一致性 | 容器 pip check 通过 |

替身调用统计：Embedding 3、回答流 5、改写 1、重排 1、工具决策 6、认证失败 1。统计仅说明协议链路被执行，不代表质量或性能结论。

## 验证命令与产物

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --basetemp .data/test-tmp/delivery-final-2 --tb=short
npm --prefix frontend test
npm --prefix frontend run build
& 'D:/condaenv/campus-smart/python.exe' -s scripts/delivery/run.py --skip-build --registry-prefix public.ecr.aws/docker/library/
git diff --check
~~~

Linux 全量测试通过只读挂载 backend 源码运行于交付镜像，PYTHONPATH=/workspace/backend，临时测试目录 /tmp/delivery-tests，未挂载根目录 .env 或开发数据。

本地忽略产物：.data/delivery/<project>/result.json、compose.log（含迁移、测试、pip freeze 与清理输出）。失败的第一轮空卷迁移也保留日志，随后使用新的空卷重跑成功。所有验收容器、网络和卷已删除，原有 redis 服务继续运行；业务 MySQL、现有 Chroma 与 .env 均未改动。

## 可选 local-rag 镜像构建结果

配置结构检查通过，但镜像构建与 Linux 真实模型运行尚未验收。构建尝试先遇到 Debian HTTP 下载内容大小不匹配，切换 HTTPS 后曾完成系统包安装；随后 PyTorch CPU wheel 下载出现 SSLEOFError。增加独立环境 pip 升级后再次尝试，最新一次在 Debian 大包下载阶段长时间等待，于 2026-12-15 17:42 停止本次构建，退出码为 1，未生成可交付的 local-rag 镜像。最新本地日志为 [.data/delivery-local-rag-build.log](../.data/delivery-local-rag-build.log)。未关闭 TLS 校验或修改全局 Docker 网络。

local-rag 镜像使用独立标签，不覆盖已通过的默认 backend 镜像。后续需在依赖仓库稳定可达时完成构建、/opt/rag 内 pip check、Linux 模型准备，以及真实 PDF 导入和本地重排冒烟。现有阶段 3 的源码环境真实模型记录继续有效；默认镜像的 Markdown/HTTP 重排验收结果不包含上述可选项。

## 交付边界与待验收项

2026-12-15 后续在线增量：真实改写、混合检索/本地重排、业务 function calling、预览确认和重启后实时检索已通过完整在线验收，共 9 组场景、15 次响应；最终回复标记问题已修复并复验，见 [在线记录](implementation-online.md)。交付镜像未因该源码修复重建。下列“未发起付费请求”仅指本交付阶段原始运行。

- 已在本机 Docker Desktop 的 Linux 容器及新数据卷完成交付复现；没有声称已在另一台实体机器执行。
- 默认镜像的 RAG 运行验收使用 Markdown、HTTP Embedding 与 HTTP 重排。PDF 与本地重排在源码环境已有阶段 3 的真实模型记录；可选 local-rag Docker 镜像另列构建结果，不与默认栈混为一项。
- 真实供应商此前 MODEL_AUTH_ERROR 尚待恢复认证后复验在线改写、function calling 和自然语言槽位抽取。本轮未修改密钥、未发起付费在线请求。
- 正式 Recall/MRR、答案质量测评、阈值校准、调优、压力测试继续后置。
- 公网发布前仍需要正式认证、生产密钥、TLS、资源限制及生产备份恢复演练。本阶段仅验证保留卷的恢复，没有伪称灾备导入已验收。
