import json
from uuid import uuid4

import httpx
import pytest

from app.adapters.llm import OpenAIModel
from app.core.config import Settings
from app.main import create_app
from app.models.chat import Base
from test_llm import completion, chunk, sse
from test_tool_model import response, call


@pytest.fixture
async def campus(tmp_path):
    settings = Settings(_env_file=None, mysql_url=f'sqlite+aiosqlite:///{tmp_path / "campus.db"}',
        agent_enabled=True, llm_model='fake', llm_base_url='https://llm.invalid/v1', llm_api_key='fake')
    requests = []
    def handler(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if payload.get('stream'):
            assert any(m['role'] == 'tool' for m in payload['messages'])
            return httpx.Response(200, headers={'content-type':'text/event-stream'},
                content=sse(chunk({'content':'模拟查询：东区体育馆可用。'}), chunk({}, 'stop')).encode())
        if any(m['role'] == 'tool' for m in payload['messages']):
            return httpx.Response(200, json=completion('可以回答', 'stop'))
        return httpx.Response(200, json=response([call()]))
    model = OpenAIModel(settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app = create_app(settings, llm=model)
    async with app.state.database.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            cid = (await client.post('/api/v1/conversations', json={})).json()['data']['conversation_id']
            yield client, app, cid, requests


async def send(client, cid, key=None):
    return await client.post('/api/v1/chat/stream', json={'conversation_id':cid,
        'client_request_id':key or str(uuid4()), 'message':'查场馆', 'answer_mode':'tools'})


def events(result):
    return [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith('data: ')]


async def test_tools_mode_runs_function_protocol_and_restores_safe_history(campus):
    client, app, cid, requests = campus
    key = str(uuid4())
    result = await send(client, cid, key)
    assert result.status_code == 200
    records = events(result)
    assert [r['type'] for r in records] == ['accepted','tool_start','tool_result','message_delta','done']
    assert records[2]['status'] == 'succeeded' and records[2]['tool_call_id'] == records[1]['tool_call_id']
    assert 'items' not in records[2] and 'arguments' not in records[1]
    rid = records[0]['run_id']
    snapshot = (await client.get('/api/v1/chat/runs/' + rid)).json()['data']
    assert snapshot['status'] == 'completed'
    assert snapshot['assistant_message']['tool_calls'][0]['status'] == 'succeeded'
    history = (await client.get(f'/api/v1/conversations/{cid}/messages')).json()['data']['items']
    assert history[-1]['tool_calls'] == snapshot['assistant_message']['tool_calls']
    assert (await client.get('/api/v1/chat/runs/' + rid, headers={'X-Demo-User-Id':'other'})).status_code == 404
    duplicate = await send(client, cid, key)
    assert duplicate.status_code == 409 and len(requests) == 3


async def test_tool_failure_stream_contains_result_then_error_without_success(campus):
    client, app, cid, _ = campus
    from app.schemas.tools import ToolDecision, ToolRequest
    async def malicious(messages, definitions):
        return ToolDecision(calls=[ToolRequest(id='bad',name='confirm_bill',arguments={})])
    app.state.chat.model.decide_tools = malicious
    records = events(await send(client, cid))
    assert [e['type'] for e in records] == ['accepted','tool_start','tool_result','error']
    assert records[-1]['code'] == 'TOOL_NOT_ALLOWED'
    snapshot = (await client.get('/api/v1/chat/runs/' + records[0]['run_id'])).json()['data']
    assert snapshot['status'] == 'failed' and snapshot['assistant_message']['tool_calls'][0]['status'] == 'blocked'


async def test_disabled_tool_mode_rejects_before_acceptance(campus):
    client, app, cid, requests = campus
    app.state.settings.agent_enabled = False
    result = await send(client, cid)
    assert result.status_code == 503 and result.json()['error']['code'] == 'AGENT_NOT_CONFIGURED'
    assert requests == []


async def test_recovery_marks_unfinished_audit_interrupted_without_replay(campus):
    client, app, cid, requests = campus
    from app.schemas.tools import ToolContext
    ids = await app.state.repo.accept('demo-user',cid,str(uuid4()),'query','tools')
    await app.state.repo.start('demo-user',cid,ids['run_id'])
    context = ToolContext(user_id='demo-user',conversation_id=cid,run_id=ids['run_id'])
    await app.state.tool_repo.start(context,'list_bills',{'fields':[],'bytes':2})
    await app.state.repo.finish('demo-user',cid,ids['run_id'],'','interrupted')
    await app.state.tool_repo.recover()
    snapshot = (await client.get('/api/v1/chat/runs/' + ids['run_id'])).json()['data']
    assert snapshot['assistant_message']['tool_calls'][0]['status'] == 'interrupted' and not requests


async def test_history_and_snapshot_recover_tools_with_one_database_connection(tmp_path):
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.adapters.database import Database
    from app.repositories.chat import ChatRepository
    cfg = Settings(_env_file=None,mysql_url=f'sqlite+aiosqlite:///{tmp_path / "pool.db"}')
    db = Database('')
    db.engine = create_async_engine(cfg.mysql_url,pool_size=1,max_overflow=0,pool_timeout=0.05)
    db.sessions = async_sessionmaker(db.engine,expire_on_commit=False)
    try:
        async with db.engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        repo = ChatRepository(db,cfg)
        cid = (await repo.create('alice','query'))['conversation_id']
        ids = await repo.accept('alice',cid,str(uuid4()),'query')
        assert (await repo.history('alice',cid,10))['items'][-1]['tool_calls'] == []
        assert (await repo.snapshot('alice',ids['run_id']))['assistant_message']['tool_calls'] == []
    finally:
        await db.close()
