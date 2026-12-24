import asyncio
from time import monotonic

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import AppError
from app.schemas.agent import AGENT_EVENT, AGENT_TOOLS


def invalid():
    return AppError('AGENT_RESPONSE_INVALID', '服务助手返回的结果格式无效。', 503)


class AgentExecutor:
    def __init__(self, registry, repo):
        self.registry, self.repo = registry, repo

    async def stream(self, context, agent_id, *, task_context=None):
        event_adapter=AGENT_EVENT
        allowed_tools=AGENT_TOOLS
        if agent_id=='academic_agent':
            from app.schemas.agent_v5 import AGENT_EVENT as event_adapter,AGENT_TOOLS as allowed_tools
        if task_context and task_context.task.agent_id!=agent_id:
            raise invalid()
        agent = self.registry.get(agent_id)
        await self.repo.assert_live(context.user_id, context.conversation_id, context.run_id)
        source = agent.stream(context,task_context=task_context) if task_context else agent.stream(context)
        completed, text, retrieval, tools = False, '', None, {}
        academic=None
        try:
            while True:
                remaining = context.deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                try:
                    raw = await asyncio.wait_for(anext(source), remaining)
                except StopAsyncIteration:
                    break
                try:
                    event = event_adapter.validate_python(raw.model_dump() if hasattr(raw, 'model_dump') else raw)
                except (ValidationError, ValueError, TypeError):
                    raise invalid() from None
                if completed:
                    raise invalid()
                if event.kind == 'text_delta':
                    text += event.content
                    if task_context and len(text.encode('utf-8'))>16384:
                        raise AppError('TASK_RESULT_LIMIT','本事项回答超过容量，请缩小范围后重试。',503)
                elif event.kind == 'retrieval_result':
                    if agent_id != 'knowledge_agent' or retrieval is not None or text:
                        raise invalid()
                    retrieval = event
                elif event.kind=='academic_result':
                    if agent_id!='academic_agent' or academic is not None or text: raise invalid()
                    academic=event.academic
                elif event.kind in ('tool_start','tool_result'):
                    activity = event.activity
                    if activity.task_id != (task_context.task.task_id if task_context else None):
                        raise invalid()
                    # Blocked unknown calls are legitimate failure audit events, never capabilities.
                    if agent_id not in ('venue_agent','billing_agent','academic_agent'):
                        raise invalid()
                    key = activity.tool_call_id
                    if event.kind == 'tool_start':
                        if key in tools or activity.status != 'running':
                            raise invalid()
                        tools[key] = activity
                    elif key not in tools or tools[key].tool_name != activity.tool_name or tools[key].status != 'running' or activity.status == 'running':
                        raise invalid()
                    else:
                        tools[key] = activity
                        if activity.status == 'succeeded' and activity.tool_name not in allowed_tools[agent_id]:
                            raise invalid()
                else:
                    result = event.result
                    if result.agent_id != agent_id or not text.strip() or any(t.status == 'running' for t in tools.values()):
                        raise invalid()
                    if agent_id == 'knowledge_agent':
                        if retrieval is None:
                            raise invalid()
                        valid = {s.source_id for s in retrieval.sources}
                        if not set(result.cited_source_ids) <= valid or (result.answer_status == 'answered' and not result.cited_source_ids):
                            raise invalid()
                    if agent_id=='academic_agent':
                        if academic is None or not set(result.cited_source_ids)<={s.source_id for s in academic.sources}: raise invalid()
                        if result.answer_status=='answered' and not result.cited_source_ids: raise invalid()
                    if result.preview_ids:
                        await self.repo.validate_agent_previews(context.user_id, context.conversation_id,
                            context.run_id, agent_id, result.preview_ids, list(tools),
                            **({'task_id':task_context.task.task_id} if task_context else {}))
                    completed = True
                yield event
            if not completed:
                raise invalid()
        except (AppError, asyncio.CancelledError, TimeoutError, SQLAlchemyError):
            raise
        except Exception:
            raise AppError('AGENT_UNAVAILABLE', '服务助手暂时不可用。', 503) from None
        finally:
            if hasattr(source, 'aclose'):
                await source.aclose()


class SingleAgentDispatcher:
    def __init__(self,registry,repo):
        self.registry,self.repo=registry,repo
        self.executor=AgentExecutor(registry,repo)

    async def stream(self,context,route):
        if route.route_type!='single_agent' or len(route.target_agents)!=1:
            raise AppError('AGENT_DISPATCH_INVALID','本轮只能处理一个事项。',400)
        source=self.executor.stream(context,route.target_agents[0])
        try:
            async for event in source: yield event
        finally:
            await source.aclose()
