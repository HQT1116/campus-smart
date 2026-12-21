"""ASGI lifecycle with real SQL and injected external boundaries, no paid calls."""
import json
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select
from app.main import create_app
from app.models.chat import Message
from app.models.memory import MemoryRecord
from app.schemas.memory import PreferenceCandidate
from test_memory_repository import memory_settings,seed
from test_memory_compaction import Extraction,Embedding,Vector
from test_auto_chat import Model,events
from test_migrations import migrate
from test_memory_profiles import ProfileExtraction,archive


async def test_chat_archives_once_then_cross_conversation_recall_and_forget(tmp_path):
    url=f'sqlite+aiosqlite:///{tmp_path / "integration.db"}'
    migrate(url,'upgrade','head')
    cfg=memory_settings(mysql_url=url)
    class RankedVector(Vector):
        async def query(self,vector,owner_key,kinds,limit):
            candidates=await super().query(vector,owner_key,kinds,100)
            return sorted(candidates,key=lambda r:self.records[r['id']]['kind']!='preference')[:limit]
    extraction,embedding,vector=Extraction(),Embedding(),RankedVector()
    class Recall:
        calls=0
        async def decide(self,request):
            self.calls+=1
            assert request.history==[] or all('曾咨询过' not in r['content'] for r in request.history)
            return {'kind':'search','arguments':{'query':'过去的校园场馆和运动偏好'}} if not request.observations else {'kind':'continue'}
    recall=Recall();model=Model();prompts=[]
    original=model.stream
    async def capture(messages):
        prompts.append(messages)
        async for chunk in original(messages): yield chunk
    model.stream=capture
    profile=ProfileExtraction(key='preferred_sport',value='羽毛球')
    app=create_app(cfg,llm=model,memory_extraction=extraction,memory_embedding=embedding,memory_vector=vector,memory_recall=recall,memory_profile_extraction=profile)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            await archive(app.state.repo,app.state.memory_repo,cfg,4,user='demo-user',embedding=embedding,vector=vector)
            context=await seed(app.state.repo,7,user='demo-user')
            first_id=(await app.state.memory_repo.working_messages('demo-user',context.conversation_id,100,oldest=True))[0].id
            extraction.preferences=[PreferenceCandidate(preference_key='preferred_sport',value='羽毛球',basis='explicit',confidence=.95,source_message_ids=[first_id])]
            response=await client.post('/api/v1/chat/stream',json=dict(conversation_id=context.conversation_id,client_request_id=str(uuid4()),message='第八轮'))
            records=events(response)
            assert records[-1]['type']=='done',records
            assert extraction.calls==1
            assert (await app.state.repo.state('demo-user',context.conversation_id))['working_archived_through_seq']==5
            assert len(await app.state.memory_repo.working_messages('demo-user',context.conversation_id,100))==11
            activity=[r for r in records if r['type']=='memory_status']
            assert any(r['memory_activity']['operation']=='compact' for r in activity)
            assert any(r['memory_activity']['operation']=='profile' for r in activity)
            assert len(profile.calls)==1 and len(profile.calls[0][0])==25
            assert all('text' not in r['memory_activity'] and 'query' not in r['memory_activity'] for r in activity)
            assert not any('羽毛球' in p['content'] for p in prompts[0])
            cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
            response=await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message='之前有什么偏好？'))
            assert events(response)[-1]['type']=='done'
            assert any('羽毛球' in p['content'] for p in prompts[-1])
            assert sum(p['content']=='之前有什么偏好？' for p in prompts[-1])==1
            page=(await client.get('/api/v1/memories')).json()['data']
            preference=next(r for r in page['items'] if r['kind']=='preference')
            assert (await client.get('/api/v1/memories/'+preference['id'],headers={'X-Demo-User-Id':'other'})).status_code==404
            deleted=await client.request('DELETE','/api/v1/memories/'+preference['id'],headers={'Idempotency-Key':str(uuid4())},json={'expected_version':1})
            assert deleted.status_code==200
            # Stale vector record intentionally retained; SQL must prevent future delivery.
            assert preference['id'] in vector.records
            response=await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message='重新查找偏好'))
            assert events(response)[-1]['type']=='done'
            recall_block=next(p['content'] for p in prompts[-1] if '私人历史资料' in p['content'])
            assert '羽毛球' not in recall_block
            count=recall.calls;embedded=len(embedding.texts)
            snapshot=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
            assert snapshot['assistant_message']['memory_activity']
            await client.get('/api/v1/conversations/'+cid+'/messages')
            await client.get('/api/v1/memories')
            assert (recall.calls,len(embedding.texts))==(count,embedded)


