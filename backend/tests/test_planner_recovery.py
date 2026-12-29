import asyncio
import copy
from importlib import import_module
from time import monotonic

import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.orchestration import PreparedMemory
from app.services.agent_results import EvidenceRegistry
from app.services.run_budget import RunBudgetState,current_budget,reserve_model_request


@pytest.fixture(params=['','_v5'],ids=['v4','v5'])
def contract(request):
    suffix=request.param
    schema=import_module('app.schemas.planner_loop'+suffix)
    runtime=import_module('app.schemas.agent_runtime'+suffix)
    agent=import_module('app.schemas.agent'+suffix)
    service=import_module('app.services.planner_loop'+suffix)
    orchestration=import_module('app.services.planner_loop_orchestration'+suffix)
    route=agent.RoutingSummary(route_type='multi_agent',intents=['general','knowledge'],
        target_agents=['general_agent','knowledge_agent'],reason_code='multiple_intents',source='fusion',elapsed_ms=0,context_version=0)
    state=schema.PlannerLoopMetadata(routing=route,goals=[schema.GoalSnapshot(goal_id=f'g{i}',intent=intent,
        assessment=schema.GoalAssessment(goal_id=f'g{i}')) for i,intent in enumerate(route.intents,1)])
    question='解释长期记忆并查询知识库'
    payload=dict(decision='continue',reason_code='initial_plan',proposed_goals=[dict(goal_id=g.goal_id,intent=g.intent,
        request_excerpt=question,objective='处理',completion_criteria=[dict(kind='answer_available' if g.intent=='general' else 'evidence_available')]) for g in state.goals],
        goal_assessments=[dict(goal_id=g.goal_id) for g in state.goals],
        next_tasks=[dict(goal_ids=[g.goal_id],agent_id=g.intent+'_agent',purpose='answer' if g.intent=='general' else 'retrieve_evidence',
            objective='处理',request_excerpt=question,search_query=question if g.intent=='knowledge' else None) for g in state.goals])
    request_=schema.PlannerLoopRequest(message=question,current_time='2026-12-28',summary='',history=[],state=state,max_new_tasks=4,remaining_rounds=3)
    return schema,runtime,agent,service,orchestration,state,request_,payload


class Model:
    def __init__(self,payload,errors): self.payload,self.errors,self.calls=payload,list(errors),0
    async def decide_loop(self,request):
        self.calls+=1
        await reserve_model_request()
        if self.errors: raise self.errors.pop(0)
        return self.payload
    async def compose_answer(self,request): raise AssertionError('recovery must use fixed rendering')


@pytest.mark.parametrize('error',[TimeoutError(),AppError('MODEL_RATE_LIMITED','rate limited',503),AppError('MODEL_UNAVAILABLE','unavailable',503)])
async def test_initial_planning_transient_failure_retries_once(contract,error):
    schema,runtime,agent,service,orchestration,state,request,payload=contract
    model=Model(payload,[error])
    cfg=Settings(_env_file=None,tool_retry_backoff_seconds=0)
    result=await service.PlannerLoopService(model,cfg).decide(request,EvidenceRegistry())
    assert len(result.assignments)==2 and model.calls==2


@pytest.mark.parametrize('error',[AppError('MODEL_AUTH_ERROR','authentication failed',503),
    AppError('PLANNER_DECISION_INVALID','invalid plan',503),AppError('RESOURCE_FORBIDDEN','denied',403)])
async def test_planning_permanent_failure_is_not_retried(contract,error):
    *_,service,orchestration,state,request,payload=contract
    model=Model(payload,[error])
    with pytest.raises(AppError) as caught:
        await service.PlannerLoopService(model,Settings(_env_file=None,tool_retry_backoff_seconds=0)).decide(request,EvidenceRegistry())
    assert caught.value.code==error.code and model.calls==1


async def test_initial_planning_exhaustion_does_not_claim_saved_results(contract):
    *_,service,orchestration,state,request,payload=contract
    model=Model(payload,[TimeoutError(),TimeoutError()])
    with pytest.raises(AppError) as caught:
        await service.PlannerLoopService(model,Settings(_env_file=None,tool_retry_backoff_seconds=0)).decide(request,EvidenceRegistry())
    assert caught.value.code=='PLANNER_REVIEW_TIMEOUT' and model.calls==2
    assert '尚未' in caught.value.message and '已保存' not in caught.value.message


async def test_planning_retry_is_shared_by_parent_run_and_counts_physical_calls(contract):
    *_,service,orchestration,state,request,payload=contract
    model=Model(payload,[TimeoutError()])
    budget=RunBudgetState(10,8,monotonic()+120)
    token=current_budget.set(budget)
    try:
        planner=service.PlannerLoopService(model,Settings(_env_file=None,tool_retry_backoff_seconds=0))
        await planner.decide(request,EvidenceRegistry())
        model.errors=[TimeoutError()]
        with pytest.raises(AppError): await planner.decide(request,EvidenceRegistry())
        assert budget.llm_calls==model.calls==3
    finally: current_budget.reset(token)


