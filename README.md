# 校园智能服务平台

FastAPI + Vue 3 的校园问答与模拟业务工作台。统一聊天入口先做三路并行意图识别，再分派通用、知识库、场馆、账单或可选学术 Agent；多目标可使用 M1 并行或 Planner/ReAct 闭环。知识库支持 Markdown/TXT/PDF 上传、版本化结构切片、混合检索和有界补读；业务必须先预览，再由用户按钮确认。

项目仍使用开发演示身份，账单和预约为模拟服务。功能已实现、默认开关、真实环境是否启用是三个不同事实；请按 [功能范围](docs/PRD.md) 和 [验证记录](docs/implementation.md) 判断。

## 从哪里开始

| 目的 | 文档 |
| --- | --- |
| 安装、启动、迁移、导入、维护、备份 | [运行手册](docs/deployment.md) |
| 查找技术契约 | [文档目录](docs/README.md) |
| HTTP、错误和数据表 | [API 与领域模型](docs/design/api-and-domain-model.md) |
| 问题排查 | [故障排查](docs/troubleshooting.md) |
| 当前限制和下一步 | [开发进度](docs/ROADMAP.md) |
| 接手工作区 | [开发交接](docs/HANDOFF.md) |

`智能客服.md` 保留原始设想，不能据此推定全部能力已经上线。

## 本机快速启动

要求 Python 3.11、Node.js 22.18+、MySQL 8 和已有可达 Redis。Docker 为可选替代。以下在项目根目录运行；解释器路径按本机环境替换。

首次安装时准备 `.env`（已有文件不要覆盖），填写 MYSQL_URL、REDIS_URL、LLM_*，并设 INTENT_ENABLED=true 供工作台 auto 入口使用。密码中特殊字符需 URL 编码；真实密钥不能提交。

~~~powershell
Copy-Item .env.example .env
& 'D:/condaenv/campus-smart/python.exe' -s -m pip install -r backend/requirements.txt
npm --prefix frontend ci
~~~

MySQL 需先存在 `campus_platform` 数据库，应用不自动建库建表。已有数据先备份，再执行迁移：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini upgrade head
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini current
~~~

源码 head 为 `0009_knowledge_import`，迁移文件名为 `0009_knowledge_import_idempotency.py`。上面的命令读取当前配置，本说明不代表已对某个运行库执行迁移。

分别在两个终端启动：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
~~~

~~~powershell
npm --prefix frontend run dev
~~~

工作台 <http://127.0.0.1:5173>，OpenAPI <http://127.0.0.1:8000/docs>。`GET /api/v1/health` 只表示进程存活。Windows 本地重排使用单 worker，不加 `--reload`；所有 Python 命令带 `-s`，避免用户目录旧依赖覆盖选定环境。

工作台固定发送 `auto`。需要意图识别设置 `INTENT_ENABLED=true`；业务 Agent 设置 `AGENT_ENABLED=true`；知识库设置 `RAG_ENABLED=true` 并配置独立 `EMBEDDING_*` 与距离阈值。多 Agent、三级记忆和 MCP 默认关闭，启用依赖与预算见运行手册。MCP 开启后要启动领域 Server，上传仍使用同一知识库入口。

## 验证与目录

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q
npm --prefix frontend test
npm --prefix frontend run build
~~~

普通测试使用隔离数据和适配器替身；真实 MySQL/Redis 测试需要显式测试连接。在线脚本会调用供应商并产生费用，不属于普通测试。当前全量结果和未通过项见验证记录。

- `backend/`：API、服务、适配器、Schema、迁移及测试。
- `frontend/`：工作台、客户端协议、状态和组件测试。
- `docs/`：现行需求、模块设计、运行与验证。
- `scripts/`：隔离交付与在线验证入口。
- `.data/`：本地原件、版本、索引和诊断产物，不提交。

修改跨模块接口前先更新对应设计；同一规则只在所属模块定义，其他文档链接引用。旧阶段计划已合并到现行设计和验证记录，不继续维护第二份契约。
