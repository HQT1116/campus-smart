# 技术文档目录

现行文档按“需求→契约→运行→证据”组织。同一功能只在所属设计中定义规则，README/PRD/运行手册引用它，不再叠加按日期追加的多套说明。`智能客服.md` 是未修改的原始设想，实际实现以本目录现行文档和代码为准。

## 阅读路径

- 首次运行：[项目 README](../README.md) → [运行手册](deployment.md) → [故障排查](troubleshooting.md)。
- 了解产品：[PRD](PRD.md) → [开发进度](ROADMAP.md)。
- 开发接口：[API 与领域模型](design/api-and-domain-model.md) → 对应模块设计 → [验证记录](implementation.md)。
- 接手工作区：[交接](HANDOFF.md) → 当前模块设计 → 尚未通过的测试/验收边界。

## 模块索引

| 文档 | 唯一负责的内容 | 主要代码入口（backend/app 下） |
| --- | --- | --- |
| [API 与模型](design/api-and-domain-model.md) | HTTP、身份、错误、表与迁移总表 | api/、schemas/、models/、migrations（backend 下） |
| [聊天与上下文](design/chat-and-memory.md) | ChatRun、SSE、幂等、缓存、工作输入和恢复 | services/chat.py、repositories/chat.py、adapters/llm.py |
| [意图路由](design/intent-routing.md) | 并行融合、上下文焦点、目录和降级 | services/intent*.py、adapters/intent.py |
| [Agent 执行](design/agent-orchestration.md) | 单目标、白名单、工具循环、错误恢复 | services/agent.py、agents/、tool_gateway.py、tool_recovery.py |
| [多 Agent 编排](design/planner-react-orchestration.md) | M1、M2a、任务/报告、跨批绑定、预算与版本 | services/orchestration.py、planner_loop*.py、react_runtime*.py |
| [长期记忆](design/three-level-memory.md) | 工作归档、情景/画像、统一私人检索、管理与来源 | services/memory.py、memory_retrieval.py、memory_search.py |
| [公共知识库](design/rag.md) | 导入、结构切片、版本、检索、补读和来源 | services/ingestion.py、document_chunking.py、rag.py、knowledge_reading.py |
| [MCP 工具](design/mcp-tools.md) | 领域服务、Schema、票据、并发、管理代理与审计 | bootstrap/mcp.py、mcp_servers/、adapters/mcp_client.py |
| [学术 Agent](design/academic-agent.md) | arXiv 元数据、摘要、论文证据和 v5 | adapters/arxiv.py、services/academic*.py |
| [场馆与账单](design/venue-and-billing-tools.md) | 槽位、预览、确认、事务和幂等 | services/business.py、repositories/business.py |
| [前端工作台](design/frontend-workbench.md) | 自动入口、Markdown、面板、SSE 解码和 GET 恢复 | frontend/src/views、stores、services、components |

入口文件名是定位提示，实际拆分按源码目录查阅；外部库完整 API 不是本文档职责。

## 运行与证据

[运行手册](deployment.md) 是安装、配置、进程、迁移、导入、维护、容器及备份的统一入口；[验证记录](implementation.md) 记录历史实测和本次复验，严格区分替身测试、真实依赖、真实模型、容器和浏览器。脚本的运行特性保留在 [在线验收](../scripts/online/README.md) 与 [隔离交付](../scripts/delivery/README.md)，不复制模块设计。

[文档整理报告](documentation-audit.md) 记录本次范围、压缩口径、一致性修正和验证。总量不包含 AGENTS.md、原始设想、依赖清单及 demo 资料；这些不是清理目标。

## 合并后的去向

| 原文档组 | 现在查阅 |
| --- | --- |
| 13份 implementation-* | implementation.md；操作命令迁到 deployment.md |
| specialist-agents-and-auto-chat | agent-orchestration.md |
| multi-agent-orchestration | planner-react-orchestration.md 的 M1 协议 |
| profile-memory-cadence、unified-memory-retrieval、两份记忆审计 | three-level-memory.md；遗留问题放 ROADMAP/implementation |
| conversation-reliability-and-reading | intent、agent、planner、rag 对应模块，故障处理在 troubleshooting |
| delivery、online-acceptance、MCP review | deployment、implementation 和对应模块设计 |
| superpowers/plans 的已执行计划与临时评审 | 有效契约合入模块；完成证据合入 implementation，重复步骤删除 |

旧文件不保留空壳副本，以免再次形成两份现行规范。文档内相对链接随本次合并迁移；外部书签需按上表定位。
