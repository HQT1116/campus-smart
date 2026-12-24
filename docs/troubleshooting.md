# 疑难问题记录

2026-12-21 MCP排障：连接失败先核对所选Server进程/回环端点与两端独立服务凭据；MCP_CONTRACT_MISMATCH检查SDK版本/静态Schema；MCP_CONTEXT_INVALID或重放错误不要重发预览，先GET读取SQL状态。knowledge需已有Embedding/索引配置，公共索引维护时停止knowledge_server；论文Redis限流不可用会拒绝新上游访问。完整运行边界见 [实施记录](implementation-mcp.md)。Windows全测使用独立系统临时目录；本轮测得项目盘SQLite提交远慢于系统盘，不能靠放宽生产超时规避。

更新日期：2026-12-17。本文记录开发过程中排查成本较高的问题，每条包含现象、排查过程、根本原因、解决方案和预防措施，方便后续复用。

## 记录规范

- 按出现时间顺序编号，一条一个问题。
- 每一条至少写清：现象、排查过程、根本原因、解决方案、预防措施。
- 涉及密钥、账号、个人数据的内容一律脱敏或不写。

## 1. Chroma 报 protobuf 版本冲突，前端只显示「资料索引暂不可用」

出现时间：2026-12-08。影响范围：RAG 资料问答、后端聊天接口。

### 现象

- 前端发送问题后提示「生成失败」「资料检索暂不可用」，后端进程本身没有报错，接口返回 200。
- SSE 流里只给出 `code: VECTOR_STORE_UNAVAILABLE`、`message: 资料索引暂时不可用`，没有更具体的信息。
- 单独测试 Embedding、命令行导入向量库都正常，很容易误判成网络或 Embedding 服务的问题。

### 排查过程

1. 先确认 Embedding 服务：命令行多次测试均返回 1024 维，接口正常，排除模型侧。
2. 给向量适配器补日志后复现，拿到真实异常：

   ```
   vector_store_call_failed error_type=VersionError error_message=Detected incompatible Protobuf Gencode/Runtime versions when loading google/rpc/error_details.proto: gencode 6.33.5 runtime 6.31.1...
   ```

3. 对比解释器实际加载路径，发现不带 `-s` 启动后端时，`google.protobuf` 来自用户目录，而不是 campus-smart 环境：
   - 实际加载：`C:\Users\<用户>\AppData\Roaming\Python\Python311\site-packages` 内的 `protobuf 6.31.1`
   - 期望加载：`D:\condaenv\campus-smart\Lib\site-packages` 内的 `protobuf 7.36.2`

### 根本原因

- CPython 的 `site.py` 初始化时先执行 `addusersitepackages()`，再执行 `addsitepackages()`，用户级 `site-packages` 排在虚拟环境前面。遇到同名包会先命中用户目录。
- conda 环境默认保持 `ENABLE_USER_SITE=True`（与 `python -m venv` 不同），所以用户目录里的旧版本一直能覆盖环境内的包。
- 该用户目录里存在一批旧依赖：`protobuf 6.31.1`、`pydantic 2.12.4`、`pydantic-core 2.41.5`、`fastapi 0.165.2`、`uvicorn 0.55.0`、`typing_inspection 0.4.2` 等。这些包本应装在 campus-smart 环境里，说明之前有一次 `pip install` 落到了用户目录。
- `googleapis-common-protos` 的 proto 按 gencode 6.33.5 生成，运行期却用了 6.31.1 的 protobuf，违反「运行时不得低于生成版本」的约束，Chroma 通过 gRPC 加载 `google/rpc/error_details.proto` 时抛 `VersionError`。
- 向量适配器当时把所有非预期异常统一包装成 `VECTOR_STORE_UNAVAILABLE`，把底层错误吞掉，前端只能看到含糊提示。

### 解决方案

- 启动后端时加 `-s`，让解释器忽略用户级 `site-packages`，只用 campus-smart 环境内的包：

  ```powershell
  & 'D:/condaenv/campus-smart/python.exe' -s -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
  ```

- 等价做法是设置环境变量 `PYTHONNOUSERSITE=1`。
- 清理冲突：用户目录里那批旧包可以卸载。本案例中卸载 `protobuf`、`pydantic`、`pydantic-core`、`fastapi`、`uvicorn` 后重新安装，问题消失。
- 同时补上适配器日志，异常时输出 `error_type`、`error_message`、`cause_type`、`cause_message`，避免再次只看到笼统错误码。

### 预防措施

- 本项目所有后端命令统一带 `-s`（README 和实施文档已同步）。
- 安装依赖时留意 pip 输出里的 `Defaulting to user installation because normal site-packages is not writeable`，出现即说明装错了位置。
- 排查包问题时先看解释器实际加载路径，而不是只看版本号，例如：

  ```powershell
  & 'D:/condaenv/campus-smart/python.exe' -c "import google.protobuf; print(google.protobuf.__file__)"
  ```

