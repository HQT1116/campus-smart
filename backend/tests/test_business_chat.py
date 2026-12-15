"""SSE → real draft service → preview → explicit HTTP confirmation → owned query."""
import json
from uuid import uuid4

import httpx

from app.adapters.llm import OpenAIModel
from test_business_api import business, confirmation
from test_llm import chunk, sse, completion
from test_tool_model import response, call


async def test_two_turn_bill_preview_sse_and_confirmation_share_persisted_state(business):
    client,app,_ = business
    cfg=app.state.settings
    cfg.agent_enabled=True
    cfg.llm_base_url='https://model.invalid/v1'
    cfg.llm_model='substitute'
    from pydantic import SecretStr
    cfg.llm_api_key=SecretStr('fake')
    turn={'number':0}
    def handler(req):
        payload=json.loads(req.content)
        if payload.get('stream'):
            return httpx.Response(200,headers={'content-type':'text/event-stream'},
                content=sse(chunk({'content':'请核对模拟预览或补充信息。'}),chunk({},'stop')).encode())
        if any(m['role']=='tool' for m in payload['messages']):
            return httpx.Response(200,json=completion('可以回答','stop'))
        args={'bill_type':'facility_fee'} if turn['number']==0 else {'amount':20.25,'due_date':'2099-12-31'}
        return httpx.Response(200,json=response([call(name='preview_bill',arguments=json.dumps(args))]))
    model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    from app.services.agent import AgentService
    app.state.chat.model=app.state.memory.model=model
    app.state.chat.agent=AgentService(model,app.state.tool_executor,cfg)
    try:
        cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
        for number in (0,1):
            turn['number']=number
            result=await client.post('/api/v1/chat/stream',json={'conversation_id':cid,'client_request_id':str(uuid4()),
                'message':'创建场馆费用账单' if number==0 else '20.25元，2099年12月31日截止','answer_mode':'tools'})
            records=[json.loads(line[6:]) for line in result.text.splitlines() if line.startswith('data: ')]
            assert [r['type'] for r in records]==['accepted','tool_start','tool_result','message_delta','done']
            assert records[2]['tool_name']=='preview_bill' and records[2]['status']=='succeeded'
        assert (await client.get('/api/v1/bills')).json()['data']==[]
        previews=(await client.get('/api/v1/business/previews',params={'conversation_id':cid})).json()['data']
        assert len(previews)==1 and previews[0]['fields']=={'bill_type':'facility_fee','amount':20.25,'due_date':'2099-12-31'}
        confirmed=await client.post('/api/v1/bills/confirm',json=confirmation(previews[0]))
        assert confirmed.status_code==200
        assert len((await client.get('/api/v1/bills')).json()['data'])==1
        history=(await client.get(f'/api/v1/conversations/{cid}/messages')).json()['data']['items']
        assert history[-1]['tool_calls'][0]['tool_name']=='preview_bill'
        assert (await client.get('/api/v1/business/previews',params={'conversation_id':cid},headers={'X-Demo-User-Id':'other'})).status_code==404
    finally:
        await app.state.chat.close()
        await model.close()


async def test_internal_tool_markup_fails_run_without_leaking_or_confirming_preview(business):
    client, app, _ = business
    cfg = app.state.settings
    cfg.agent_enabled = True
    cfg.llm_base_url, cfg.llm_model = 'https://model.invalid/v1', 'substitute'
    from pydantic import SecretStr
    from app.services.agent import AgentService
    cfg.llm_api_key = SecretStr('fake')
    def handler(req):
        payload = json.loads(req.content)
        if payload.get('stream'):
            body = sse(chunk({'content':'<｜D'}), chunk({'content':'SML｜ calls>'}), chunk({}, 'stop'))
            return httpx.Response(200, headers={'content-type':'text/event-stream'}, content=body.encode())
        if any(m['role'] == 'tool' for m in payload['messages']):
            return httpx.Response(200, json=completion('可以回答', 'stop'))
        fields = {'bill_type':'facility_fee', 'amount':20.25, 'due_date':'2099-12-31'}
        return httpx.Response(200, json=response([call(name='preview_bill', arguments=json.dumps(fields))]))
    model = OpenAIModel(cfg, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app.state.chat.model = app.state.memory.model = model
    app.state.chat.agent = AgentService(model, app.state.tool_executor, cfg)
    try:
        cid = (await client.post('/api/v1/conversations', json={})).json()['data']['conversation_id']
        result = await client.post('/api/v1/chat/stream', json={'conversation_id':cid,
            'client_request_id':str(uuid4()), 'message':'准备20.25元的场馆费用账单，2099年12月31日截止', 'answer_mode':'tools'})
        events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith('data: ')]
        assert events[-1]['type'] == 'error' and events[-1]['code'] == 'MODEL_TOOL_RESPONSE_INVALID'
        assert not events[-1]['retryable']
        assert not any(e['type'] in ('message_delta', 'done') for e in events)
        snapshot = (await client.get('/api/v1/chat/runs/' + events[0]['run_id'])).json()['data']
        assert snapshot['status'] == 'failed' and snapshot['assistant_message']['content'] == ''
        assert snapshot['assistant_message']['tool_calls'][0]['status'] == 'succeeded'
        previews = (await client.get('/api/v1/business/previews', params={'conversation_id':cid})).json()['data']
        assert len(previews) == 1 and previews[0]['status'] == 'pending_confirmation'
        assert (await client.get('/api/v1/bills')).json()['data'] == []
    finally:
        await app.state.chat.close()
        await model.close()
