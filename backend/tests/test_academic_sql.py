"""v5 SQL authorization and crash recovery use persisted task ownership."""
from copy import deepcopy
from time import monotonic
import pytest
from app.core.errors import AppError
from app.schemas.agent import AgentContext
from app.schemas.tools import RuntimeToolContext
from app.models.agent_steps import AgentStep
from test_tools import tools


def state():
    from app.schemas.agent_v5 import RoutingSummary
    from app.schemas.planner_loop_v5 import PlannerLoopMetadata,GoalSnapshot,GoalAssessment,RoundSnapshot,TaskSnapshotV4
    from app.schemas.agent_runtime_v5 import TaskAssignment
    from app.schemas.chat_metadata_v5 import wrap_loop
    route=RoutingSummary(route_type='multi_agent',intents=['billing','academic'],target_agents=['billing_agent','academic_agent'],
        reason_code='multiple_intents',source='llm',elapsed_ms=0,context_version=0)
    tasks=[TaskSnapshotV4(assignment=TaskAssignment(task_id=f't{i}',ordinal=i,round_no=1,goal_ids=[f'g{i}'],
        agent_id=agent,purpose=purpose,objective='查询',request_excerpt='查询',search_query='retrieval' if i==2 else None),status='running')
        for i,(agent,purpose) in enumerate([('billing_agent','query_bills'),('academic_agent','research_papers')],1)]
    loop=PlannerLoopMetadata(routing=route,goals=[GoalSnapshot(goal_id=f'g{i}',intent=intent,
        assessment=GoalAssessment(goal_id=f'g{i}')) for i,intent in enumerate(route.intents,1)],
        rounds=[RoundSnapshot(round_no=1,task_ids=['t1','t2'])],tasks=tasks)
    return wrap_loop(loop.model_dump())


async def test_v5_step_and_tool_capabilities_are_checked_from_stored_task(tools):
    from app.repositories.agent_steps import AgentStepRepository
    _,scope,_,_,_,audit,repo=tools
    ctx=AgentContext(**scope.model_dump(exclude={'task_id'}),user_message_id='u',assistant_message_id='a',message='查询',deadline=monotonic()+60)
    await repo.save_metadata(ctx.user_id,ctx.conversation_id,ctx.run_id,state())
    steps=AgentStepRepository(repo.db,repo)
    with pytest.raises(AppError): await steps.start(ctx,'t2',1,dict(kind='tool',name='list_bills'))
    with pytest.raises(AppError): await steps.start(ctx,'t8',1,dict(kind='tool',name='search_papers'))
    with pytest.raises(AppError): await steps.start(ctx.model_copy(update={'user_id':'other'}),'t2',1,dict(kind='tool',name='search_papers'))
    memory_step,_=await steps.start(ctx,'t1',1,dict(kind='tool',name='retrieve_memory'))
    await steps.finish(ctx,memory_step,'succeeded',None,1)
    identity,_=await steps.start(ctx,'t2',1,dict(kind='tool',name='search_papers'))
    context=RuntimeToolContext(**scope.model_dump(exclude={'task_id'}),task_id='t2',step_no=1)
    with pytest.raises(AppError): await audit.start(context,'list_bills',{})
    call=await audit.start(context,'search_papers',{})
    await audit.authorize_invocation(context,call['tool_call_id'],'search_papers')
    with pytest.raises(AppError): await audit.authorize_invocation(context.model_copy(update={'step_no':2}),call['tool_call_id'],'search_papers')
    await audit.finish(context,call['tool_call_id'],'succeeded',1)
    await steps.finish(ctx,identity,'succeeded',None,1)


async def test_v5_expired_lease_settles_steps_tools_and_prevents_terminal_rollback(tools):
    from datetime import timedelta
    from app.models.chat import ChatRun,Message,utcnow
    from app.repositories.agent_steps import AgentStepRepository
    from app.repositories.chat import validate_metadata_transition
    _,scope,_,_,_,audit,repo=tools
    ctx=AgentContext(**scope.model_dump(exclude={'task_id'}),user_message_id='u',assistant_message_id='a',message='查询',deadline=monotonic()+60)
    metadata=state();await repo.save_metadata(ctx.user_id,ctx.conversation_id,ctx.run_id,metadata)
    steps=AgentStepRepository(repo.db,repo)
    identity,snapshot=await steps.start(ctx,'t2',1,dict(kind='tool',name='search_papers'))
    metadata['state']['tasks'][1]['steps']=[snapshot]
    await repo.save_metadata(ctx.user_id,ctx.conversation_id,ctx.run_id,metadata)
    context=RuntimeToolContext(**scope.model_dump(exclude={'task_id'}),task_id='t2',step_no=1)
    call=await audit.start(context,'search_papers',{})
    async with repo.db.session() as session,session.begin():
        run=await session.get(ChatRun,ctx.run_id);run.lease_expires_at=utcnow()-timedelta(seconds=1)
    await repo.recover()
    restored=await repo.snapshot(ctx.user_id,ctx.run_id)
    terminal=restored['assistant_message']['metadata']
    assert restored['status']=='interrupted' and terminal['schema_version']==5
    assert all(t['status']=='interrupted' for t in terminal['state']['tasks'])
    await steps.recover();await audit.recover()
    assert (await steps.finish(ctx,identity,'succeeded',None,1))['status']=='interrupted'
    assert (await audit.finish(context,call['tool_call_id'],'succeeded',1))['status']=='interrupted'
    async with repo.db.session() as session:
        run=await session.get(ChatRun,ctx.run_id)
        stored=deepcopy((await session.get(Message,run.assistant_message_id)).message_metadata)
    with pytest.raises(AppError): validate_metadata_transition(stored,deepcopy(metadata))
    with pytest.raises(AppError): await audit.authorize_invocation(context,call['tool_call_id'],'search_papers')
