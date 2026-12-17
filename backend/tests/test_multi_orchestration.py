import asyncio
import copy
from time import monotonic
import pytest
from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.orchestration import PreparedMemory
from app.services.agents.base import AgentRegistry
from app.services.dispatch import AgentExecutor
from app.services.orchestration import MultiAgentOrchestrator,ToolBudget
from app.services.planner import PlannerService
from test_planner import Model,route,context


class Repo:
    def __init__(self): self.saved=[]
    async def assert_live(self,*args): pass
    async def save_metadata(self,*args): self.saved.append(copy.deepcopy(args[-1]))


class Memory:
    def __init__(self): self.calls=0
    async def prepare(self,*args):
        self.calls+=1
        return PreparedMemory(3,'',())


class Worker:
    def __init__(self,agent_id,release=None,failure=None):
        self.agent_id,self.release,self.failure=agent_id,release,failure
        self.started,self.closed=asyncio.Event(),False
    async def stream(self,ctx,*,task_context):
        self.started.set()
        try:
            if self.release: await self.release.wait()
            yield {'kind':'text_delta','content':self.agent_id+'完成'}
            if self.failure: raise self.failure
            yield {'kind':'completed','result':{'agent_id':self.agent_id,'answer_status':'answered'}}
        finally: self.closed=True


def setup(workers,cfg=None):
    cfg=cfg or Settings(_env_file=None)
    repo,memory=Repo(),Memory()
    service=MultiAgentOrchestrator(PlannerService(Model(),cfg),AgentExecutor(AgentRegistry(workers),repo),memory,repo,cfg)
    return service,repo,memory


async def test_two_workers_start_before_either_finishes_and_results_are_ordered():
    release=asyncio.Event()
    workers=[Worker(a,release) for a in ('venue_agent','billing_agent')]
    service,repo,memory=setup(workers)
    events=[]
    async def consume():
        async for event in service.stream(context(),route()): events.append(event)
    consumer=asyncio.create_task(consume())
    try:
        await asyncio.wait_for(asyncio.gather(*(w.started.wait() for w in workers)),2)
        release.set()
        await consumer
    finally:
        consumer.cancel()
        await asyncio.gather(consumer,return_exceptions=True)
    assert memory.calls==1 and all(w.closed for w in workers)
    assert [e.type for e in events].count('task_result')==2
    assert service.metadata.orchestration.aggregate_status=='success'
    assert service.rendered.content.index('场馆')<service.rendered.content.index('账单')
    assert all(m['schema_version']==3 for m in repo.saved)


async def test_partial_failure_drops_unverified_text_and_keeps_success():
    workers=[Worker('venue_agent'),Worker('billing_agent',failure=AppError('TOOL_TIMEOUT','secret',503))]
    service,repo,_=setup(workers)
    events=[e async for e in service.stream(context(),route())]
    assert service.metadata.orchestration.aggregate_status=='partial_success'
    assert service.rendered.answer_status=='partial_answer'
    assert service.metadata.orchestration.tasks[1].content==''
    assert 'secret' not in service.rendered.content and 'billing_agent完成' not in service.rendered.content
    assert [e.type for e in events].count('task_error')==1
    assert service.metadata.orchestration.tasks[0].status=='completed'


async def test_all_failure_is_parent_failure_after_task_snapshots_saved():
    service,repo,_=setup([Worker(a,failure=RuntimeError()) for a in ('venue_agent','billing_agent')])
    with pytest.raises(AppError) as error:
        _=[e async for e in service.stream(context(),route())]
    assert error.value.code=='MULTI_AGENT_ALL_TASKS_FAILED'
    assert all(t['status']=='failed' for t in repo.saved[-1]['orchestration']['tasks'])


async def test_cancel_closes_every_worker():
    release=asyncio.Event()
    workers=[Worker(a,release) for a in ('venue_agent','billing_agent')]
    service,_,_=setup(workers)
    async def consume():
        _=[e async for e in service.stream(context(),route())]
    consumer=asyncio.create_task(consume())
    await asyncio.wait_for(asyncio.gather(*(w.started.wait() for w in workers)),2)
    consumer.cancel()
    await asyncio.gather(consumer,return_exceptions=True)
    assert all(w.closed for w in workers)


async def test_shared_tool_budget_cannot_be_oversold_or_refunded():
    budget=ToolBudget(3)
    results=await asyncio.gather(*(budget.reserve() for _ in range(20)),return_exceptions=True)
    assert sum(r is None for r in results)==3
    assert all(r.code=='MULTI_AGENT_TOOL_LIMIT' for r in results if r is not None)