- 适配器不要无差别吞异常，至少保留底层 `error_type` 和 `error_message` 用于定位，对外仍返回稳定的业务错误码。
- 不建议直接删整个用户 `site-packages`，里面可能有其它项目的依赖，按冲突包逐个处理即可。

## 2. Windows 重排器启动失败，页面提示 JSON 解析错误

出现时间：2026-12-15。影响范围：Windows 源码启动、本地重排、前端所有 JSON API 请求。

### 现象与排查

- 后端 lifespan 在 LocalReranker.start → asyncio.create_subprocess_exec 抛出 NotImplementedError，显示 Application startup failed。
- Vite 输出 /api/v1/health 的 ECONNREFUSED；点击新建会话或发送消息显示 Failed to execute 'json' on 'Response': Unexpected end of JSON input。
- 实际请求前端代理的健康地址，得到 HTTP 500、text/plain、0 字节正文；后端 8000 未监听。前端 checked() 未检查响应就直接 response.json()，因此最终显示解析异常。

### 根本原因

本机 Windows/Python 3.11 的 Uvicorn 0.55.0 在 --reload 模式使用 SelectorEventLoop，不支持 asyncio 异步子进程；LocalReranker 原先未将该异常转成受控的 RERANK_UNAVAILABLE，导致应用启动退出。单进程、不带 --reload 时使用 ProactorEventLoop，可正常启动重排子进程。模型供应商认证错误与本问题独立。

### 解决方案与预防

在原后端终端按 Ctrl+C 停止旧重载进程，再从仓库根目录运行：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
~~~

Windows 使用本地重排时不加 --reload 或多 worker；修改代码后手动重启。等待 Application startup complete 和监听日志后，检查 http://127.0.0.1:8000/api/v1/health，再刷新前端。旧重载进程可能仅绑定端口而未提供服务，不能只依据进程存在判断启动成功。

LocalReranker 现在将不支持子进程的循环转为 RERANK_UNAVAILABLE 并给出启动模式日志，应用按已有规则继续运行、检索标记 rerank_unavailable；完整重排功能仍需正确启动模式。前端把空响应、HTML、截断 JSON 和非法响应结构转为安全的 ApiError；合法后端错误保留原 code/message/details，不输出原始响应正文，不自动重放 POST。

### 修复验证

- 后端一项新增测试先复现 NotImplementedError，前端三项新增测试先复现空/无效响应，修复后通过。
- Windows 针对后端测试 24 passed；Linux 镜像只读挂载最新源码执行后端全量 268 passed、2 skipped、7 项既有告警，59.73 秒。两个专用外部依赖测试本轮未配置；此前交付隔离栈已有通过记录。
- 前端全量 23 passed；TypeScript/生产构建通过，7.19 秒，保留既有大包提示。
- Windows 真实本地重排使用 ProactorEventLoop，加载并完成两条中文句对评分，相关资料优先，含启动 8.77 秒。临时服务在隔离端口 18018 成功启动，健康 200；数据库/Redis 连接在临时进程内清空，未修改 .env、业务数据或现有索引，验证进程已停止。
- 用户当前 8000 健康接口、经 5173 代理健康接口及两条路径的会话列表只读请求均恢复 200、合法 JSON。未发送真实模型请求或新增会话/预约/账单。

验证命令：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests/test_rerank_process.py backend/tests/test_retrieval_adapters.py backend/tests/test_app.py -q --basetemp .data/test-tmp/windows-startup-green --tb=short
$startupBackendPath = (Resolve-Path backend).Path
docker run --rm -v "${startupBackendPath}:/workspace/backend:ro" -w /workspace -e PYTHONPATH=/workspace/backend campus-smart-backend:latest python -m pytest /workspace/backend/tests -q --basetemp /tmp/startup-fix-tests -p no:cacheprovider --tb=short
npm --prefix frontend test
npm --prefix frontend run build
git diff --check
~~~

## MySQL3780：0006外键排序规则和部分DDL提交

出现时间：2026-12-17。agent_steps外键创建失败，旧chat_runs为utf8mb4_bin，新表继承了不同的数据库默认排序规则。MySQL非事务DDL已提交tool_calls.step_no和索引，版本仍停在0005。

[0006迁移](../backend/migrations/versions/0006_agent_steps.py)已修复，新表沿用旧表InnoDB/utf8mb4/utf8mb4_bin；检查本迁移已创建对象结构后补齐缺失项，冲突明确拒绝。直接升级、部分DDL重入及升降级在隔离MySQL验证，本机随后升级0006且旧数据计数/原字段哈希一致，见 [实施记录](implementation-planner-react.md)。

其他环境先备份、核对current及实际对象，再用修复版执行Alembic upgrade head。不要stamp、关闭外键检查、删除业务表或改历史迁移。本机已到head，无需再次迁移；新迁移应匹配被引用列类型和排序规则，并考虑非事务DDL中断恢复。
