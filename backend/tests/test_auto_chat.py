import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, func

from app.adapters.llm import ModelChunk
from app.core.config import Settings
from app.core.errors import AppError
from app.main import create_app
from app.models.chat import Base, ChatRun, Message
from app.schemas.intent import IntentClassification, IntentScores


class Classifier:
    def __init__(self):
        self.labels, self.calls, self.clarify, self.failure = ['billing'], 0, False, None

    async def classify_intent(self, messages):
        self.calls += 1
        if self.failure:
            raise self.failure
        return IntentClassification(scores=IntentScores(**{name:0.95 if name in self.labels else 0.01
            for name in ('general','knowledge','venue','billing')}), needs_clarification=self.clarify)


class Model:
    def __init__(self):
        self.calls, self.decisions = 0, 0

    async def stream(self, messages):
        self.calls += 1
        yield ModelChunk(content='这是模拟服务回答。')
        yield ModelChunk(finish_reason='stop')

    async def decide_tools(self, messages, definitions):
        self.decisions += 1
        return {'calls':[]}

    async def close(self):
        pass


@pytest.fixture
async def campus(tmp_path):
    cfg = Settings(_env_file=None, mysql_url=f'sqlite+aiosqlite:///{tmp_path / "auto.db"}',
        intent_enabled=True, agent_enabled=True, llm_model='fake')
    classifier, model = Classifier(), Model()
    app = create_app(cfg, llm=model, intent_classifier=classifier)
    async with app.state.database.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            cid = (await client.post('/api/v1/conversations', json={})).json()['data']['conversation_id']
            yield client, app, cid, classifier, model


async def send(campus, text='查我的账单', key=None, mode='auto', headers=None):
    client, _, cid, *_ = campus
    return await client.post('/api/v1/chat/stream', json={'conversation_id':cid,
        'client_request_id':key or str(uuid4()),'message':text,'answer_mode':mode}, headers=headers)


def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]


async def test_first_technical_design_question_gets_answer_when_classification_model_times_out(campus):
    client,app,cid,classifier,model=campus
    classifier.failure=AppError('MODEL_TIMEOUT','分类模型超时。',503)
    rows=events(await send(campus,text='设计agent，如何设计长期记忆'))
    route=next(row['routing'] for row in rows if row['type']=='routing_result')
    assert route['route_type']=='single_agent' and route['target_agents']==['general_agent']
    assert rows[-1]['type']=='done' and model.calls==1
    assert not any(row['type']=='orchestration_start' for row in rows)


@pytest.mark.parametrize('label,agent', [('general','general_agent'),('venue','venue_agent'),('billing','billing_agent')])
async def test_auto_single_executes_and_restores_metadata(campus, label, agent):
    client, app, cid, classifier, model = campus
    classifier.labels = [label]
    records = events(await send(campus))
    assert [e['type'] for e in records] == ['accepted','routing_result','agent_start','message_delta','done']
    assert records[1]['routing']['target_agents'] == [agent]
    assert records[-1]['execution']['status'] == 'completed' and model.calls == 1
    snapshot = (await client.get('/api/v1/chat/runs/' + records[0]['run_id'])).json()['data']
    meta = snapshot['assistant_message']['metadata']
    assert meta['schema_version'] == 2 and meta['execution']['agent_id'] == agent
    assert meta['routing'] == records[1]['routing'] and 'scores' not in meta['routing']
    history = (await client.get('/api/v1/conversations/' + cid + '/messages')).json()['data']['items']
    assert history[-1]['metadata'] == meta and snapshot['status'] == 'completed'


@pytest.mark.parametrize('labels,clarify,status', [(['venue','billing'],False,'needs_split'),([],False,'needs_clarification'),(['billing'],True,'needs_clarification')])
async def test_non_single_routes_save_prompt_without_agent_or_answer_model(campus, labels, clarify, status):
    client, _, _, classifier, model = campus
    classifier.labels, classifier.clarify = labels, clarify
    records = events(await send(campus))
    assert [e['type'] for e in records] == ['accepted','routing_result','message_delta','done']
    assert records[-1]['answer_status'] == status and records[-1]['execution']['status'] == 'skipped'
    assert model.calls == model.decisions == 0
    if status == 'needs_split':
        assert records[1]['routing']['route_type'] == 'multi_agent' and '拆分' in records[2]['content']
    assert (await client.get('/api/v1/chat/runs/' + records[0]['run_id'])).json()['data']['status'] == 'completed'


async def test_idempotency_prevents_repeat_classification_or_execution(campus):
    _, app, _, classifier, model = campus
    key = str(uuid4())
    first = events(await send(campus, key=key))
    duplicate = await send(campus, key=key)
    assert duplicate.status_code == 409
    assert duplicate.json()['error']['details']['run_id'] == first[0]['run_id']
    assert classifier.calls == model.calls == 1
    conflict = await send(campus, key=key, mode='tools')
    assert conflict.status_code == 409 and conflict.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    async with app.state.database.session() as s:
        assert await s.scalar(select(func.count()).select_from(ChatRun)) == 1
        assert await s.scalar(select(func.count()).select_from(Message)) == 2