async def test_concurrency_limit_queues_later_tasks_until_a_slot_is_free():
    from app.schemas.orchestration import ValidatedPlan,TaskSpec
    from test_specialist_contracts import route as make_route
    class Planner:
        async def plan(self,*args):
            return ValidatedPlan('execute','independent_tasks',tuple(TaskSpec(task_id=f't{i}',ordinal=i,intent=k,
                agent_id=k+'_agent',request_excerpt='hello',objective='回答') for i,k in enumerate(('general','venue','billing'),1)))
    release=asyncio.Event()
    workers=[Worker(a,release) for a in ('general_agent','venue_agent','billing_agent')]
    service,_,_=setup(workers);service.planner=Planner()
    async def consume(): return [e async for e in service.stream(context(),make_route(('general','venue','billing')))]
    consumer=asyncio.create_task(consume())
    try:
        await asyncio.wait_for(asyncio.gather(*(w.started.wait() for w in workers[:2])),2)
        assert not workers[2].started.is_set()
        release.set();await consumer
        assert workers[2].started.is_set()
    finally:
        consumer.cancel();await asyncio.gather(consumer,return_exceptions=True)


async def test_local_timeout_retains_completed_sibling():
    cfg=Settings(_env_file=None,multi_agent_task_timeout_seconds=.03)
    workers=[Worker('venue_agent'),Worker('billing_agent',asyncio.Event())]
    service,_,_=setup(workers,cfg)
    _=[e async for e in service.stream(context(),route())]
    assert service.metadata.orchestration.aggregate_status=='partial_success'
    assert service.metadata.orchestration.tasks[1].error.code=='TASK_TIMEOUT'
    assert all(w.closed for w in workers)


async def test_expired_execution_budget_never_starts_queued_workers():
    workers=[Worker(a) for a in ('venue_agent','billing_agent')]
    service,_,_=setup(workers)
    ctx=context().model_copy(update={'deadline':monotonic()+4})
    with pytest.raises(AppError): _=[e async for e in service.stream(ctx,route())]
    assert not any(w.started.is_set() for w in workers)
    assert all(t.error.code=='TASK_NOT_STARTED' for t in service.metadata.orchestration.tasks)


async def test_fatal_storage_error_cancels_siblings_instead_of_partial_success():
    from sqlalchemy.exc import OperationalError
    release=asyncio.Event()
    class Failing(Worker):
        async def stream(self,*args,**kwargs):
            await workers[1].started.wait()
            raise OperationalError('query',{},RuntimeError('db'))
            yield
    workers=[Failing('venue_agent'),Worker('billing_agent',release)]
    service,_,_=setup(workers)
    with pytest.raises(OperationalError): _=[e async for e in service.stream(context(),route())]
    assert workers[1].closed


async def test_failed_task_snapshot_write_is_not_exposed_as_committed_success():
    service,repo,_=setup([Worker('venue_agent'),Worker('billing_agent')])
    save=repo.save_metadata
    async def fail(*args):
        if any(t['status']=='completed' for t in args[-1]['orchestration']['tasks']): raise RuntimeError('write failed')
        await save(*args)
    repo.save_metadata=fail
    events=[]
    with pytest.raises(RuntimeError):
        async for event in service.stream(context(),route()): events.append(event)
    assert not any(e.type=='task_result' for e in events)
    assert not any(t.status=='completed' for t in service.committed_metadata.orchestration.tasks)


async def test_task_terminal_event_closes_any_unfinished_tool_activity():
    class BrokenTools(Worker):
        async def stream(self,ctx,*,task_context):
            yield {'kind':'tool_start','activity':dict(tool_call_id='call',tool_name='list_bills',status='running',
                elapsed_ms=0,error_code=None,message='查询中',task_id=task_context.task.task_id)}
            raise AppError('TOOL_TIMEOUT','超时',503)
    service,_,_=setup([Worker('venue_agent'),BrokenTools('billing_agent')])
    class Audit:
        async def settle_task(self,*args):
            return [dict(tool_call_id='call',tool_name='list_bills',status='interrupted',elapsed_ms=1,
                error_code='TOOL_INTERRUPTED',message='已中断',task_id='t2')]
        async def list_task_preview_ids(self,*args): return []
    service.tool_repo=Audit()
    events=[e async for e in service.stream(context(),route())]
    kinds=[e.type for e in events]
    assert kinds.index('tool_result')<kinds.index('task_error')
    result=next(e.payload for e in events if e.type=='tool_result')
    assert result['status']=='interrupted' and result['task_id']=='t2'
