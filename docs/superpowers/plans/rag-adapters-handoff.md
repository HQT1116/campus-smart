# RAG adapters handoff

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

> 2026-12-08 阶段 3A 的历史交接，当前实现已补齐来源哈希验证和导入瞬态失败重试；下面“已知限制/后续”仅描述当时，不是当前待办。最新进度见 [ROADMAP](../../ROADMAP.md)，新会话读 [HANDOFF](../../HANDOFF.md)。

Task 2 implementation completed in shared workspace. All parent/peer task message payloads arrive empty in this agent, so this file also provides an on-disk handoff. Additional work can be written into `rag-adapters-followup.md` in this directory.

## Implemented

- `OpenAIEmbedding(settings, http_client=None).embed(texts)` / `close()`. Independent provider settings, no retries, batches, ordered index validation, dimensions, finite nonzero vectors, sanitized errors.
- `ChromaVectorStore(settings, client=None)`: async `upsert`, `query`, `verify`, `delete_version`, `close`; lazy Chroma import; explicit cosine and vectors; collection profile isolation; metadata KB/profile/version filtering; bounded executor.
- `RagService(repository, embedding, vector, settings, counter=None)`: async `retrieve(query, context_budget=None)` returns `items`, `revision`, `status`, `knowledge_base_revision`, `sources`, `context`, `degraded_steps`, `knowledge_base_id`; SQL/hash checks, one revision retry, threshold/deduplication/full-chunk budget.
- `RagService.source(chunk_id)` checks original hash and safe HTTP(S) source URL. `validate_citations(text,sources)` validates all known citation labels.
- Pydantic source/retrieval contracts in `schemas/knowledge.py`.

## Evidence

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests/test_embedding.py backend/tests/test_vector.py backend/tests/test_rag.py -q
# 26 passed; includes real Chroma 1.5.9 with temporary persistence directory.
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests/test_rag_chat.py backend/tests/test_ingestion.py -q
# 31 passed.
```

No real embedding API or business database access. Existing config.py was changed by parent, so adapters follow `embedding_provider=openai_compatible`, `embedding_send_dimensions`, `embedding_configured`.

## Integration notes

- Current knowledge API directly calls repository.chunk; use service.source or equivalent service validation to check original hashes and sanitize source URLs.
- Retry is disabled for embedding, including ingestion. Design permits one retry for transient ingestion errors; no retry currently means conservative behavior, but is a known implementation limitation.
- Errors follow design: `VECTOR_STORE_UNAVAILABLE` for underlying failures, `KNOWLEDGE_INDEX_INCONSISTENT` for corrupt vectors/originals.
- Initial test attempted default python, which lacked httpx; subsequent checks all used project environment at D:/condaenv/campus-smart/python.exe.