async def test_planning_retry_keeps_model_request_for_composition(contract):
    *_,service,orchestration,state,request,payload=contract
    model=Model(payload,[TimeoutError()])
    budget=RunBudgetState(2,8,monotonic()+120)
    token=current_budget.set(budget)
    try:
        with pytest.raises(AppError):
            await service.PlannerLoopService(model,Settings(_env_file=None,tool_retry_backoff_seconds=0)).decide(request,EvidenceRegistry())
        assert budget.llm_calls==model.calls==1
    finally: current_budget.reset(token)


async def test_planning_cancellation_does_not_retry(contract):
    *_,service,orchestration,state,request,payload=contract
    entered=asyncio.Event()
    class WaitingModel(Model):
        async def decide_loop(self,request):
            self.calls+=1
            entered.set()
            await asyncio.Event().wait()
    model=WaitingModel(payload,[])
    task=asyncio.create_task(service.PlannerLoopService(model,Settings(_env_file=None)).decide(request,EvidenceRegistry()))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError): await task
    assert model.calls==1


async def test_planning_expired_parent_reserve_prevents_model_request(contract):
    *_,service,orchestration,state,request,payload=contract
    model=Model(payload,[])
    budget=RunBudgetState(10,8,monotonic()+.01)
    token=current_budget.set(budget)
    try:
        with pytest.raises(AppError) as caught:
            await service.PlannerLoopService(model,Settings(_env_file=None)).decide(request,EvidenceRegistry())
        assert caught.value.code=='PLANNER_REVIEW_TIMEOUT' and model.calls==0
    finally: current_budget.reset(token)


async def test_real_planning_deadline_cancels_and_retries_only_twice(contract):
    *_,service,orchestration,state,request,payload=contract
    class SlowModel(Model):
        async def decide_loop(self,request):
            self.calls+=1
            await asyncio.sleep(1)
    model=SlowModel(payload,[])
    cfg=Settings(_env_file=None,planner_review_timeout_seconds=.01,tool_retry_backoff_seconds=0)
    began=monotonic()
    with pytest.raises(AppError) as caught:
        await service.PlannerLoopService(model,cfg).decide(request,EvidenceRegistry())
    assert caught.value.code=='PLANNER_REVIEW_TIMEOUT' and model.calls==2
    assert monotonic()-began<.5


async def test_review_failure_returns_completed_answer_without_replaying_tasks(contract):
    schema,runtime,agent,service,orchestration,state,request,payload=contract
    class ReviewModel(Model):
        async def decide_loop(self,request):
            if self.calls: self.errors=[TimeoutError()]
            return await super().decide_loop(request)
    class Repo:
        def __init__(self): self.saved=[]
        async def save_metadata(self,*args): self.saved.append(copy.deepcopy(args[-1]))
        async def assert_live(self,*args): pass
    class Memory:
        async def prepare(self,*args): return PreparedMemory(0,'',())
    class Runtime:
        def __init__(self): self.calls=[]
        async def run_task(self,task,context,emit):
            self.calls.append(task.task_id)
            return runtime.TaskReport(task_id=task.task_id,round_no=task.round_no,agent_id=task.agent_id,goal_ids=task.goal_ids,
                execution_status='completed',outcome='answered' if task.agent_id=='general_agent' else 'insufficient_evidence',
                answer='长期记忆应分层存储并按需检索。' if task.agent_id=='general_agent' else '未找到相关资料。',elapsed_ms=0,
                unresolved_items=[] if task.agent_id=='general_agent' else [dict(code='evidence_gap',goal_id=task.goal_ids[0],message='缺少证据。')])
    cfg=Settings(_env_file=None,tool_retry_backoff_seconds=0)
    model,worker,repo=ReviewModel(payload,[]),Runtime(),Repo()
    coordinator=orchestration.PlannerLoopOrchestrator(service.PlannerLoopService(model,cfg),worker,Memory(),repo,cfg)
    context=agent.AgentContext(user_id='u',conversation_id='c',run_id='r',user_message_id='um',assistant_message_id='am',
        message=request.message,deadline=monotonic()+120)
    events=[event async for event in coordinator.stream(context,state.routing)]
    final=coordinator.metadata
    assert events[-1].type=='message_delta'
    assert '长期记忆应分层存储' in final.final_answer.content and '复评' in final.final_answer.content
    assert final.final_answer.composition_status=='deterministic_fallback'
    assert final.termination.error.code=='PLANNER_REVIEW_TIMEOUT' and final.termination.partial
    assert final.goals[0].assessment.status=='satisfied'
    assert final.rounds[-1].review_status=='failed'
    assert worker.calls==['t1','t2'] and model.calls==3
