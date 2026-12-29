import re

from app.core.errors import AppError
from app.schemas.agent import RetrievalEvent, TextDelta, CompletedEvent, AgentResult
from app.services.agents.answer import answer_events
from app.services.model_recovery import resilient_stream
from app.services.tool_recovery import retry_read, safe_error, recoverability
from app.services.agent_results import canonical
from app.services.run_budget import current_budget


class KnowledgeAgent:
    agent_id = 'knowledge_agent'

    def __init__(self, memory, rag, model, settings):
        self.memory, self.rag, self.model, self.settings = memory, rag, model, settings

    async def stream(self, context, *, task_context=None):
        if self.rag is None:
            raise AppError('RAG_NOT_CONFIGURED', '校园资料服务尚未配置。', 503)
        self.memory.validate_input(context.message, 'knowledge')
        # Recall is initiated by this role even when public RAG later finds no evidence.
        if hasattr(self.memory,'recall'):
            await self.memory.recall(context,self.agent_id,task_context.prepared if task_context else None)
        options = {'prepared':task_context.prepared,'task':task_context.task} if task_context else {}
        query = task_context.task.request_excerpt if task_context else context.message
        if not task_context and hasattr(self.memory, 'knowledge_query'):
            query = await self.memory.knowledge_query(context.user_id, context.conversation_id, query)
        remote_options = {}
        if getattr(self.rag, 'gateway', None) is not None:
            from app.schemas.tools import ToolContext
            from app.schemas.mcp import GatewayCallContext
            from app.services.run_budget import current_budget
            remote_options['gateway_context'] = GatewayCallContext(ToolContext(user_id=context.user_id,
                conversation_id=context.conversation_id,run_id=context.run_id,
                task_id=task_context.task.task_id if task_context else None), context.deadline,
                budget=current_budget.get(), agent_id='knowledge_agent')
        try:
            if self.settings.rag_rewrite_enabled:
                history = await self.memory.retrieval_history(context.user_id, context.conversation_id,
                    **({'prepared':task_context.prepared} if task_context else {}))
                retrieval_operation = lambda: self.rag.retrieve(query, history=history, **remote_options)
                if remote_options:
                    retrieval = await retrieval_operation()
                else:
                    retrieval = await self._retry_local_retrieval(context, query, retrieval_operation)
            else:
                retrieval_operation = lambda: self.rag.retrieve(query, **remote_options)
                if remote_options:
                    retrieval = await retrieval_operation()
                else:
                    retrieval = await self._retry_local_retrieval(context, query, retrieval_operation)
        except AppError as exc:
            if recoverability(exc.code) not in ('retryable_read', 'invalid_input', 'non_retryable'):
                raise
            error = safe_error(exc)
            yield RetrievalEvent(status='no_evidence', knowledge_base_revision=0, sources=[],
                degraded_steps=['dense_unavailable'], needs_clarification=False)
            yield TextDelta(content=f"校园资料暂时无法检索（{error['message']}），请稍后重试。")
            yield CompletedEvent(result=AgentResult(agent_id=self.agent_id, answer_status='insufficient_evidence'))
            return
        if hasattr(retrieval, 'model_dump'):
            retrieval = retrieval.model_dump()
        if retrieval.get('reading_scope'): options['reading_scope'] = retrieval['reading_scope']
        messages, sources = await self.memory.build_knowledge(context.user_id, context.conversation_id,
            context.message, context.run_id, retrieval['items'], **options)
        if messages and hasattr(self.memory,'refresh_recall_messages'):
            messages=await self.memory.refresh_recall_messages(context,self.agent_id,messages)
        yield RetrievalEvent(status='matched' if sources else 'no_evidence',
            knowledge_base_revision=retrieval['revision'], sources=sources,
            degraded_steps=retrieval.get('degraded_steps', []), needs_clarification=retrieval.get('needs_clarification', False))
        if not sources:
            clarify = retrieval.get('needs_clarification', False)
            yield TextDelta(content='请补充具体的场所、事项或时间，以便我检索对应的校园资料。' if clarify else
                            '现有校园资料不足以回答这个问题，请补充具体信息或查阅学校官方资料。')
            yield CompletedEvent(result=AgentResult(agent_id=self.agent_id,
                answer_status='needs_clarification' if clarify else 'insufficient_evidence'))
            return

        def finalize(text):
            cited = list(dict.fromkeys(re.findall(r'\[(S[0-9]+)\]', text)))
            valid = {s['source_id'] for s in sources}
            if not cited or not set(cited) <= valid:
                raise AppError('RAG_CITATION_INVALID', '回答来源未通过校验，请核对参考资料后重新提问。', 503)
            return {'cited_source_ids':cited}

        source = answer_events(resilient_stream(self.model, messages, self.settings, deadline=context.deadline), self.agent_id, self.settings, finalize=finalize)
        try:
            async for event in source:
                yield event
        finally:
            await source.aclose()

    async def _retry_local_retrieval(self, context, query, operation):
        budget = current_budget.get()
        read_key = canonical([context.user_id, context.conversation_id, 'retrieve', query]) if budget is not None else None
        if read_key is not None:
            await budget.reserve_read(read_key)
        async def reserve_physical_retry():
            if read_key is not None:
                await budget.reserve_read(read_key)
        result, _ = await retry_read(operation, deadline=context.deadline,
            max_attempts=getattr(self.settings, 'tool_retry_max_attempts', 3),
            backoff_seconds=getattr(self.settings, 'tool_retry_backoff_seconds', .5),
            before_retry=reserve_physical_retry if read_key is not None else None)
        if read_key is not None:
            await budget.finish_read(read_key, True)
        return result
