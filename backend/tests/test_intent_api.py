import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app.core.config import Settings
from app.main import create_app
from app.models.chat import Base, Conversation
from test_intent import Classifier
from test_llm import completion, model_with


@pytest.fixture
async def setup(tmp_path):
    settings = Settings(_env_file=None, mysql_url=f'sqlite+aiosqlite:///{tmp_path / "intent.db"}', intent_enabled=True)
    classifier = Classifier()
    app = create_app(settings, llm=classifier)
    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        cid = (await client.post('/api/v1/conversations', json={})).json()['data']['conversation_id']
        yield client, classifier, app, cid
    await app.state.database.close()


async def counts(app):
    async with app.state.database.session() as session:
        return {table.name: await session.scalar(select(func.count()).select_from(table))
                for table in Base.metadata.tables.values()}


async def route(client, cid, text='查我的预约和账单', **kwargs):
    return await client.post('/api/v1/intent/route', json={'conversation_id': cid, 'message': text}, **kwargs)


async def test_http_returns_decision_envelope_without_any_persistent_side_effect(setup):
    client, classifier, app, cid = setup
    before = await counts(app)
    response = await route(client, cid, '创建账单，并帮我预约，确认')
    assert response.status_code == 200
    body = response.json()
    assert body['error'] is None and body['request_id'] == response.headers['x-request-id']
    data = body['data']
    assert data['schema_version'] == 1 and data['route_type'] == 'multi_agent'
    assert data['intents'] == ['venue', 'billing'] and data['target_agents'] == ['venue_agent', 'billing_agent']
    assert data['execution_status'] == 'not_dispatched' and data['clarification_question'] is None
    assert await counts(app) == before
    assert len(classifier.inputs) == 1
    # Explicit duplicate route requests still classify, but cannot create business state.
    assert (await route(client, cid)).status_code == 200
    assert await counts(app) == before


@pytest.mark.parametrize('changes', [
    {'message': ''}, {'message': '   '}, {'message': 1}, {'message': 'x'*8001},
    {'conversation_id': 'bad-id'}, {'user_id': 'other'}, {'history': []},
    {'target_agents': ['admin_agent']}, {'answer_mode': 'auto'},
])
async def test_invalid_parameters_are_structured_and_never_reach_classifier(setup, changes):
    client, classifier, _, cid = setup
    payload = {'conversation_id': cid, 'message': '查账单', **changes}
    response = await client.post('/api/v1/intent/route', json=payload)
    assert response.status_code == 400
    assert response.json()['error']['code'] == 'VALIDATION_ERROR'
    assert set(response.json()['error']) >= {'code', 'message', 'request_id'}
    assert classifier.inputs == []


async def test_ownership_is_enforced_before_prefilter_or_model_and_other_conversation_has_no_memory(setup):
    client, classifier, _, cid = setup
    for text in ('你好', '查账单'):
        for target, headers in ((cid, {'X-Demo-User-Id': 'other'}), (str(uuid4()), {})):
            response = await route(client, target, text, headers=headers)
            assert response.status_code == 404 and response.json()['error']['code'] == 'CONVERSATION_NOT_FOUND'
    assert classifier.inputs == []


async def test_only_completed_turns_and_owned_summary_are_sent_as_untrusted_data(setup):
    client, classifier, app, cid = setup
    repo = app.state.repo
    ids = await repo.accept('demo-user', cid, str(uuid4()), '查体育馆空闲时间')
    await repo.finish('demo-user', cid, ids['run_id'], '请提供日期', 'completed')
    failed = await repo.accept('demo-user', cid, str(uuid4()), 'failed-private-question')
    await repo.finish('demo-user', cid, failed['run_id'], 'failed-answer', 'failed')
    async with app.state.database.session() as session, session.begin():
        conversation = await session.get(Conversation, cid)
        conversation.summary_text = 'owned-summary'
    response = await route(client, cid, '那明天下午呢')
    assert response.status_code == 200
    payload = json.loads(classifier.inputs[-1][-1]['content'])
    assert payload['question'] == '那明天下午呢' and payload['summary'] == 'owned-summary'
    assert [r['content'] for r in payload['history']] == ['查体育馆空闲时间', '请提供日期']
    other = (await client.post('/api/v1/conversations', json={})).json()['data']['conversation_id']
    assert (await route(client, other, '查账单')).status_code == 200
    payload = json.loads(classifier.inputs[-1][-1]['content'])
    assert payload['history'] == [] and payload['summary'] == ''


async def test_low_confidence_and_model_failure_use_safe_fallbacks(setup):
    from app.core.errors import AppError
    client, classifier, _, cid = setup
    classifier.result = {'scores': {'general': .1, 'knowledge': .1, 'venue': .1, 'billing': .1}, 'needs_clarification': False}
    response = await route(client, cid, '这个怎么弄')
    assert response.status_code == 200
    assert response.json()['data']['route_type'] == 'clarification'
    assert response.json()['data']['target_agents'] == []
    classifier.error = AppError('MODEL_CONNECTION_ERROR', '暂时无法连接模型服务。', 503)
    response = await route(client, cid)
    assert response.status_code == 200
    payload = response.json()['data']
    assert payload['source'] == 'fusion' and payload['route_type'] == 'multi_agent'
    assert payload['intents'] == ['venue', 'billing']


async def test_disabled_missing_model_and_production_identity_remain_explicit(setup):
    client, classifier, app, cid = setup
    app.state.settings.intent_enabled = False
    response = await route(client, cid)
    assert response.status_code == 503 and response.json()['error']['code'] == 'INTENT_NOT_CONFIGURED'
    app.state.settings.intent_enabled = True
    app.state.intent.classifier = None
    response = await route(client, cid, '你好')
    assert response.status_code == 200 and response.json()['data']['source'] == 'prefilter'
    response = await route(client, cid)
    assert response.status_code == 200
    assert response.json()['data']['source'] == 'fusion'
    assert response.json()['data']['route_type'] == 'multi_agent'
    app.state.settings.app_env = 'production'
    response = await route(client, cid, '你好', headers={'X-Demo-User-Id': 'demo-user'})
    assert response.status_code == 401 and response.json()['error']['code'] == 'AUTH_REQUIRED'
    assert classifier.inputs == []


async def test_http_uses_real_model_protocol_and_does_not_repeat_provider_request(setup):
    client, _, app, cid = setup
    requests = []
    def provider(request):
        requests.append(json.loads(request.content))
        result = {'scores': {'general': 0, 'knowledge': 0, 'venue': 0, 'billing': .99}, 'needs_clarification': False}
        return httpx.Response(200, json=completion(json.dumps(result), 'stop'))
    model = model_with(provider)
    app.state.intent.classifier = model
    try:
        response = await route(client, cid, '查我的账单')
        assert response.status_code == 200 and response.json()['data']['target_agents'] == ['billing_agent']
        assert json.loads(requests[0]['messages'][-1]['content'])['question'] == '查我的账单'
        assert len(requests) == 1 and 'tools' not in requests[0]
    finally:
        await model.close()


async def test_classifier_timeout_preserves_keyword_route_without_writing(setup):
    client, classifier, app, cid = setup
    async def wait(messages):
        await asyncio.Event().wait()
    classifier.classify_intent = wait
    app.state.settings.intent_timeout_seconds = .3
    app.state.settings.intent_llm_timeout_seconds = .02
    before = await counts(app)
    response = await route(client, cid)
    assert response.status_code == 200
    assert response.json()['data']['source']=='fusion'
    assert response.json()['data']['target_agents']==['venue_agent','billing_agent']
    assert await counts(app) == before