async def test_memory_api_validates_schema_and_management_failures(tmp_path):
    url=f'sqlite+aiosqlite:///{tmp_path / "api.db"}';migrate(url,'upgrade','head')
    embedding,vector=Embedding(),Vector()
    app=create_app(memory_settings(mysql_url=url),llm=Model(),memory_extraction=Extraction(),memory_embedding=embedding,memory_vector=vector,
        memory_recall=type('Recall',(),{'decide':lambda _:None})())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as c:
            path='/api/v1/memories/preferences/answer_length';headers={'Idempotency-Key':str(uuid4())}
            for body in ({'value':'invalid','expected_version':0},{'value':'concise','expected_version':0,'user_id':'other'}):
                assert (await c.patch(path,headers=headers,json=body)).status_code==400
            response=await c.patch(path,headers=headers,json={'value':'concise','expected_version':0})
            assert response.status_code==200
            custom=await c.patch('/api/v1/memories/preferences/learning_style',headers={'Idempotency-Key':str(uuid4())},
                json={'value':'先给示例','expected_version':0})
            assert custom.status_code==200 and custom.json()['data']['preference_key']=='learning_style'
            assert (await c.get('/api/v1/memories/'+custom.json()['data']['id'],headers={'X-Demo-User-Id':'other'})).status_code==404
            for key in ('api_key','bad-key'):
                assert (await c.patch('/api/v1/memories/preferences/'+key,headers={'Idempotency-Key':str(uuid4())},json={'value':'x','expected_version':0})).status_code==400
            assert (await c.patch(path,headers={'Idempotency-Key':str(uuid4())},json={'value':'detailed','expected_version':0})).status_code==409
            embedding.fail=True
            failed=await c.patch(path,headers={'Idempotency-Key':str(uuid4())},json={'value':'detailed','expected_version':1})
            assert failed.status_code==503
            assert (await c.get('/api/v1/memories/'+response.json()['data']['id'])).json()['data']['value']=='concise'


async def test_tools_chat_remains_usable_when_compaction_failed_and_working_history_exceeds_budget(tmp_path):
    from app.adapters.llm import OpenAIModel
    from app.core.errors import AppError
    from test_llm import completion, chunk, sse
    from test_tool_model import response, call
    from app.services.run_budget import current_prepared_memory
    url=f'sqlite+aiosqlite:///{tmp_path / "context.db"}'
    migrate(url,'upgrade','head')
    cfg=memory_settings(mysql_url=url,agent_enabled=True)
    requests=[]
    class FailedExtraction:
        async def extract(self, *args):
            raise AppError('MEMORY_EXTRACTION_INVALID','模型结构化结果未通过校验。',503)
    class Recall:
        async def decide(self,request): return {'kind':'continue'}
    def handler(request):
        body=json.loads(request.content);requests.append(body)
        # The actual model boundary receives a complete, bounded request even
        # though SQL/frozen working memory still contain the full backlog.
        size=len(json.dumps({'messages':body['messages'],'tools':body.get('tools',[])},ensure_ascii=False).encode())
        assert size<=cfg.input_budget
        assert len(current_prepared_memory.get()[3].rows)==cfg.memory_max_messages
        assert sum(m.get('content')=='查场馆' for m in body['messages'])==1
        if body.get('stream'):
            assert any(m['role']=='tool' for m in body['messages'])
            return httpx.Response(200,headers={'content-type':'text/event-stream'},
                content=sse(chunk({'content':'模拟场馆查询结果。'}),chunk({},'stop')).encode())
        if any(m['role']=='tool' for m in body['messages']):
            return httpx.Response(200,json=completion('可以回答','stop'))
        return httpx.Response(200,json=response([call()]))
    model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app=create_app(cfg,llm=model,memory_extraction=FailedExtraction(),memory_embedding=Embedding(),memory_vector=Vector(),memory_recall=Recall())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            cid=(await app.state.repo.create('demo-user','多轮容量'))['conversation_id']
            for i in range(9):
                ids=await app.state.repo.accept('demo-user',cid,str(uuid4()),f'旧问题{i}'+'x'*100,'tools')
                await app.state.repo.start('demo-user',cid,ids['run_id'])
                await app.state.repo.finish('demo-user',cid,ids['run_id'],f'旧回答{i}'+'答'*380,'completed')
            result=await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message='查场馆',answer_mode='tools'))
            records=events(result)
            assert records[-1]['type']=='done',records
            assert len(requests)==3
            assert any(e['type']=='memory_status' and e['memory_activity']['error_code']=='MEMORY_EXTRACTION_INVALID' for e in records)
            state=await app.state.repo.state('demo-user',cid)
            assert state['working_archived_through_seq']==0
            assert len(await app.state.memory_repo.working_messages('demo-user',cid,100))==20
