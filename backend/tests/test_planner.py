import json
from time import monotonic
from types import SimpleNamespace
import pytest
from app.core.errors import AppError
from app.core.config import Settings
from app.schemas.agent import AgentContext
from app.schemas.intent import IntentRoute, IntentScores
from app.schemas.orchestration import PreparedMemory, PlannerModelResponse
from app.adapters.planner import parse_planner_json
from app.services.planner import PlannerService


def route():
    return IntentRoute(route_type='multi_agent',intents=['venue','billing'],target_agents=['venue_agent','billing_agent'],
        scores=IntentScores(general=0,knowledge=0,venue=.95,billing=.95),reason_code='multiple_intents',
        clarification_question=None,source='llm',elapsed_ms=1,context_version=0)


def context(message='查场馆，并查账单'):
    return AgentContext(user_id='u',conversation_id='c',run_id='r',user_message_id='m1',assistant_message_id='m2',
        message=message,deadline=monotonic()+120)


def plan():
    return dict(schema_version=1,decision='execute',reason_code='independent_tasks',tasks=[
        dict(intent=i,agent_id=i+'_agent',request_excerpt=q,objective=q,depends_on=[])
        for i,q in [('venue','查场馆'),('billing','查账单')]])


class Model:
    def __init__(self, value=None, failure=None):
        self.value, self.failure, self.calls = value or plan(), failure, 0
    async def plan_tasks(self, request):
        self.calls += 1
        if self.failure: raise self.failure
        return PlannerModelResponse(raw_json=json.dumps(self.value,ensure_ascii=False))


@pytest.mark.parametrize('raw', ['{}','```json\n{}\n```','{','NaN','x'*17000,
    '{"schema_version":1,"decision":"execute","decision":"needs_split","reason_code":"dependency_required","tasks":[]}'])
def test_json_is_strict_and_bounded(raw):
    with pytest.raises(AppError) as error: parse_planner_json(raw)
    assert error.value.code == 'PLANNER_INVALID_PLAN'


async def test_service_assigns_ids_and_exact_target_coverage():
    model = Model()
    result = await PlannerService(model,Settings(_env_file=None)).plan(context(),route(),PreparedMemory(0,'',()))
    assert [t.task_id for t in result.tasks] == ['t1','t2']
    assert model.calls == 1
    model.value['tasks'][1]['request_excerpt'] = '不在原文'
    with pytest.raises(AppError) as error:
        await PlannerService(model,Settings(_env_file=None)).plan(context(),route(),PreparedMemory(0,'',()))
    assert error.value.code == 'PLANNER_INVALID_PLAN'


async def test_conditional_request_never_becomes_independent_execution():
    model = Model()
    result = await PlannerService(model,Settings(_env_file=None)).plan(
        context('如果没欠费才查场馆，并查账单'),route(),PreparedMemory(0,'',()))
    assert result.decision == 'needs_split' and not result.tasks


async def test_provider_failure_is_safe_and_never_retried():
    model = Model(failure=RuntimeError('secret provider details'))
    with pytest.raises(AppError) as error:
        await PlannerService(model,Settings(_env_file=None)).plan(context(),route(),PreparedMemory(0,'',()))
    assert error.value.code == 'PLANNER_UNAVAILABLE' and 'secret' not in error.value.message
    assert model.calls == 1


async def test_injected_provider_must_return_the_typed_response():
    model=Model()
    async def malformed(request): return {'raw_json':'{}','unexpected':'untrusted'}
    model.plan_tasks=malformed
    with pytest.raises(AppError) as error:
        await PlannerService(model,Settings(_env_file=None)).plan(context(),route(),PreparedMemory(0,'',()))
    assert error.value.code=='PLANNER_INVALID_PLAN'


async def test_model_timeout_has_planner_timeout_code():
    model=Model(failure=AppError('MODEL_TIMEOUT','provider timeout',503))
    with pytest.raises(AppError) as error:
        await PlannerService(model,Settings(_env_file=None)).plan(context(),route(),PreparedMemory(0,'',()))
    assert error.value.code=='PLANNER_TIMEOUT' and model.calls==1
