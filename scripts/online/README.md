# 真实在线功能验收脚本

这些脚本只在显式运行时读取项目根 .env 的真实模型配置，会产生供应商费用；不纳入pytest/npm test。历史结果与限制见 [验证记录](../../docs/implementation.md)，配置/启动见 [运行手册](../../docs/deployment.md)。

## 两个入口

| 入口 | 真实依赖与隔离 | 用途 |
| --- | --- | --- |
| run.py | 宿主单进程后端，随机MySQL/Redis容器、独立Chroma和版本目录 | 原聊天/RAG/业务HTTP/SSE全链路 |
| auto.py | 只复制LLM配置，新Alembic SQLite、受控虚构检索证据、Redis关闭 | 单目标分类/回答/function calling的小规模抽样 |

根目录运行，Python使用已安装backend依赖的环境：

~~~powershell
& 'D:/condaenv/campus-smart/python.exe' -s scripts/online/run.py
& 'D:/condaenv/campus-smart/python.exe' -s scripts/online/run.py --business-only
& 'D:/condaenv/campus-smart/python.exe' -s scripts/online/auto.py
~~~

三条是不同验收选择，不必全部执行。business-only不导入资料/不调用Embedding；auto.py不执行确认，不替代真实检索。auto.py属于单目标阶段，MULTI_AGENT_ENABLED保持false，不能把其结果当Planner并行验收；没有multi.py完整在线入口。

## 条件、副作用与上限

run.py需要Docker可用且MySQL8.4/Redis7镜像可达，13318/16390/18019空闲；端口占用退出。完整RAG需有效LLM/Embedding、本地重排解释器/权重以及改写、BM25、重排/邻片配置。程序创建campus-online-*随机项目、campus_online_test库、独立Redis/Chroma，导入两份虚构demo资料。脚本模拟用户独立明确确认，重复确认复用同key；不接真实支付/校园业务。

auto.py在.data/specialist-auto-online/<随机目录>建立隔离库，最多35次模型调用；run.py每后端进程限制60次模型/Embedding/BM25/重排适配调用，重启后计数重置、导入另计。上游SDK默认重试关闭，但当前共享运行时已有有限模型/工具恢复，物理调用可能增加并消耗计数；不要沿用旧“所有模型不自动重试”的结论。命令/数据就绪/后端启动上限分别180/150/90秒，仍受应用阶段和总deadline约束。

脚本不改开发SQL、既有Redis、Chroma或.env；server.py是隔离计数入口，不是新的业务API，不以业务数据库配置直接启动。finally只清理本次资源/进程树；强制终止后按报告的确切项目/run定位遗留，不清理其他项目或已有Redis。auto.py保留隔离库和脱敏结果，不自动删除既有目录。

## 结果判定

.data/online-smoke/<run>/保留result.json、stream-*.json、calls*.json、runtime.log及合成业务核对文件；auto.py保留独立结果。passed只是机械断言，还要对照来源、预览/结果和实际文字，检查编造字段、内部标记、预览冒充成功及摘要超范围。不要将测试问题换成私人数据后公开完整流记录。

认证/拒绝/限流/连接故障会记录blocked并停止剩余在线调用，其他失败保留证据；不能反复重跑挑选成功轮次。调用计数不是全平台计费总账，响应耗时不是P95。脚本没有浏览器驱动、正式认证、质量评分或真实支付；没有覆盖后续全部MCP/v5/Planner能力。新能力验收需单独固定场景、依赖、原始失败和费用边界。