async def test_ownership_and_busy_fail_before_classification(campus):
    _, app, cid, classifier, model = campus
    denied = await send(campus, headers={'X-Demo-User-Id':'other'})
    assert denied.status_code == 404 and classifier.calls == model.calls == 0
    await app.state.repo.accept('demo-user',cid,str(uuid4()),'busy')
    busy = await send(campus)
    assert busy.status_code == 409 and busy.json()['error']['code'] == 'CONVERSATION_BUSY'
    assert classifier.calls == model.calls == 0


async def test_auto_disabled_rejects_before_creating_run(campus):
    _, app, _, classifier, _ = campus
    app.state.settings.intent_enabled = False
    response = await send(campus)
    assert response.status_code == 503 and response.json()['error']['code'] == 'INTENT_NOT_CONFIGURED'
    assert classifier.calls == 0


@pytest.mark.parametrize('label,code', [('knowledge','RAG_NOT_CONFIGURED'),('billing','AGENT_NOT_CONFIGURED')])
async def test_selected_unavailable_dependency_retains_route_and_fails(campus,label,code):
    client, app, _, classifier, model = campus
    classifier.labels = [label]
    app.state.settings.agent_enabled = False
    records = events(await send(campus))
    assert [e['type'] for e in records] == ['accepted','routing_result','error']
    assert records[-1]['code'] == code and model.calls == 0
    snapshot = (await client.get('/api/v1/chat/runs/' + records[0]['run_id'])).json()['data']
    assert snapshot['status'] == 'failed'
    assert snapshot['assistant_message']['metadata']['execution']['status'] == 'failed'
    assert snapshot['assistant_message']['metadata']['routing']['intents'] == [label]


async def test_classifier_failure_falls_back_to_template_matchers(campus):
    client, _, _, classifier, model = campus
    classifier.failure = AppError('MODEL_RATE_LIMITED','模型暂时不可用。',503)
    records = events(await send(campus))
    assert [e['type'] for e in records] == ['accepted','routing_result','agent_start','message_delta','done']
    assert records[1]['routing']['source'] == 'fusion'
    assert records[1]['routing']['intents'] == ['billing']
    assert model.calls == 1
    meta = (await client.get('/api/v1/chat/runs/' + records[0]['run_id'])).json()['data']['assistant_message']['metadata']
    assert meta['routing']['source'] == 'fusion' and meta['execution']['status'] == 'completed'


async def test_general_auto_does_not_require_business_or_rag(campus):
    _,app,_,classifier,model=campus
    classifier.labels=['general']
    app.state.settings.agent_enabled=False
    records=events(await send(campus))
    assert records[-1]['type']=='done' and model.calls==1


async def test_auto_cancel_saves_partial_and_stops_model(campus):
    _,app,cid,classifier,model=campus
    classifier.labels=['general']
    stopped=asyncio.Event()
    async def slow(messages):
        try:
            yield ModelChunk(content='部分文本')
            await asyncio.Event().wait()
        finally:
            stopped.set()
    model.stream=slow
    ids=await app.state.chat.accept('demo-user',cid,str(uuid4()),'聊一下大学生活','auto')
    stream=app.state.chat.events('demo-user',ids,'聊一下大学生活','test')
    try:
        while 'event: message_delta' not in await anext(stream):
            pass
    finally:
        await stream.aclose()
    snapshot=await app.state.repo.snapshot('demo-user',ids['run_id'])
    assert stopped.is_set() and snapshot['status']=='interrupted'
    assert snapshot['assistant_message']['content']=='部分文本'
    assert snapshot['assistant_message']['metadata']['execution']['status']=='interrupted'
    assert classifier.calls==1


async def test_auto_final_commit_lost_ack_recovers_without_reclassification(campus):
    _,app,_,classifier,model=campus
    original=app.state.repo.finish
    async def lost_ack(*args,**kwargs):
        await original(*args,**kwargs)
        raise ConnectionError('private acknowledgement')
    app.state.repo.finish=lost_ack
    records=events(await send(campus))
    assert records[-1]['type']=='done' and classifier.calls==model.calls==1
    snapshot=await app.state.repo.snapshot('demo-user',records[0]['run_id'])
    assert snapshot['assistant_message']['metadata']['execution']['status']=='completed'


async def test_auto_failed_finish_saves_route_and_failed_execution(campus):
    _,app,_,classifier,model=campus
    original=app.state.repo.finish
    async def fail_completed(*args,**kwargs):
        if args[4]=='completed':
            raise ConnectionError('private storage detail')
        return await original(*args,**kwargs)
    app.state.repo.finish=fail_completed
    records=events(await send(campus))
    assert records[-1]['type']=='error' and records[-1]['code']=='RESULT_PERSIST_FAILED'
    snapshot=await app.state.repo.snapshot('demo-user',records[0]['run_id'])
    assert snapshot['status']=='failed'
    assert snapshot['assistant_message']['metadata']['execution']['status']=='failed'
    assert snapshot['assistant_message']['metadata']['routing']['intents']==['billing']


