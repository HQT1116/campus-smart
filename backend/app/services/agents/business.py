import asyncio
import contextlib
import re

from app.core.errors import AppError
from app.schemas.agent import ToolEvent, TextDelta, CompletedEvent, AgentResult
from app.services.agents.answer import answer_events


class BusinessAgent:
    def __init__(self, agent_id, memory, agent, settings):
        self.agent_id, self.memory, self.agent, self.settings = agent_id, memory, agent, settings

    async def stream(self, context, *, task_context=None):
        if not self.settings.agent_enabled or self.agent is None:
            raise AppError('AGENT_NOT_CONFIGURED', '校园服务查询尚未启用。', 503)
        self.memory.validate_input(context.message, 'tools')
        if re.fullmatch(r'(?:确认(?:预约|创建账单|账单)?|confirm)[。.!！?？]*', context.message.strip(), flags=re.IGNORECASE):
            yield TextDelta(content='聊天文字不能确认业务。请核对界面中的模拟业务预览，再点击确认按钮；如果没有待确认预览，请先补充业务信息生成预览。')
            yield CompletedEvent(result=AgentResult(agent_id=self.agent_id,answer_status='answered'))
            return
        options = {'prepared':task_context.prepared,'task':task_context.task} if task_context else {}
        messages = await self.memory.build(context.user_id, context.conversation_id, context.message, context.run_id, tools=True, **options)
        if hasattr(self.memory,'recall_messages'):
            messages=await self.memory.recall_messages(context,self.agent_id,messages,options.get('prepared'))
        queue, results = asyncio.Queue(maxsize=32), []

        async def emit(kind, payload):
            await queue.put(ToolEvent(kind=kind, activity=payload))

        def finalize(text):
            latest = results[-1] if results else None
            if latest and latest['status'] == 'pending_confirmation':
                return {'answer_status':'pending_confirmation', 'preview_ids':[latest['preview_id']]}
            if latest and latest['status'] == 'needs_clarification':
                return {'answer_status':'needs_clarification'}
            return {}

        async def produce():
            source = None
            try:
                source = answer_events(self.agent.stream(context.user_id, context.ids(), messages, emit, results=results,
                    **({'task_context':task_context} if task_context else {})),
                                       self.agent_id, self.settings, finalize=finalize)
                async for event in source:
                    await queue.put(event)
            except Exception as exc:
                await queue.put(exc)
            finally:
                if source is not None:
                    await source.aclose()

        task = asyncio.create_task(produce())
        try:
            while True:
                event = await queue.get()
                if isinstance(event, Exception):
                    raise event
                yield event
                if event.kind == 'completed':
                    await task
                    return
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
