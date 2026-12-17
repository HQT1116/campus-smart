# RAG 3A review

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

> 历史任务说明（已完成）。以下是一次性审查任务指令，不是当前待办；实现状态见 [RAG 实施记录](../../implementation-rag.md)。

Read docs/design/rag.md and current backend RAG/chat additions plus frontend API/store/source component. No Git repository. Read-only review, do not change implementation. Focus critical/important correctness gaps: Chroma query must not create missing collection, fingerprint validation, import lease/publish, mode idempotency, context budget, metadata and done transaction, frontend malformed events and recovery. Report to docs/superpowers/plans/rag-review-report.md so parent can read even if tool messages empty. Do not run paid services or inspect .env. Tests already use temp SQL/Chroma, real Embedding not configured. Parent presently fixing missing collection query and source schema validation. Find other concrete bugs with file/line and proposed fix. No subagents.
