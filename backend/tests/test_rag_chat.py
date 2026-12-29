import hashlib
import json
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from app.main import create_app
from app.core.config import Settings
from app.core.errors import AppError
from app.adapters.llm import ModelChunk


class Rag:
    def __init__(self):
        self.calls = 0
        self.items = [{"id": str(uuid4()), "document_id": str(uuid4()), "version_id": str(uuid4()),
            "version": 1, "title": "体育馆规则", "heading_path": ["预约"],
            "content": "体育馆需要提前一天预约。", "content_hash": "abc",
            "line_start": 2, "line_end": 2, "source_url": None}]
        self.error = None
    async def retrieve(self, query, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return {"status": "matched" if self.items else "no_evidence", "revision": 3,
            "items": self.items, "degraded_steps": []}


class Model:
    def __init__(self):
        self.inputs = []
        self.answer = "需要提前一天预约。[S1]"
    async def stream(self, messages):
        self.inputs.append(messages)
        yield ModelChunk(content=self.answer)
        yield ModelChunk(finish_reason="stop")
    async def summarize(self, messages):
        return "用户咨询预约规则"


@pytest.fixture
async def setup(tmp_path):
    settings = Settings(_env_file=None, mysql_url=f"sqlite+aiosqlite:///{tmp_path / 'chat.db'}")
    model, rag = Model(), Rag()
    app = create_app(settings, llm=model, rag=rag)
    from app.models.chat import Base
    async with app.state.database.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            cid = (await client.post('/api/v1/conversations', json={})).json()['data']['conversation_id']
            yield client, model, rag, app, cid


def records(response):
    return [json.loads(x[6:]) for x in response.text.splitlines() if x.startswith('data: ')]


async def send(client, cid, mode='knowledge', key=None):
    return await client.post('/api/v1/chat/stream', json={"conversation_id":cid,
        "client_request_id":key or str(uuid4()),"message":"预约需要提前多久？","answer_mode":mode})


async def test_knowledge_sources_persist_and_recover(setup):
    client, model, rag, app, cid = setup
    response = await send(client,cid)
    assert response.status_code == 200
    events = records(response)
    assert [e['type'] for e in events] == ['accepted','retrieval_result','message_delta','done']
    assert events[1]['sources'][0]['source_id'] == 'S1'
    assert events[-1]['cited_source_ids'] == ['S1']
    assert sum(m['content'] == '预约需要提前多久？' for m in model.inputs[-1]) == 1
    assert any('体育馆需要提前一天预约' in m['content'] for m in model.inputs[-1])
    snapshot = (await client.get('/api/v1/chat/runs/'+events[0]['run_id'])).json()['data']
    metadata = snapshot['assistant_message']['metadata']
    assert metadata['sources'] == events[1]['sources']
    assert metadata['cited_source_ids'] == ['S1']
    history = (await client.get(f'/api/v1/conversations/{cid}/messages')).json()['data']['items']
    assert history[-1]['metadata'] == metadata


async def test_real_chat_reads_section_before_answer_and_saves_expanded_sources(setup):
    client,model,base,app,cid=setup
    from test_knowledge_reading import chunk
    from app.services.knowledge_reading import KnowledgeReadingService
    base.items=[chunk(1,content='完整实施步骤')]
    calls=[]
    async def read(arguments):
        calls.append(arguments)
        return dict(document_id='d',version_id='v',knowledge_base_revision=3,
            items=[chunk(0,content='方案背景'),chunk(1,content='完整实施步骤')],
            total=2,next_offset=2,has_more=False,truncated=False)
    base.read=read
    # create_app already wraps the injected RAG for every knowledge consumer.
    assert isinstance(app.state.chat.rag,KnowledgeReadingService)
    result=records(await send(client,cid))
    assert result[-1]['type']=='done' and calls[0]['mode']=='section'
    assert any('完整实施步骤' in m['content'] for m in model.inputs[-1])
    assert '阅读范围' in model.inputs[-1][0]['content']
    snapshot=await app.state.repo.snapshot('demo-user',result[0]['run_id'])
    assert len(snapshot['assistant_message']['metadata']['sources'])==2


async def test_followup_search_resolves_saved_document_even_without_llm_rewrite(setup):
    client,model,rag,app,cid=setup
    assert not app.state.settings.rag_rewrite_enabled
    await send(client,cid)
    queries=[]
    original=rag.retrieve
    async def capture(query,**kwargs):
        queries.append(query)
        return await original(query,**kwargs)
    rag.retrieve=capture
    response=await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,
        client_request_id=str(uuid4()),message='这个具体怎么实施？',answer_mode='knowledge'))
    assert records(response)[-1]['type']=='done'
    assert '体育馆规则' in queries[0] and '这个具体怎么实施' in queries[0]


