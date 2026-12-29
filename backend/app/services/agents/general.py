from app.services.agents.answer import answer_events
from app.services.model_recovery import resilient_stream


class GeneralAgent:
    agent_id = 'general_agent'

    def __init__(self, memory, model, settings):
        self.memory, self.model, self.settings = memory, model, settings

    async def stream(self, context, *, task_context=None):
        self.memory.validate_input(context.message, 'chat')
        options = {'prepared':task_context.prepared,'task':task_context.task} if task_context else {}
        messages = await self.memory.build(context.user_id, context.conversation_id, context.message, context.run_id, **options)
        if hasattr(self.memory,'recall_messages'):
            messages=await self.memory.recall_messages(context,self.agent_id,messages,options.get('prepared'))
        source = answer_events(resilient_stream(self.model, messages, self.settings, deadline=context.deadline), self.agent_id, self.settings)
        try:
            async for event in source:
                yield event
        finally:
            await source.aclose()
