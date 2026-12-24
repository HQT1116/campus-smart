# 记忆阶段收尾与MCP交接核查

> **历史快照说明（2026-12-21 MCP 开发授权前）**：本文记录的是记忆阶段收尾时的核查结果。文中“只有应用内工具/服务”“未实现 MCP 客户端/服务端”等结论只对该时点成立，随后已被四领域 MCP Server、平台内 ToolGateway 和 academic Agent 的增量实现取代。当前实现、计划和验证以 [MCP 实施记录](implementation-mcp.md)、[交接文档](HANDOFF.md) 和 [总开发计划](superpowers/plans/2026-12-21-mcp-tools.md) 为准。

同日后续变更：用户另要求五次成功摘要提取一次开放类别画像，现已按 [画像设计](design/profile-memory-cadence.md) 实现，新增0008迁移。下方“白名单/0007/711项”记录较早收尾时状态，不代表后续画像实现；当前源码/验证与运行边界见 [实施记录](implementation-three-level-memory.md)。

日期：2026-12-21。用户要求当前记忆保持现状，核对文档与实现、收尾交接，并在新会话做MCP工具。本轮只修改文档，不新增记忆或MCP行为，不修改真实.env/现有数据库/索引或运行进程。

## 结论与完成范围

三级记忆及统一retrieve_memory在已约定功能范围内已实现；当前技术契约已按代码同步，旧接口与历史运行快照注明兼容/阶段范围。功能完成不代表通用检索质量、规模性能、真实模型或浏览器全链路全部验收。用户已选择接受现有能力并暂缓改进，限制不作为MCP开发前置任务。

## 对照依据

| 契约/行为 | 实现及验证依据 | 核查结果 |
| --- | --- | --- |
| completed单消息达到15，严格最早5条 | services/memory_policy.py、repositories/memory.py、services/memory_compaction.py、test_memory_compaction.py | LLM提取→staged→索引核验→SQL提交才推进边界；SQL原文保留；失败/积压可暂超阈值，每请求最多一批 |
| 工作快照/缓存/路由 | services/memory.py、repositories/chat.py、adapters/memory.py、services/intent.py、test_working_memory_v2.py | three_level_v1只有未归档原文，无旧摘要；路由不自动搜索长期；快照不携带长期正文 |
| 自动偏好可空且去重 | services/memory_preferences.py、repositories/memory.py、adapters/memory_extraction.py、test_memory_policy.py/test_memory_compaction.py | 支持白名单偏好；同规范化值不新建版本/向量，manual/explicit/inferred及来源时间冲突规则，不询问自动学习 |
| 统一模型参数 | schemas/memory_retrieval.py、test_memory_retrieval.py | 五mode、三targets、改写/关键词/时间/角色/范围/limit/投影/cursor；严格类型、拒绝未知身份和无效组合 |
| SQL/向量/混合范围 | repositories/memory_retrieval.py、services/memory_retrieval.py、adapters/private_memory.py | SQL按本人completed原文精确分页；向量仅摘要/偏好及来源展开；12向量候选、关键词最多100候选、RRF k=60；不称原文全库语义检索 |
| 部分结果/覆盖/游标 | 同上及services/run_budget.py | 精确total与候选数区分；游标绑定主体/父run/消费者/参数/快照，仅运行内；省略正文/截断/候选范围有提示；交付前SQL复核 |
| Recall与专业ReAct | schemas/memory.py、adapters/memory_recall.py、schemas/agent_runtime.py、adapters/agent_runtime.py、services/memory_search.py/react_runtime.py | 新Schema展示统一检索和来源读取，旧动作兼容解析；Recall按消费者余额展示，ReAct依步骤/能力展示并服务端拒绝超额，最后一步finish |
| 配额/配置/默认值 | core/config.py、.env.example、docker-compose.yml、services/run_budget.py | 新检索4/消费者、8/父run、8000完整JSON UTF-8估算字节、5秒，默认输出768；旧SEARCH/HISTORY额度不控制新入口 |
| 管理API/安全活动/UI | api/memories.py、services/memory_management.py、frontend/src/services/memory.ts、MemoryPanel.vue/MemoryActivity.vue | 本人列表/详情、更正/删除带版本和幂等；retrieve安全活动显示“检索记忆”，固定activity_id等允许，查询条件/正文/来源ID/游标不投影 |
| 迁移/依赖（当时） | migrations/versions/0007_three_level_memory.py、现有requirements与main.py | 统一检索无新DDL/依赖；此历史核查时源码和开发库均按 0007 记录，后续画像增量已新增 0008_profile_memory，当前状态见实施记录 |
| MCP当前状态（当时） | services/tools.py、schemas/tools.py、services/react_runtime.py、现有adapters/requirements | 截至本历史核查时只有应用内工具/服务；后续四领域 MCP、工具发现/传输和 academic Agent 已实现，当前状态见本文开头链接 |

