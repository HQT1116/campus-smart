import re

from app.core.errors import AppError
from app.schemas.agent import RetrievalEvent, TextDelta, CompletedEvent, AgentResult
from app.services.agents.answer import answer_events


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
        remote_options = {}
        if hasattr(self.rag, 'gateway'):
            from app.schemas.tools import ToolContext
            from app.schemas.mcp import GatewayCallContext
            from app.services.run_budget import current_budget
            remote_options['gateway_context'] = GatewayCallContext(ToolContext(user_id=context.user_id,
                conversation_id=context.conversation_id,run_id=context.run_id,
                task_id=task_context.task.task_id if task_context else None), context.deadline,
                budget=current_budget.get(), agent_id='knowledge_agent')
        if self.settings.rag_rewrite_enabled:
            history = await self.memory.retrieval_history(context.user_id, context.conversation_id,
                **({'prepared':task_context.prepared} if task_context else {}))
            retrieval = await self.rag.retrieve(query, history=history, **remote_options)
        else:
            retrieval = await self.rag.retrieve(query, **remote_options)
        if hasattr(retrieval, 'model_dump'):
            retrieval = retrieval.model_dump()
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

        source = answer_events(self.model.stream(messages), self.agent_id, self.settings, finalize=finalize)
        try:
            async for event in source:
                yield event
        finally:
            await source.aclose()
