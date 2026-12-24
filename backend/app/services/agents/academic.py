import asyncio
from app.schemas.agent_v5 import TextDelta,ToolEvent,CompletedEvent,AgentResult
from app.schemas.academic_runtime import AcademicEvent


class AcademicAgent:
    agent_id='academic_agent'

    def __init__(self,runtime): self.runtime=runtime

    async def stream(self,context,*,task_context=None):
        queue=asyncio.Queue(maxsize=16)
        async def emit(kind,payload): await queue.put(ToolEvent(kind=kind,activity=payload))
        async def produce():
            try:
                result=await self.runtime.run(context,emit,task=task_context.task if task_context else None,
                    quota=task_context.tool_quota if task_context else None,prepared=task_context.prepared if task_context else None)
                await queue.put(result)
            except asyncio.CancelledError: raise
            except Exception as exc: await queue.put(exc)
        worker=asyncio.create_task(produce())
        try:
            while True:
                value=await queue.get()
                if isinstance(value,BaseException): raise value
                if isinstance(value,ToolEvent): yield value;continue
                yield AcademicEvent(academic=value.academic)
                yield TextDelta(content=value.answer)
                yield CompletedEvent(result=AgentResult(agent_id=self.agent_id,answer_status=value.answer_status,
                    cited_source_ids=value.academic.cited_source_ids))
                break
        finally:
            worker.cancel()
            await asyncio.gather(worker,return_exceptions=True)
