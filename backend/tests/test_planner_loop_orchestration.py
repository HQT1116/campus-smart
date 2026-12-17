import asyncio
import copy
from time import monotonic
import pytest
from app.core.config import Settings
from app.schemas.agent import AgentContext
from app.schemas.agent_runtime import TaskReport
from app.schemas.orchestration import PreparedMemory
from app.services.planner_loop_orchestration import PlannerLoopOrchestrator
from app.services.planner_loop import PlannerLoopService
from app.services.run_budget import RunBudgetState
from test_planner_loop_service import initial_state


class Repo:
    def __init__(self): self.saved=[]
    async def save_metadata(self,*args): self.saved.append(copy.deepcopy(args[-1]))
    async def assert_live(self,*args): pass


class Memory:
    async def prepare(self,*args): return PreparedMemory(0,'',())


class Planner:
    def __init__(self): self.calls=0
    async def decide_loop(self,request):
        self.calls+=1
        goals=[dict(goal_id=g.goal_id,intent=g.intent,request_excerpt='查询',objective='查询',
            completion_criteria=[dict(kind='query_result_available',output_type='venue_list' if g.intent=='venue' else 'bill_summary')]) for g in request.state.goals]
        return dict(decision='continue' if self.calls==1 else 'unable_to_complete',reason_code='initial_plan' if self.calls==1 else 'unsupported_capability',
            proposed_goals=goals if self.calls==1 else [],goal_assessments=[dict(goal_id=g.goal_id,status='pending' if self.calls==1 else 'unable_to_complete') for g in request.state.goals],
            next_tasks=[dict(goal_ids=[g.goal_id],agent_id=g.intent+'_agent',purpose='query_venues' if g.intent=='venue' else 'query_bills',
                objective='查询',request_excerpt='查询') for g in request.state.goals] if self.calls==1 else [])
    async def compose_answer(self,request): raise TimeoutError()


class Runtime:
    def __init__(self): self.started=[asyncio.Event(),asyncio.Event()]; self.release=[asyncio.Event(),asyncio.Event()]
    async def run_task(self,task,context,emit):
        self.started[task.ordinal-1].set()
        await self.release[task.ordinal-1].wait()
        return TaskReport(task_id=task.task_id,round_no=task.round_no,agent_id=task.agent_id,goal_ids=task.goal_ids,
            execution_status='completed',outcome='unable_to_complete',answer='当前不支持。',elapsed_ms=0,
            unresolved_items=[dict(code='unsupported_capability',goal_id=task.goal_ids[0],missing_fields=[],message='不支持')])


async def test_batch_review_waits_for_all_children_and_persists_partial_results():
    cfg=Settings(_env_file=None)
    model,runtime,repo=Planner(),Runtime(),Repo()
    orchestrator=PlannerLoopOrchestrator(PlannerLoopService(model,cfg),runtime,Memory(),repo,cfg)
    ctx=AgentContext(user_id='u',conversation_id='c',run_id='r',user_message_id='um',assistant_message_id='am',message='查询',deadline=monotonic()+120)
    output=[]
    async def consume():
        async for event in orchestrator.stream(ctx,initial_state().routing): output.append(event)
    task=asyncio.create_task(consume())
    try:
        await asyncio.wait_for(asyncio.gather(*(e.wait() for e in runtime.started)),2)
        runtime.release[0].set()
        for _ in range(100):
            if any(m['tasks'][0]['status']=='completed' for m in repo.saved if m['tasks']): break
            await asyncio.sleep(.001)
        assert model.calls==1
        assert any(m['tasks'][0]['status']=='completed' and m['tasks'][1]['status']=='running' for m in repo.saved if len(m['tasks'])==2)
        runtime.release[1].set()
        await task
        assert model.calls==2
        assert output[-1].type=='message_delta'
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)


async def test_cancel_does_not_wait_for_unconsumed_step_ack():
    class CancellingRuntime(Runtime):
        async def run_task(self,assignment,context,emit):
            self.started[assignment.ordinal-1].set()
            try: await asyncio.Event().wait()
            finally:
                await emit('agent_step_result',dict(task_id=assignment.task_id,round_no=1,step={}))
    cfg=Settings(_env_file=None)
    runtime,repo=CancellingRuntime(),Repo()
    coordinator=PlannerLoopOrchestrator(PlannerLoopService(Planner(),cfg),runtime,Memory(),repo,cfg)
    ctx=AgentContext(user_id='u',conversation_id='c',run_id='r',user_message_id='um',assistant_message_id='am',message='查询',deadline=monotonic()+120)
    async def consume():
        async for _ in coordinator.stream(ctx,initial_state().routing): pass
    task=asyncio.create_task(consume())
    await asyncio.wait_for(asyncio.gather(*(e.wait() for e in runtime.started)),2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError): await asyncio.wait_for(task,2)
    committed=coordinator.committed_metadata.model_dump()
    coordinator._metadata['goals'][0]['assessment']['status']='unable_to_complete'
    assert coordinator.committed_metadata.model_dump()==committed
