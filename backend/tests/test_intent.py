"""Intent routing behavior; external classifier only is replaced by a controlled adapter."""
import asyncio
import copy
import json

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError


class History:
    def __init__(self):
        self.rows = []
        self.summary = ''
        self.version = 7
        self.denied = False

    async def state(self, user, cid):
        if self.denied:
            raise AppError('CONVERSATION_NOT_FOUND', '会话不存在。', 404)
        return {'context_version': self.version, 'summary_text': self.summary, 'summary_through_seq': 0}

    async def completed(self, user, cid, after=0, limit=8):
        return self.rows[-limit:]


class Classifier:
    def __init__(self, scores=None, clarify=False):
        self.result = {'scores': scores or {'general': 0.01, 'knowledge': 0.02, 'venue': 0.94, 'billing': 0.92},
                       'needs_clarification': clarify}
        self.inputs = []
        self.error = None

    async def classify_intent(self, messages):
        self.inputs.append(messages)
        if self.error:
            raise self.error
        return self.result


def service(classifier=None, **config):
    from app.services.intent import IntentRoutingService
    settings = Settings(_env_file=None, intent_enabled=True, **config)
    history = History()
    return IntentRoutingService(history, classifier, settings), history


@pytest.mark.parametrize('scores,kind,agents', [
    ({'general': .95, 'knowledge': 0, 'venue': 0, 'billing': 0}, 'single_agent', ['general_agent']),
    ({'general': .1, 'knowledge': .7, 'venue': .1, 'billing': .1}, 'single_agent', ['knowledge_agent']),
    ({'general': 0, 'knowledge': 0, 'venue': .99, 'billing': .1}, 'single_agent', ['venue_agent']),
    ({'general': 0, 'knowledge': 0, 'venue': .1, 'billing': .9}, 'single_agent', ['billing_agent']),
    ({'general': 0, 'knowledge': .9, 'venue': .9, 'billing': 0}, 'multi_agent', ['knowledge_agent', 'venue_agent']),
    ({'general': .8, 'knowledge': .9, 'venue': .7, 'billing': .99}, 'multi_agent',
     ['general_agent', 'knowledge_agent', 'venue_agent', 'billing_agent']),
    ({'general': .4, 'knowledge': .6, 'venue': .69, 'billing': .2}, 'clarification', []),
])
async def test_independent_scores_choose_targets_without_normalizing(scores, kind, agents):
    routing, _ = service(Classifier(scores))
    result = await routing.route('user', 'cid', '当前问题')
    assert result.route_type == kind
    assert result.target_agents == agents
    assert result.execution_status == 'not_dispatched'
    assert result.context_version == 7
    assert result.scores.model_dump() == scores
    assert result.elapsed_ms >= 0
    assert bool(result.clarification_question) == (kind == 'clarification')


async def test_explicit_ambiguity_overrides_high_scores_and_threshold_is_configurable():
    routing, _ = service(Classifier(clarify=True))
    result = await routing.route('user', 'cid', '预约还是账单那个？')
    assert result.route_type == 'clarification' and result.intents == result.target_agents == []
    assert result.reason_code == 'ambiguous_intent'
    routing, _ = service(Classifier(), intent_min_confidence=.95)
    result = await routing.route('user', 'cid', '当前问题')
    assert result.route_type == 'clarification' and result.reason_code == 'low_confidence'


@pytest.mark.parametrize('text', ['你好', '  谢谢！ ', '再见。', 'Hello!', 'THANK YOU!!', '您好～'])
async def test_pure_expressions_route_without_a_model(text):
    routing, _ = service()
    result = await routing.route('user', 'cid', text)
    assert result.intents == ['general'] and result.target_agents == ['general_agent']
    assert result.source == 'prefilter' and result.reason_code == 'simple_expression'


@pytest.mark.parametrize('text', ['你好，查我的账单', '谢谢，帮我预约', '确认', '好的', '明天下午', '你好？查预约'])
async def test_mixed_or_contextual_expressions_are_not_short_circuited(text):
    classifier = Classifier()
    routing, _ = service(classifier)
    result = await routing.route('user', 'cid', text)
    assert result.source == 'llm'
    assert len(classifier.inputs) == 1


async def test_authorization_precedes_even_prefilter_and_model_calls():
    classifier = Classifier()
    routing, history = service(classifier)
    history.denied = True
    for text in ('你好', '查账单'):
        with pytest.raises(AppError) as caught:
            await routing.route('other', 'cid', text)
        assert caught.value.code == 'CONVERSATION_NOT_FOUND'
    assert classifier.inputs == []


async def test_context_contains_latest_complete_turns_and_summary_as_data():
    classifier = Classifier()
    routing, history = service(classifier)
    history.summary = 'earlier summary'
    history.rows = [
        {'role': role, 'content': f'{role}-{n}', 'run_id': str(n), 'seq': 2*n+i}
        for n in range(6) for i, role in enumerate(('user', 'assistant'))
    ]
    await routing.route('user', 'cid', '现在帮我查账单')
    payload = json.loads(classifier.inputs[0][-1]['content'])
    assert payload['question'] == '现在帮我查账单'
    assert payload['summary'] == 'earlier summary'
    assert [r['content'] for r in payload['history']] == [f'{role}-{n}' for n in range(2, 6) for role in ('user', 'assistant')]
    assert len(classifier.inputs[0]) == 2  # Historical roles stay inside the untrusted data payload.


