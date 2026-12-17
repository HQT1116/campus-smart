from time import monotonic
import asyncio

import pytest
from pydantic import ValidationError

from app.core.errors import AppError
from app.schemas.intent import IntentRoute, IntentScores


def contracts():
    from app.schemas import agent
    from app.services.agents.base import AgentRegistry
    from app.services.dispatch import SingleAgentDispatcher
    return agent, AgentRegistry, SingleAgentDispatcher


def route(intents=('general',)):
    return IntentRoute(route_type='single_agent' if len(intents) == 1 else 'multi_agent',
        intents=list(intents), target_agents=[name + '_agent' for name in intents],
        scores=IntentScores(general=0.9, knowledge=0.9, venue=0.9, billing=0.9),
        reason_code='single_intent' if len(intents) == 1 else 'multiple_intents',
        clarification_question=None, source='llm', elapsed_ms=1, context_version=0)


class LiveRepo:
    def __init__(self):
        self.checks = 0
        self.fail = False

    async def assert_live(self, user, cid, rid):
        self.checks += 1
        if self.fail:
            raise AppError('RUN_EXPIRED', '运行已结束。', 409)


class FakeAgent:
    def __init__(self, agent_id, events):
        self.agent_id, self.events, self.calls = agent_id, events, 0
        self.closed = False

    async def stream(self, context):
        self.calls += 1
        try:
            for event in self.events:
                yield event
        finally:
            self.closed = True


def setup(events, agent_id='general_agent'):
    schema, registry, dispatcher = contracts()
    context = schema.AgentContext(user_id='alice', conversation_id='c', run_id='r',
        user_message_id='u', assistant_message_id='a', message='hello', deadline=monotonic() + 5)
    fake, repo = FakeAgent(agent_id, events), LiveRepo()
    return dispatcher(registry([fake]), repo), context, fake, repo


async def test_single_target_stream_validates_and_preserves_events():
    dispatcher, context, fake, repo = setup([{'kind':'text_delta', 'content':'hello'},
        {'kind':'completed', 'result':{'agent_id':'general_agent','answer_status':'answered'}}])
    events = [event async for event in dispatcher.stream(context, route())]
    assert [event.kind for event in events] == ['text_delta', 'completed']
    assert events[-1].result.agent_id == 'general_agent'
    assert fake.calls == 1 and fake.closed and repo.checks >= 1


async def test_multiple_targets_never_execute_any_agent():
    dispatcher, context, fake, _ = setup([])
    with pytest.raises(AppError) as error:
        _ = [event async for event in dispatcher.stream(context, route(('venue','billing')))]
    assert error.value.code == 'AGENT_DISPATCH_INVALID' and fake.calls == 0


async def test_expired_run_is_checked_before_agent_side_effects():
    dispatcher, context, fake, repo = setup([])
    repo.fail = True
    with pytest.raises(AppError) as error:
        _ = [event async for event in dispatcher.stream(context, route())]
    assert error.value.code == 'RUN_EXPIRED' and fake.calls == 0


@pytest.mark.parametrize('events', [
    [], [{'kind':'text_delta','content':'text'}],
    [{'kind':'completed','result':{'agent_id':'general_agent','answer_status':'answered'}}],
    [{'kind':'text_delta','content':'text'}, {'kind':'completed','result':{'agent_id':'billing_agent','answer_status':'answered'}}],
    [{'kind':'text_delta','content':'text'}, {'kind':'unknown'}],
    [{'kind':'text_delta','content':'text'}, {'kind':'completed','result':{'agent_id':'general_agent','answer_status':'answered'}}, {'kind':'text_delta','content':'late'}],
    [{'kind':'text_delta','content':'text'}, {'kind':'completed','result':{'agent_id':'general_agent','answer_status':'pending_confirmation','preview_ids':['p']}}],
    [{'kind':'tool_start','activity':{'tool_call_id':'t','tool_name':'list_bills','status':'running','elapsed_ms':0,'error_code':None,'message':'查询'}}],
])
async def test_malformed_or_out_of_scope_agent_output_fails_closed(events):
    dispatcher, context, fake, _ = setup(events)
    with pytest.raises(AppError) as error:
        _ = [event async for event in dispatcher.stream(context, route())]
    assert error.value.code == 'AGENT_RESPONSE_INVALID' and fake.closed


def test_registry_rejects_duplicates_unknown_ids_and_missing_target():
    _, registry, _ = contracts()
    with pytest.raises(ValueError):
        registry([FakeAgent('general_agent', []), FakeAgent('general_agent', [])])
    with pytest.raises(ValueError):
        registry([FakeAgent('shell_agent', [])])
    with pytest.raises(AppError) as error:
        registry([]).get('billing_agent')
    assert error.value.code == 'AGENT_TARGET_NOT_AVAILABLE'


def test_routing_summary_drops_scores_and_rejects_unmatched_targets():
    schema, *_ = contracts()
    summary = schema.RoutingSummary.from_route(route(('billing',)))
    assert set(summary.model_dump()) == {'schema_version','route_type','intents','target_agents',
        'reason_code','source','elapsed_ms','context_version'}
    with pytest.raises(ValidationError):
        schema.RoutingSummary.model_validate({**summary.model_dump(), 'target_agents':['venue_agent']})


@pytest.mark.parametrize('execution', [
    {'agent_id':'venue_agent','effective_mode':'chat','status':'running'},
    {'agent_id':'billing_agent','effective_mode':'tools','status':'skipped','elapsed_ms':0},
    {'agent_id':None,'effective_mode':None,'status':'completed','elapsed_ms':0},
])
def test_execution_rejects_false_or_inconsistent_status(execution):
    schema, *_ = contracts()
    with pytest.raises(ValidationError):
        schema.ExecutionSummary.model_validate(execution)


def test_preview_result_cannot_claim_answered_and_pending_at_once():
    schema, *_=contracts()
    with pytest.raises(ValidationError):
        schema.AgentResult(agent_id='billing_agent',answer_status='answered',preview_ids=['p'])


@pytest.mark.parametrize('status,answer', [('completed','needs_split'),('completed','pending')])
def test_terminal_auto_metadata_cannot_claim_inconsistent_answer(status,answer):
    schema, *_=contracts()
    with pytest.raises(ValidationError):
        schema.AutoMessageMetadata(routing=schema.RoutingSummary.from_route(route()),answer_status=answer,
            execution=schema.ExecutionSummary(agent_id='general_agent',effective_mode='chat',status=status,elapsed_ms=1))


async def test_dispatch_deadline_follows_each_anext_task_and_cancels_upstream():
    schema, registry, dispatcher_type = contracts()
    class SlowAgent(FakeAgent):
        async def stream(self, context):
            try:
                yield {'kind':'text_delta','content':'started'}
                await asyncio.sleep(0.12)
                yield {'kind':'completed','result':{'agent_id':'general_agent','answer_status':'answered'}}
            finally:
                self.closed = True
    fake = SlowAgent('general_agent', [])
    context = schema.AgentContext(user_id='alice',conversation_id='c',run_id='r',user_message_id='u',
        assistant_message_id='a',message='text',deadline=monotonic()+0.025)
    source = dispatcher_type(registry([fake]), LiveRepo()).stream(context,route())
    assert (await asyncio.create_task(anext(source))).kind == 'text_delta'
    with pytest.raises(TimeoutError):
        await asyncio.create_task(anext(source))
    assert fake.closed
