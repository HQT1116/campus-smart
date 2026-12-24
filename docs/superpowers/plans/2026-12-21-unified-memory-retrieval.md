# 统一记忆检索工具实施计划

> 按superpowers:executing-plans串行实施。用户明确禁止主动委派，不使用子Agent。已有授权覆盖设计选择、文档更新与实现；不创建提交、不修改现有环境。

**Goal:** 模型通过统一retrieve_memory选择语义/关键词/时间/混合/顺序浏览，自行生成有类型参数，得到有界、可分页且覆盖语义明确的私人记忆结果。

**Architecture:** [统一检索设计](../../design/unified-memory-retrieval.md)。独立schemas/memory_retrieval.py、repositories/memory_retrieval.py、services/memory_retrieval.py；复用SQL事实、私人向量/Embedding与运行预算。无新依赖/迁移。

**Tech Stack:** Python/FastAPI/Pydantic、SQLAlchemy、现有Chroma适配器、Vue/TypeScript。

状态：2026-12-21已完成。最终后端711 passed/8 skipped，前端50 passed及生产构建通过，Compose配置/diff/15份文档本地链接检查通过。详细命令、失败修复和未验范围见 [实施记录](../../implementation-three-level-memory.md#2026-12-21-统一记忆检索工具)。未执行现有数据库迁移、重启、真实供应商调用或提交。

用户随后决定保持当前实现并结束记忆阶段；四领域 MCP 已在后续增量实现，当前入口见 [MCP实施记录](../../implementation-mcp.md) 和 [总计划](2026-12-21-mcp-tools.md)。通用检索质量/性能改进属于已知限制，未在本计划追加实现任务；收尾对照见 [核查记录](../../audit-memory-handoff-2026-12-21.md)，下一步见 [MCP准备计划](2026-12-21-mcp-tools-next-session.md)。

## 任务1：契约与SQL条件检索

- [x] 先更新三级记忆/PRD指向新契约；新增test_memory_retrieval.py失败测试，覆盖参数拒绝、时间点、关键词/时间/list及投影，先运行确认失败。
- [x] 实现类型、归属过滤与精确SQL分页；复用UTC/字面匹配习惯，不依赖向量API。
- [x] 运行对应测试，包括跨用户与外部SQL失败；修正后继续。

## 任务2：统一服务与混合召回

- [x] 失败测试覆盖semantic/hybrid、改写选择、RRF去重、episodic来源、time/scope/role硬约束、无向量关键词降级。
- [x] 实现有界候选、投影/字节预算、游标/配额/成功审计及交付前SQL复核；不重调Embedding翻页。
- [x] 验证超量提示、精确/候选计数区别、截断、删除/修改及权限先于依赖。

## 任务3：模型与用户链路

- [x] 失败测试覆盖Recall/ReAct统一动作，模型生成参数、长会话问题列表、SSE/GET无正文，前端新活动解码/显示。
- [x] 接入schemas/memory.py、agent_runtime.py、memory_search.py、memory_recall.py、react_runtime.py及提示词；旧协议仅解析兼容。
- [x] 更新Settings、.env.example/Compose、前端活动。定向测试验证小窗口保留最新读取及分页元数据。

## 任务4：全量验收与交接

- [x] 完整pytest backend/tests（临时SQLite在C盘）、npm test、npm run build；Compose config -q、git diff --check。
- [x] 更新技术方案/接口/聊天/前端/交接及实施记录，写入实际结果、限制和无需迁移/未重启说明。只报告真正跑过的验证。
