import json
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.llm import OpenAIModel
from app.services.agent import AgentService, specialist_policy
from app.services.agents.base import AgentRegistry
from app.services.agents.business import BusinessAgent
from app.services.agents.general import GeneralAgent
from app.services.agents.knowledge import KnowledgeAgent
from app.services.dispatch import SingleAgentDispatcher
from test_business_api import business, confirmation
from test_llm import chunk, sse, completion
from test_tool_model import response, call
from test_rag_chat import Rag


@pytest.mark.parametrize('kind', ['reservation','bill'])
async def test_auto_two_turn_slots_preview_text_confirmation_and_http_confirm(business, kind):
    client, app, _ = business
    cfg = app.state.settings
    cfg.intent_enabled = cfg.agent_enabled = True
    cfg.llm_base_url, cfg.llm_model, cfg.llm_api_key = 'https://model.invalid/v1', 'substitute', SecretStr('fake')
    state = {'turn':0, 'classifications':0, 'tools':[]}
    label = 'venue' if kind == 'reservation' else 'billing'
    tool = 'preview_reservation' if kind == 'reservation' else 'preview_bill'
    def handler(req):
        payload = json.loads(req.content)
        if payload.get('stream'):
            return httpx.Response(200, headers={'content-type':'text/event-stream'},
                content=sse(chunk({'content':'请补充信息，或核对模拟预览并点击确认按钮。'}),chunk({},'stop')).encode())
        if 'tools' not in payload:
            state['classifications'] += 1
            return httpx.Response(200,json=completion(json.dumps({'scores':{name:0.96 if name==label else 0.01
                for name in ('general','knowledge','venue','billing')},'needs_clarification':False}), 'stop'))
        names = {d['function']['name'] for d in payload['tools']}
        assert ('list_bills' in names) == (kind == 'bill')
        assert ('list_venues' in names) == (kind == 'reservation')
        if state['turn'] == 2 or any(m['role']=='tool' for m in payload['messages']):
            return httpx.Response(200,json=completion('可以回答','stop'))
        if kind == 'reservation':
            args = {'venue_id':'gym-a'} if state['turn']==0 else {'date':'2099-12-20','start_time':'18:00','end_time':'19:00'}
        else:
            args = {'bill_type':'facility_fee'} if state['turn']==0 else {'amount':20.25,'due_date':'2099-12-31'}
        state['tools'].append(tool)
        return httpx.Response(200,json=response([call(name=tool,arguments=json.dumps(args))]))
    model = OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app.state.chat.model = app.state.memory.model = app.state.intent.classifier = model
    registry = AgentRegistry([BusinessAgent(label+'_agent', app.state.memory,
        AgentService(model,app.state.tool_executor,cfg,specialist_policy(label+'_agent')),cfg)])
    app.state.chat.dispatcher = SingleAgentDispatcher(registry,app.state.repo)
    try:
        cid = (await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
        outputs = []
        for number in (0,1,2):
            state['turn'] = number
            result = await client.post('/api/v1/chat/stream',json={'conversation_id':cid,
                'client_request_id':str(uuid4()),'message':['准备模拟业务','补充具体时间和金额','确认'][number],'answer_mode':'auto'})
            records = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith('data: ')]
            assert records[-1]['type'] == 'done', records
            outputs.append(records)
        assert outputs[0][-1]['answer_status'] == 'needs_clarification'
        assert outputs[1][-1]['answer_status'] == 'pending_confirmation'
        preview_id = outputs[1][-1]['preview_ids'][0]
        previews = (await client.get('/api/v1/business/previews',params={'conversation_id':cid})).json()['data']
        assert len(previews)==1 and previews[0]['preview_id']==preview_id
        endpoint = 'reservations' if kind=='reservation' else 'bills'
        assert (await client.get('/api/v1/'+endpoint)).json()['data'] == []
        assert state['classifications']==3 and state['tools']==[tool,tool]
        first = await client.post('/api/v1/'+endpoint+'/confirm',json=confirmation(previews[0]))
        repeated = await client.post('/api/v1/'+endpoint+'/confirm',json=confirmation(previews[0]))
        assert first.status_code == repeated.status_code == 200
        assert len((await client.get('/api/v1/'+endpoint)).json()['data'])==1
        snapshot = (await client.get('/api/v1/chat/runs/'+outputs[1][0]['run_id'])).json()['data']
        assert snapshot['assistant_message']['metadata']['preview_ids']==[preview_id]
        assert snapshot['assistant_message']['tool_calls'][0]['status']=='succeeded'
    finally:
        await model.close()


@pytest.mark.parametrize('question,label', [
    ('学校预约规定', 'knowledge'),
    ('我的知识库里面有说具体解决方案吗', 'general'),
    ('根据上传的技术文档解释长期记忆优化方案', 'general'),
])
async def test_auto_knowledge_keeps_route_sources_and_citations(business, question, label):
    client,app,_ = business
    from test_auto_chat import Classifier
    from test_rag_chat import Model
    classifier, model, rag = Classifier(), Model(), Rag()
    classifier.labels = [label]
    app.state.settings.intent_enabled=True
    app.state.intent.classifier=classifier
    app.state.chat.model=app.state.memory.model=model
    app.state.chat.rag=rag
    app.state.chat.dispatcher=SingleAgentDispatcher(AgentRegistry([KnowledgeAgent(app.state.memory,rag,model,app.state.settings)]),app.state.repo)
    cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
    result=await client.post('/api/v1/chat/stream',json={'conversation_id':cid,'client_request_id':str(uuid4()),'message':question,'answer_mode':'auto'})
    records=[json.loads(line[6:]) for line in result.text.splitlines() if line.startswith('data: ')]
    assert [r['type'] for r in records]==['accepted','routing_result','agent_start','retrieval_result','message_delta','done']
    assert rag.calls == 1
    meta=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']['assistant_message']['metadata']
    assert meta['routing']['target_agents']==['knowledge_agent']
    assert meta['knowledge']['cited_source_ids']==['S1'] and meta['knowledge']['sources'][0]['chunk_id']==rag.items[0]['id']
    assert meta['execution']['status']=='completed'