async def test_no_evidence_does_not_call_answer_model(setup):
    client,model,rag,app,cid=setup
    rag.items=[]
    events=records(await send(client,cid))
    assert events[-1]['type']=='done'
    assert events[-1]['answer_status']=='insufficient_evidence'
    assert model.inputs==[]


@pytest.mark.parametrize('answer',['提前一天。[S99]','提前一天。'])
async def test_invalid_citations_fail_without_done(setup,answer):
    client,model,rag,app,cid=setup
    model.answer=answer
    events=records(await send(client,cid))
    assert events[-1]['type']=='error' and events[-1]['code']=='RAG_CITATION_INVALID'
    snapshot=await app.state.repo.snapshot('demo-user',events[0]['run_id'])
    assert snapshot['status']=='failed' and snapshot['assistant_message']['metadata']['sources']


async def test_dependency_failure_is_explained_after_bounded_attempts(setup):
    client,model,rag,app,cid=setup
    rag.error=AppError('EMBEDDING_TIMEOUT','向量服务超时',503)
    events=records(await send(client,cid))
    assert events[-1]['type']=='done' and events[-1]['answer_status']=='insufficient_evidence'
    assert '向量服务超时' in ''.join(e.get('content','') for e in events)
    assert rag.calls==3 and model.inputs==[]


async def test_modes_are_in_idempotency_and_permission_checked_before_retrieval(setup):
    client,model,rag,app,cid=setup
    key=str(uuid4())
    await send(client,cid,'chat',key)
    conflict=await send(client,cid,'knowledge',key)
    assert conflict.status_code==409 and conflict.json()['error']['code']=='IDEMPOTENCY_CONFLICT'
    other=await client.post('/api/v1/chat/stream',headers={'X-Demo-User-Id':'other'},json={
        'conversation_id':cid,'client_request_id':str(uuid4()),'message':'查询','answer_mode':'knowledge'})
    assert other.status_code==404 and rag.calls==0


async def test_old_chat_hash_remains_compatible(setup):
    from app.models.chat import ChatRun
    client,model,rag,app,cid=setup
    key=str(uuid4())
    events=records(await send(client,cid,'chat',key))
    async with app.state.database.session() as s,s.begin():
        run=await s.get(ChatRun,events[0]['run_id'])
        run.payload_hash_version=1
        run.payload_hash=hashlib.sha256((cid+'\0'+'预约需要提前多久？').encode()).hexdigest()
    assert (await send(client,cid,'chat',key)).json()['error']['code']=='CHAT_REQUEST_FINISHED'
    assert (await send(client,cid,'knowledge',key)).json()['error']['code']=='IDEMPOTENCY_CONFLICT'


async def test_disabled_rag_rejects_knowledge_before_accepting(tmp_path):
    app=create_app(Settings(_env_file=None,mysql_url=f"sqlite+aiosqlite:///{tmp_path/'c.db'}"),llm=Model())
    from app.models.chat import Base
    async with app.state.database.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
            cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
            response=await send(client,cid)
            assert response.status_code==503 and response.json()['error']['code']=='RAG_NOT_CONFIGURED'
            assert (await client.get(f'/api/v1/conversations/{cid}/messages')).json()['data']['items']==[]


async def test_sources_use_publication_boundary_and_authentication(setup):
    client,model,rag,app,cid=setup
    rag.items[0]['content_hash']=hashlib.sha256(rag.items[0]['content'].encode()).hexdigest()
    class Sources:
        async def chunk(self,id):
            if id != rag.items[0]['id']:
                raise AppError('KNOWLEDGE_NOT_FOUND','资料不存在',404)
            return {**rag.items[0],'chunk_id':id,'version_status':'retired','internal_path':'secret-path'}
    app.state.knowledge_repo=Sources()
    result=await client.get('/api/v1/knowledge/chunks/'+rag.items[0]['id'])
    assert result.status_code==200 and result.json()['data']['version_status']=='retired'
    assert 'internal_path' not in result.text
    rag.items[0]['content']='tampered original'
    corrupt=await client.get('/api/v1/knowledge/chunks/'+rag.items[0]['id'])
    assert corrupt.status_code==503 and corrupt.json()['error']['code']=='KNOWLEDGE_INDEX_INCONSISTENT'
    assert (await client.get('/api/v1/knowledge/chunks/'+str(uuid4()))).status_code==404
    app.state.settings.app_env='production'
    assert (await client.get('/api/v1/knowledge/chunks/'+rag.items[0]['id'])).status_code==401


