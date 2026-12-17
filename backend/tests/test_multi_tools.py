import pytest
from app.core.errors import AppError
from app.schemas.tools import ToolRequest,ToolContext
from app.schemas.agent import RoutingSummary
from app.schemas.orchestration import MultiAgentMessageMetadata
from test_tools import tools
from test_planner import route


async def test_task_audit_requires_membership_and_propagates_task_identity(tools):
    executor,context,emit,events,adapter,audit,repo=tools
    scoped=ToolContext(**context.model_dump(exclude={'task_id'}),task_id='t1')
    with pytest.raises(AppError) as error:
        await executor.execute(scoped,ToolRequest(id='x',name='list_bills',arguments={}),emit)
    assert error.value.code=='TOOL_TASK_INVALID'
    metadata=MultiAgentMessageMetadata(routing=RoutingSummary.from_route(route())).model_dump()
    metadata['orchestration'].update(planning_status='completed',plan_decision='execute',plan_reason_code='independent_tasks',
        aggregate_status='running',tasks=[dict(task_id=f't{i}',ordinal=i,intent=k,agent_id=k+'_agent',status='running')
            for i,k in enumerate(('venue','billing'),1)])
    metadata['usage_breakdown']['tasks']=[{'task_id':'t1','usage':None},{'task_id':'t2','usage':None}]
    await repo.save_metadata(context.user_id,context.conversation_id,context.run_id,metadata)
    scoped=scoped.model_copy(update={'task_id':'t2'})
    await executor.execute(scoped,ToolRequest(id='ok',name='list_bills',arguments={}),emit)
    rows=(await audit.list_for_runs(context.user_id,context.conversation_id,[context.run_id]))[context.run_id]
    assert rows[0]['task_id']=='t2' and rows[0]['status']=='succeeded'


async def test_audit_failure_stops_before_actual_tool_and_is_parent_fatal(tools):
    executor,context,emit,events,adapter,audit,repo=tools
    async def failure(*args,**kwargs): raise RuntimeError('audit unavailable')
    audit.start=failure
    adapter.list_bills=lambda *args:pytest.fail('business must not run without audit')
    with pytest.raises(AppError) as error:
        await executor.execute(context,ToolRequest(id='x',name='list_bills',arguments={}),emit)
    assert error.value.code=='TOOL_AUDIT_UNAVAILABLE'