## 修正文档不一致

- 三级记忆架构图、7.1–7.4、活动枚举和公开步骤映射仍沿用旧search/query_history及旧配额：改为当前retrieve与来源读取，保留明确标注的兼容协议，不通过更改代码迎合旧文档。
- 统一设计对SSE禁止“ID”的表述过宽：准确列为记忆/来源ID不公开，固定activity_id/consumer_id等安全字段保留。补充逐消息语义索引、候选后过滤、SQL字面匹配、长消息无续读、运行内游标和性能/质量未验边界。
- 原始开发/回查计划的0006、触发值5、5次决策等是旧阶段事实：在开头明确后续0007/15/5/统一协议及历史范围，不把旧记录当当前操作指令。
- 历史实施入口仍写“下一步三级记忆”，README迁移时态与交接开场也过时：入口改指当前HANDOFF/ROADMAP和下一模块MCP，迁移与配置核查注明时间；保留原阶段结果。
- ROADMAP/PRD/文档索引及HANDOFF明确当时范围收尾、质量优化暂缓；当时MCP尚未开始。随后四领域 MCP 已实现，准备计划保留为历史背景，当前入口改为总计划和实施记录。

## 复验与已知限制

本轮重新执行全量测试/构建、Compose配置、源码迁移head、配置默认值对照及文档链接/diff检查，结果如下，亦记录于 [记忆实施记录](implementation-three-level-memory.md#2026-12-21-阶段收尾与mcp交接)：

- 后端711 passed、8 skipped、12 warnings，207.29秒。8项跳过为独立TEST_MYSQL_URL/TEST_REDIS_URL/TEST_MYSQL_MIGRATION_URL未配置（7）和Windows符号链接权限（1）；警告为Embedding负面测试Pydantic提示（1）及Chroma旧配置弃用提示（11）。
- 前端npm test 50 passed；npm run build的vue-tsc和Vite构建通过（Vite 6.03秒），保留既有超过500kB的chunk提示。
- docker compose config -q通过；历史阶段的 alembic heads 输出 0007_three_level_memory；后续画像增量已将源码 head 更新为 0008_profile_memory。
- 静态对照Settings/.env.example/Compose的7个记忆默认值一致（15/5、统一检索4/8/8000/5、召回输出768）。没有读取或输出真实.env/完整Compose配置。
- 当前36份已修改/新增Markdown本地链接目标全部存在；git diff --check通过。链接检查不验证网络地址或全部渲染锚点，历史正文按时间保留。

以下为本轮验证命令，不涉及现有库迁移或真实供应商调用：

~~~powershell
$env:PYTHONUTF8='1'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/handoff-final-20261221
# frontend目录分别执行
npm test
npm run build
# 仓库根
docker compose config -q
git -c core.safecrlf=false diff --check
# backend目录，仅查看源码head
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic heads
~~~

测试替身证明功能与数据流，不证明真实模型选参、时间理解、语义/归纳质量；独立MySQL/Redis集成未配置项与Windows符号链接跳过须单列。浏览器、交付新镜像、质量与规模性能验收未新增。已知检索限制完整列于 [统一设计](design/unified-memory-retrieval.md#已知限制与暂缓改进)，不承诺无限长会话全量覆盖。
