# RAG 3A 独立审查

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

> 历史任务记录（2026-12-08 已完成）。当时的测试数字与待验收项已过期；当前状态以 [RAG 实施记录](../../implementation-rag.md) 和 [ROADMAP](../../ROADMAP.md) 为准。

审查日期：2026-12-08。只读审查了设计、导入/发布、Embedding/Chroma、检索、上下文、聊天事务以及前端事件/来源展示；未访问 `.env`、真实服务或业务数据库，未执行测试。以下不重复已修复的 collection 创建、collection 指纹和来源 Pydantic 校验问题。

## 修复与复验记录（主执行者补充）

本报告保留最初发现，以下问题均已在实现中处理：

- 检索将完整、有界且已核验的候选交给 MemoryService，在实际最终包装预算下选 top_k；新增第六个较短候选仍可选中的回归。
- 供应商普通 4xx 映射为 EMBEDDING_REQUEST_REJECTED，不自动重试；新增 400/404/422 及导入重试分类测试。
- recover 同时返回已失败版本，清理失败后可重复执行；不存在的 collection 删除视为成功，已发布版本不进入清理。
- 来源接口复用正文哈希核验；前端保存 version_status 并提示历史版本。

先补测试确认上述旧行为失败，再修复并复验；最终全量结果：后端 134 passed、2 skipped，前端 11 passed，构建成功。真实依赖与页面验收限制见 `docs/implementation-rag.md`。

## 需要修复的发现

### 1. P2：在最终上下文预算之前截断 top_k，会错误地返回资料不足

- 位置：`backend/app/services/rag.py:100`（达到 `rag_top_k` 后立即退出）以及 `backend/app/services/memory.py:111`（第二次按最终提示词预算选择证据）。
- 检索层使用较短的 `[S1] {title, heading_path, content}` 表达计算预算并最多返回 5 个条目；MemoryService 使用更长的 JSON 证据包装，再加系统提示和完整当前问题，可能跳过这些条目。此时召回第 6～20 位中本来能完整放入的较短候选已经丢失。问题较长或输入预算较小时，可以出现已召回相关短证据却直接返回 `insufficient_evidence`，也可能只用了少量证据而未继续补齐。
- 建议：检索层返回过门槛、已核验及去重的有界候选列表；只在统一的最终提示词组装处按实际证据包装、系统及当前问题成本进行选择，并在此处执行 top_k。保留“跳过放不下的候选后继续尝试短候选”。
- 建议覆盖：前 5 个候选在最终预算下均放不下，第 6 个短候选可以放下时仍应 matched；最终来源数不得超过配置的 top_k。

### 2. P2：普通供应商 4xx 被归为可重试故障，参数和模型错误会重复调用

- 位置：`backend/app/adapters/embedding.py:48` 和 `backend/app/services/ingestion.py:204`。
- APIStatusError 除 401/403、429 以外全部映射为 `EMBEDDING_UNAVAILABLE`；导入会自动重试这个代码。因此供应商返回 400（不支持 dimensions、输入上限、模型参数错误）、404（模型/端点错误）、422 等稳定请求错误均会重复请求，且聊天 error 会把这些故障标成 retryable。设计明确要求认证、参数和维度错误不重试，只对连接超时、429、5xx 有限重试。
- 建议：增加不可重试的 `EMBEDDING_REQUEST_REJECTED`（或等效现有错误），只把 5xx/连接故障映射为 unavailable；同步流内 retryable 白名单和错误表。
- 建议覆盖：400/404/422 单次调用，429/5xx 最多两次，非法成功响应不重试。

### 3. P2：过期版本先标 failed 后不再可由 recover 清理，崩溃产物会永久遗漏

- 位置：`backend/app/services/ingestion.py:182`、`backend/app/repositories/knowledge.py` 的 `recover_expired()`、`backend/app/cli/knowledge.py:44`。
- 每次普通导入先调用 `recover_expired()`，但丢弃返回的版本 ID，既不清理向量也不登记待清理状态。随后 CLI recover 仅查询 staging/indexing 的过期版本；这些记录已变为 failed，recover 永远不会再次返回它们。即使直接运行 recover，若标 failed 的事务成功后进程退出或 delete_version 失败，下一次 recover 也无法重试清理。反复崩溃/失败导入会留下无法由维护命令回收的 Chroma 产物。过滤可阻止它们被学生检索，但恢复路径和本地存储回收不完整。
- 建议：将清理与“过期转 failed”解耦，持久化清理完成状态，或让 recover 可枚举尚未清理的 failed 版本并幂等重试；普通导入不要丢弃待清理版本。删除已不存在的 collection/版本应作为清理成功处理。
- 建议覆盖：先普通导入触发过期标记、再 recover 仍能清理；第一次清理失败，第二次 recover 可以重试且不会碰 ready/retired。

## 次要设计缺口

- `frontend/src/components/KnowledgeSources.vue:9` 丢弃来源接口返回的 `version_status`，展开旧版资料后也不会提示“历史/已退役版本”。设计 §8.3 要求历史引用提示历史状态。目前只显示版本号，学生无法判断其是否已被新资料替代。建议保存正文及版本状态，旧版明确显示历史提示；API TypeScript 中 `KnowledgeChunk.status` 也应与实际 `version_status` 对齐。
- `backend/app/api/knowledge.py:14` 直接调用 repo.chunk，绕过已有 `RagService.source()` 中的正文 content_hash 核验。新回答会核验 SQL 正文，但用户点击历史引用时不会核验当前返回正文与存储哈希是否一致。建议将回源完整性校验移到共享读取服务，接口和检索复用。

## 已检查且未发现新增阻断问题

- 新旧幂等指纹及 chat/knowledge 模式隔离；最终 metadata 与 completed 同一事务；生成前来源快照持久化；禁用/未发布片段在仓储读取中被过滤。
- 前端 malformed retrieval/done 会抛出并进入现有 run 恢复；链接限制 HTTP(S)，来源正文纯文本展示。类型细节校验仍可加强，但未发现可直接执行来源 HTML 的路径。
- 本次 review 不将真实 Embedding、MySQL、Redis 或检索质量验收视为已完成；仍应按实施记录保留联调限制。
