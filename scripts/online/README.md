# 真实在线模型功能验收

显式运行的 HTTP 联调脚本，会读取项目根目录 .env 中的真实 LLM、Embedding 和本地重排配置并产生供应商费用。不会自动纳入 pytest 或 npm test。验收设计与判定见 [设计文档](../../docs/design/online-acceptance.md)，本轮结果见 [实施记录](../../docs/implementation-online.md)。

专业 Agent/auto 的小规模隔离抽样使用独立入口，在根目录运行：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s scripts/online/auto.py
```

此入口只复制 LLM 配置，复用已安装后端依赖，在 .data/specialist-auto-online/<随机目录> 新建 Alembic SQLite，关闭 Redis、使用受控虚构检索证据，真实调用分类/回答/function calling。它不启动 Docker、不修改现有 .env、业务库、Redis、Chroma 或后端进程，不执行确认。每次最多 35 次模型调用，保留脱敏结果及隔离库；失败退出非零。它检验功能状态、引用和零业务结果写入，不替代真实浏览器/检索链路或正式质量测评。最终 9 场景与失败修正见 [auto 实施记录](../../docs/implementation-specialist-agents-auto.md)。以下章节针对原 run.py 全链路脚本。

## 运行条件

- 使用已安装 backend 依赖的 Python；本机为 D:/condaenv/campus-smart/python.exe。
- Docker 可用，能够运行 MySQL 8.4 和 Redis 7 镜像。仅验收数据服务使用容器，后端在宿主机单进程运行。
- .env 中配置有效模型、Embedding、RAG/Agent 开关及本地重排 Python/模型路径，具备可用额度。完整验收需启用改写、BM25、重排及邻块。
- 127.0.0.1 的 13318、16390、18019 端口空闲；端口占用则退出。

在项目根目录执行：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s scripts/online/run.py
# 单独复验真实模型与业务，不导入资料、不调用 Embedding：
& 'D:/condaenv/campus-smart/python.exe' -s scripts/online/run.py --business-only
```

## 范围与副作用

随机 campus-online-* 容器及卷、独立 campus_online_test 数据库、独立 Redis、独立 Chroma 和资料版本目录。通过 Alembic upgrade head 建表并导入 demo/knowledge 的两份虚构资料。模型理解真实自然语言、执行查询/预览；脚本模拟用户的独立明确确认，重复确认复用幂等键。使用两个开发演示身份检查资源隔离。业务数据库、现有 Redis、既有 Chroma 和 .env 不修改。

每个后端进程限制 60 次模型/Embedding/BM25/重排调用，后端重启后重新计数，导入另计两次 Embedding。模型不自动重试；每个请求受现有 Agent/RAG/模型超时控制；命令 180 秒、数据库就绪 150 秒、后端启动 90 秒。server.py 仅是带真实适配器计数的隔离入口，不增加业务 API。不要直接以开发数据库配置启动它。

finally 清理自己创建的容器、卷和后端进程树，保留 .data/online-smoke/<run>/ 诊断产物。脚本被强制终止时可能需要根据报告中的确切 run_id 清理遗留资源；不要清理已有 redis 或其他项目容器。

## 结果判定

- result.json：机械断言、状态、耗时、迁移及清理结果。stream-*.json：公开虚构场景的输入、实际回答、SSE 与增量时间。
- calls-before-restart.json / calls.json：真实调用计数及安全的改写/工具名称摘要；导入次数在 runtime.log。
- query-truth.json、reservation-confirmed.json、bill-confirmed.json：新版脚本保存的合成业务结果，供逐条核对文本；正式私人数据不得用于本脚本。
- passed 仅代表机器断言通过。必须再对照来源与业务事实审阅，内部调用标记、编造字段、把预览说成成功均不能通过。无额外评审模型，也不产生 Recall/MRR 或质量评分。
- 认证、拒绝请求、限流或连接错误停止剩余在线调用并记 blocked。其他失败保留证据，不能通过反复重跑挑选成功结果。

本脚本验证宿主后端的 HTTP/SSE 链路，没有驱动真实浏览器，也没有进行正式认证、付费账单、真实校园预约或并发压力测试。

## 多 Agent M1 的验收边界

M1 代码与自动化已完成，但本轮没有真实供应商多 Agent 抽样，也未新增 multi.py 在线脚本。auto.py 属于单目标阶段，验证多意图拆分的基线；使用时保持 MULTI_AGENT_ENABLED=false，不能将其通过结果当作 Planner/并行的验收。未来多任务真实抽样应单独设计场景与独立数据，核对计划分配、语义依赖拒绝、成功/失败结果及逐项预览确认，并记录实际请求次数。当前证据与启动前迁移 0005 要求见 [多 Agent 实施记录](../../docs/implementation-multi-agent.md)。