async def test_final_rag_commit_ack_loss_recovers_sources(setup):
    client,model,rag,app,cid=setup
    original=app.state.repo.finish
    async def ambiguous(*args,**kwargs):
        await original(*args,**kwargs)
        raise ConnectionError('commit ack lost')
    app.state.repo.finish=ambiguous
    events=records(await send(client,cid))
    assert events[-1]['type']=='done' and events[-1]['cited_source_ids']==['S1']


async def test_stop_after_retrieval_preserves_sources_without_success(setup):
    client,model,rag,app,cid=setup
    ids=await app.state.chat.accept('demo-user',cid,str(uuid4()),'预约','knowledge')
    stream=app.state.chat.events('demo-user',ids,'预约','r')
    assert 'accepted' in await anext(stream)
    assert 'retrieval_result' in await anext(stream)
    await stream.aclose()
    snapshot=await app.state.repo.snapshot('demo-user',ids['run_id'])
    assert snapshot['status']=='interrupted'
    assert snapshot['assistant_message']['metadata']['sources']


async def test_knowledge_budget_keeps_current_and_whole_evidence(setup):
    client,model,rag,app,cid=setup
    app.state.settings.rag_context_max_tokens=100
    events=records(await send(client,cid))
    assert events[-1]['answer_status']=='insufficient_evidence'
    assert not model.inputs


async def test_malformed_source_schema_does_not_reach_model(setup):
    client,model,rag,app,cid=setup
    rag.items[0]['heading_path']='not-a-list'
    events=records(await send(client,cid))
    assert events[-1]['type']=='error' and events[-1]['code']=='KNOWLEDGE_INDEX_INCONSISTENT'
    assert not model.inputs


async def test_final_budget_can_select_short_candidate_after_top_k(setup):
    client,model,rag,app,cid=setup
    original=rag.items[0]
    rag.items=[{**original,'id':str(uuid4()),'content':'long '*1000} for _ in range(5)]+[original,{**original,'id':str(uuid4())}]
    app.state.settings.rag_top_k=1
    events=records(await send(client,cid))
    assert events[-1]['answer_status']=='answered'
    assert len(events[1]['sources'])==1
    assert events[1]['sources'][0]['chunk_id']==original['id']


@pytest.mark.parametrize('fields',[{'rag_chunk_overlap_chars':500},{'rag_dense_top_n':2},
    {'rag_max_cosine_distance':float('nan')},{'rag_enabled':True}])
def test_rag_configuration_rejects_invalid_limits(fields):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Settings(_env_file=None,**fields)


async def test_rewrite_receives_only_owned_completed_history_and_clarification_skips_model(setup):
    client, model, rag, app, cid = setup
    await send(client, cid, 'chat')
    app.state.settings.rag_rewrite_enabled = True
    captured = []
    async def retrieve(query, *, history):
        captured.extend(history)
        return {'revision': 3, 'items': [], 'needs_clarification': True, 'degraded_steps': ['rewrite_unavailable']}
    rag.retrieve = retrieve
    model.inputs.clear()
    events = records(await send(client, cid))
    assert captured[0]['role'] == 'user' and captured[0]['content'] == '预约需要提前多久？'
    assert len(captured) == 2
    assert events[1]['needs_clarification'] is True
    assert '具体' in events[2]['content']
    assert model.inputs == []
    history = (await client.get(f'/api/v1/conversations/{cid}/messages')).json()['data']['items']
    assert history[-1]['metadata']['degraded_steps'] == ['rewrite_unavailable']


async def test_neighbor_without_selected_seed_is_not_added_to_prompt(setup):
    client, model, rag, app, cid = setup
    app.state.settings.rag_neighbors_enabled = True
    seed = {**rag.items[0], 'content': 'long '*5000}
    neighbor = {**rag.items[0], 'id': str(uuid4()), 'neighbor_of': seed['id']}
    rag.items = [seed, neighbor]
    events = records(await send(client, cid))
    assert events[-1]['answer_status'] == 'insufficient_evidence'
    assert not model.inputs