async def test_budget_keeps_current_question_and_recent_whole_turns():
    from app.adapters.intent import classification_messages
    from app.adapters.tokens import Utf8TokenCounter
    classifier = Classifier()
    counter = Utf8TokenCounter()
    text = '查询账单'
    budget = counter.count_messages(classification_messages(text, [], '')) + 200
    routing, history = service(classifier, intent_input_max_tokens=budget)
    history.rows = [
        {'role': 'user', 'content': 'old'*1000, 'run_id': 'old'},
        {'role': 'assistant', 'content': 'large'*1000, 'run_id': 'old'},
        {'role': 'user', 'content': 'recent', 'run_id': 'new'},
        {'role': 'assistant', 'content': 'recent reply', 'run_id': 'new'},
    ]
    history.summary = 'summary'*2000
    await routing.route('user', 'cid', text)
    payload = json.loads(classifier.inputs[0][-1]['content'])
    assert [r['content'] for r in payload['history']] == ['recent', 'recent reply']
    assert payload['summary'] == '' and payload['question'] == text
    assert counter.count_messages(classifier.inputs[0]) <= budget
    with pytest.raises(AppError) as caught:
        await routing.route('user', 'cid', '问题'*4000)
    assert caught.value.code == 'INPUT_TOO_LONG' and len(classifier.inputs) == 1


async def test_disabled_missing_model_invalid_output_and_external_error():
    from app.services.intent import IntentRoutingService
    routing = IntentRoutingService(History(), None, Settings(_env_file=None))
    with pytest.raises(AppError) as caught:
        await routing.route('user', 'cid', '你好')
    assert caught.value.code == 'INTENT_NOT_CONFIGURED'
    routing, _ = service()
    with pytest.raises(AppError) as caught:
        await routing.route('user', 'cid', '查账单')
    assert caught.value.code == 'LLM_NOT_CONFIGURED'
    classifier = Classifier()
    classifier.result = {'scores': {'billing': 1}, 'needs_clarification': False}
    routing, _ = service(classifier)
    with pytest.raises(AppError) as caught:
        await routing.route('user', 'cid', '查账单')
    assert caught.value.code == 'INTENT_RESPONSE_INVALID'
    classifier.error = AppError('MODEL_AUTH_ERROR', '认证失败', 503)
    with pytest.raises(AppError) as caught:
        await routing.route('user', 'cid', '查账单')
    assert caught.value.code == 'MODEL_AUTH_ERROR' and len(classifier.inputs) == 2


async def test_total_timeout_and_cancellation_propagate_without_retry():
    class Waiting(Classifier):
        async def classify_intent(self, messages):
            self.inputs.append(messages)
            await asyncio.Event().wait()
    classifier = Waiting()
    routing, _ = service(classifier, intent_timeout_seconds=.02)
    with pytest.raises(AppError) as caught:
        await routing.route('user', 'cid', '查账单')
    assert caught.value.code == 'INTENT_TIMEOUT' and len(classifier.inputs) == 1
    routing, _ = service(classifier)
    task = asyncio.create_task(routing.route('user', 'cid', '查账单'))
    await asyncio.sleep(.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(classifier.inputs) == 2


@pytest.mark.parametrize('value', [True, '0.9', float('nan'), float('inf'), -.01, 1.01])
def test_scores_reject_invalid_numbers(value):
    from app.schemas.intent import IntentClassification
    scores = {'general': 0, 'knowledge': 0, 'venue': 0, 'billing': value}
    with pytest.raises(ValidationError):
        IntentClassification.model_validate({'scores': scores, 'needs_clarification': False})


@pytest.mark.parametrize('changes', [
    {'target_agents': ['billing_agent']}, {'intents': ['venue', 'venue']},
    {'route_type': 'single_agent'}, {'clarification_question': 'unexpected'},
    {'execution_status': 'executed'}, {'intents': ['unknown']},
])
async def test_route_schema_rejects_inconsistent_or_executable_decisions(changes):
    from app.schemas.intent import IntentRoute
    routing, _ = service(Classifier())
    result = (await routing.route('user', 'cid', '查预约和账单')).model_dump()
    invalid = copy.deepcopy(result)
    invalid.update(changes)
    with pytest.raises(ValidationError):
        IntentRoute.model_validate(invalid)


async def test_logs_do_not_contain_private_question_or_summary(caplog):
    import logging
    classifier = Classifier()
    routing, history = service(classifier)
    history.summary = 'private-summary-secret'
    with caplog.at_level(logging.INFO):
        await routing.route('user', 'cid', 'private-question-secret')
    assert 'private-question-secret' not in caplog.text
    assert 'private-summary-secret' not in caplog.text


async def test_unexpected_classifier_failure_is_sanitized_without_retry():
    classifier = Classifier()
    classifier.error = RuntimeError('private-provider-secret')
    routing, _ = service(classifier)
    with pytest.raises(AppError) as caught:
        await routing.route('user', 'cid', '查账单')
    assert caught.value.code == 'INTENT_UNAVAILABLE' and caught.value.status == 503
    assert 'private-provider-secret' not in caught.value.message and len(classifier.inputs) == 1


async def test_total_deadline_includes_history_read_before_even_simple_expression():
    routing, history = service(intent_timeout_seconds=.01)
    async def wait(user, cid):
        await asyncio.Event().wait()
    history.state = wait
    with pytest.raises(AppError) as caught:
        await routing.route('user', 'cid', '你好')
    assert caught.value.code == 'INTENT_TIMEOUT'