async def test_auto_expired_run_recovery_updates_metadata_without_replay(campus):
    from datetime import timedelta
    from app.models.chat import utcnow
    _,app,cid,classifier,model=campus
    ids=await app.state.repo.accept('demo-user',cid,str(uuid4()),'query','auto')
    async with app.state.database.session() as session,session.begin():
        run=await session.get(ChatRun,ids['run_id'])
        run.lease_expires_at=utcnow()-timedelta(seconds=1)
    await app.state.repo.recover()
    snapshot=await app.state.repo.snapshot('demo-user',ids['run_id'])
    assert snapshot['status']=='interrupted'
    assert snapshot['assistant_message']['metadata']['execution']['status']=='interrupted'
    assert classifier.calls==model.calls==0


@pytest.mark.parametrize('forged_tool', [False, True])
async def test_invalid_adapter_preview_reference_cannot_become_completed(campus, forged_tool):
    from app.services.agents.base import AgentRegistry
    from app.services.dispatch import SingleAgentDispatcher
    class FabricatedPreview:
        agent_id='billing_agent'
        async def stream(self,context):
            if forged_tool:
                activity={'tool_call_id':str(uuid4()),'tool_name':'preview_bill','status':'running',
                    'elapsed_ms':0,'error_code':None,'message':'模拟工具'}
                yield {'kind':'tool_start','activity':activity}
                yield {'kind':'tool_result','activity':{**activity,'status':'succeeded'}}
            yield {'kind':'text_delta','content':'请核对预览'}
            yield {'kind':'completed','result':{'agent_id':'billing_agent','answer_status':'pending_confirmation',
                'preview_ids':[str(uuid4())]}}
    _,app,_,_,_=campus
    app.state.chat.dispatcher=SingleAgentDispatcher(AgentRegistry([FabricatedPreview()]),app.state.repo)
    records=events(await send(campus))
    assert records[-1]['type']=='error' and records[-1]['code']=='AGENT_RESPONSE_INVALID'


@pytest.mark.parametrize('tamper', ['valid','owner','conversation','kind','expired','cancelled','audit_run','audit_preview','audit_status'])
async def test_preview_reference_requires_current_owned_live_and_audited_resource(campus, tamper):
    from datetime import timedelta
    from app.models.chat import utcnow
    from app.models.business import BusinessPreview
    from app.models.tools import ToolCall
    from app.schemas.tools import ToolContext, ToolRequest
    _,app,cid,_,_=campus
    ids=await app.state.repo.accept('demo-user',cid,str(uuid4()),'预览账单','auto')
    await app.state.repo.start('demo-user',cid,ids['run_id'])
    activity=[]
    async def emit(kind,payload):
        activity.append(payload)
    result=await app.state.tool_executor.execute(ToolContext(user_id='demo-user',conversation_id=cid,run_id=ids['run_id']),
        ToolRequest(id='call',name='preview_bill',arguments={'bill_type':'other','amount':20,'due_date':'2099-12-31'}),emit)
    preview_id,call_id=result['preview_id'],activity[0]['tool_call_id']
    async with app.state.database.session() as session,session.begin():
        p=await session.get(BusinessPreview,preview_id)
        t=await session.get(ToolCall,call_id)
        if tamper=='owner':p.user_id='other'
        if tamper=='conversation':p.conversation_id=None
        if tamper=='kind':p.kind='reservation'
        if tamper=='expired':p.expires_at=utcnow()-timedelta(seconds=1)
        if tamper=='cancelled':p.status='cancelled'
        if tamper=='audit_run':t.run_id=str(uuid4())
        if tamper=='audit_preview':t.result_summary={'preview_id':str(uuid4())}
        if tamper=='audit_status':t.status='failed'
    async def validate():
        await app.state.repo.validate_agent_previews('demo-user',cid,ids['run_id'],'billing_agent',[preview_id],[call_id])
    if tamper=='valid':
        await validate()
    else:
        with pytest.raises(AppError) as error:
            await validate()
        assert error.value.code=='AGENT_RESPONSE_INVALID'


async def test_auto_total_timeout_cancels_classification_and_saves_failed(campus,monkeypatch):
    _,app,_,classifier,model=campus
    stopped=asyncio.Event()
    real_timeout=asyncio.timeout
    deadlines=[]
    def controlled_timeout(seconds):
        timer=real_timeout(seconds)
        if seconds==119: deadlines.append(timer)
        return timer
    monkeypatch.setattr(asyncio,'timeout',controlled_timeout)
    async def slow(messages):
        try:
            # Expire the actual parent timer only after the classifier has entered.
            deadlines[0].reschedule(asyncio.get_running_loop().time())
            await asyncio.Event().wait()
        finally:
            stopped.set()
    classifier.classify_intent=slow
    app.state.settings.chat_total_timeout_seconds=119
    records=events(await send(campus))
    assert records[-1]['code']=='MODEL_TIMEOUT' and stopped.is_set() and model.calls==0
    snapshot=await app.state.repo.snapshot('demo-user',records[0]['run_id'])
    assert snapshot['status']=='failed'
    assert snapshot['assistant_message']['metadata']['execution']['elapsed_ms']==0
