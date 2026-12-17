import json
from uuid import uuid4
import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from app.adapters.llm import OpenAIModel
from app.core.config import Settings
from app.main import create_app
from test_migrations import migrate
from test_llm import completion,chunk,sse
from test_tool_model import response,call
from test_business_api import confirmation
from test_auto_chat import events


@pytest.fixture
async def campus(tmp_path):
    url=f'sqlite+aiosqlite:///{tmp_path / "migrated.db"}'
    migrate(url,'upgrade','head')
    cfg=Settings(_env_file=None,mysql_url=url,intent_enabled=True,agent_enabled=True,multi_agent_enabled=True,
        llm_model='substitute',llm_base_url='https://model.invalid/v1',llm_api_key=SecretStr('fake'))
    state={'planning':0,'classification':0,'answer_fail':False,'scope':[],'tools':[]}
    question='预览预约 gym-a 2099-12-20 18:00-19:00，并预览账单 other 20元 2099-12-31'
    def handler(req):
        payload=json.loads(req.content)
        system=payload['messages'][0]['content']
        if payload.get('stream'):
            if state['answer_fail'] and '只负责本人账单' in system:
                return httpx.Response(503,json={'error':{'message':'private upstream error'}})
            return httpx.Response(200,headers={'content-type':'text/event-stream'},
                content=sse(chunk({'content':'模拟预览已保存，请分别核对并点击确认。'}),chunk({},'stop')).encode())
        if 'tools' in payload:
            names={d['function']['name'] for d in payload['tools']}
            billing='list_bills' in names
            assert billing != ('list_venues' in names)
            assert '原始问题的否定' in system
            state['scope'].append(system)
            if any(m['role']=='tool' for m in payload['messages']):
                return httpx.Response(200,json=completion('回答','stop'))
            name='preview_bill' if billing else 'preview_reservation'
            args={'bill_type':'other','amount':20.0,'due_date':'2099-12-31'} if billing else {
                'venue_id':'gym-a','date':'2099-12-20','start_time':'18:00','end_time':'19:00'}
            state['tools'].append(name)
            return httpx.Response(200,json=response([call(name=name,arguments=json.dumps(args))]))
        if '多事项规划' in system:
            state['planning']+=1
            assert 'tools' not in payload and not payload.get('stream')
            plan=dict(schema_version=1,decision='execute',reason_code='independent_tasks',tasks=[
                dict(intent=k,agent_id=k+'_agent',request_excerpt=q,objective=q,depends_on=[])
                for k,q in [('venue',question.split('，')[0]),('billing',question.split('并')[1])]])
            return httpx.Response(200,json=completion(json.dumps(plan,ensure_ascii=False),'stop'))
        state['classification']+=1
        return httpx.Response(200,json=completion(json.dumps({'scores':{'general':.01,'knowledge':.01,'venue':.96,'billing':.96},'needs_clarification':False}),'stop'))
    model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app=create_app(cfg,llm=model)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
            yield client,app,cid,state,question


async def send(campus):
    client,_,cid,_,question=campus
    return events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message=question,answer_mode='auto')))


@pytest.mark.parametrize('answer_fail',[False,True])
async def test_real_agents_tools_sql_sse_and_independent_confirmation(campus,answer_fail):
    client,app,cid,state,_=campus
    state['answer_fail']=answer_fail
    records=await send(campus)
    assert records[-1]['type']=='done',records
    assert records[-1]['answer_status']==('partial_answer' if answer_fail else 'pending_confirmation')
    previews=(await client.get('/api/v1/business/previews',params={'conversation_id':cid})).json()['data']
    assert len(previews)==2 and len(records[-1]['preview_ids'])==2
    assert (await client.get('/api/v1/bills')).json()['data']==[]
    assert (await client.get('/api/v1/reservations')).json()['data']==[]
    snapshot=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
    tasks=snapshot['assistant_message']['metadata']['orchestration']['tasks']
    assert tasks[1]['status']==('failed' if answer_fail else 'completed') and len(tasks[1]['preview_ids'])==1
    calls=snapshot['assistant_message']['tool_calls']
    assert {c['task_id'] for c in calls}=={'t1','t2'} and all(c['status']=='succeeded' for c in calls)
    from app.core.errors import AppError
    with pytest.raises(AppError):
        await app.state.repo.validate_agent_previews('demo-user',cid,records[0]['run_id'],'billing_agent',
            tasks[1]['preview_ids'],[c['tool_call_id'] for c in calls],task_id='t1')
    for preview in previews:
        endpoint='reservations' if preview['kind']=='reservation' else 'bills'
        body=confirmation(preview,key='multi-confirm-'+preview['preview_id'])
        denied=await client.post('/api/v1/'+endpoint+'/confirm',json=body,headers={'X-Demo-User-Id':'other'})
        assert denied.status_code==404
        first=await client.post('/api/v1/'+endpoint+'/confirm',json=body)
        repeat=await client.post('/api/v1/'+endpoint+'/confirm',json=body)
        assert first.status_code==repeat.status_code==200
        assert len((await client.get('/api/v1/'+endpoint)).json()['data'])==1
    assert state['planning']==state['classification']==1
    assert sorted(state['tools'])==['preview_bill','preview_reservation']
    async with app.state.database.session() as session:
        assert await session.scalar(text('select count(*) from chat_runs'))==1
        assert await session.scalar(text('select count(*) from messages'))==2
