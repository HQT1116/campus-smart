import os
from uuid import uuid4
import pytest
from test_memory_repository import memory_settings
from test_memory_repository import memory_db,seed


async def test_real_chroma_private_documents_owner_filters_and_delete(tmp_path):
    from app.adapters.private_memory import PrivateMemoryVectorStore
    cfg=memory_settings(memory_chroma_persist_dir=tmp_path/'private')
    store=PrivateMemoryVectorStore(cfg)
    def record(identity,owner,text): return dict(id=identity,owner_key=owner,kind='episodic',text=text,record_version=1,content_hash='hash-'+identity)
    a,b=record('a','owner-a','历史甲'),record('b','owner-b','历史乙')
    try:
        assert await store.query([1.,0.],'owner-a',['episodic'],12)==[]
        await store.upsert([a],[[1.,0.]])
        await store.upsert([b],[[1.,0.]])
        assert await store.verify([a])
        assert [r['id'] for r in await store.query([1.,0.],'owner-a',['episodic'],12)]==['a']
        raw=await store._call(lambda:store._collection().get(ids=['a'],where=store.where('owner-a'),include=['documents']))
        assert raw['documents']==['历史甲']
        await store.delete('owner-b',['a'])
        assert await store.verify([a])
        await store.delete('owner-a',['a'])
        assert await store.query([1.,0.],'owner-a',['episodic'],12)==[]
    finally: await store.close()


async def test_compacted_episode_persists_then_active_recall_checks_sql_owner_and_deletion(memory_db,tmp_path):
    import json
    from time import monotonic
    import httpx
    from app.adapters.private_memory import PrivateMemoryVectorStore
    from app.adapters.llm import OpenAIModel
    from app.adapters.memory_recall import MemoryRecallModel
    from app.services.memory_compaction import MemoryCompactionService
    from app.services.memory_search import MemorySearchService,RecallController
    from app.services.memory_management import MemoryManagementService
    from app.services.run_budget import current_budget,RunBudgetState
    from app.schemas.orchestration import PreparedMemory
    from app.models.chat import Message
    from sqlalchemy import select,func
    from test_memory_compaction import Extraction,Embedding
    from test_llm import completion
    cfg,db,chat,repo=memory_db
    cfg=cfg.model_copy(update={'memory_chroma_persist_dir':tmp_path/'private'})
    context=await seed(chat);embedding=Embedding();store=PrivateMemoryVectorStore(cfg)
    try:
        assert (await MemoryCompactionService(repo,Extraction(),embedding,store,cfg).process_one(context)).status=='committed'
    finally: await store.close()
    reopened=PrivateMemoryVectorStore(cfg)
    def handler(request):
        body=json.loads(request.content);payload=json.loads(body['messages'][1]['content'])
        # The model boundary only receives a past episode after its own search.
        assert payload['history']==[]
        result={'kind':'continue'} if payload['observations'] else {'kind':'search','arguments':{'query':'以前咨询过什么场馆？'}}
        return httpx.Response(200,json=completion(json.dumps(result,ensure_ascii=False),'stop'))
    transport=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    token=current_budget.set(RunBudgetState(12,8,monotonic()+60))
    try:
        prepared=PreparedMemory(0,'',(),memory_policy='three_level_v1',user_memory_revision=await repo.revision('u'))
        search=MemorySearchService(repo,embedding,reopened,cfg)
        recalled=await RecallController(MemoryRecallModel(transport,cfg),search,cfg).recall(context,'general_agent',prepared)
        assert len(recalled)==1 and recalled[0].status=='matched'
        hit=recalled[0].items[0]
        assert hit.text=='曾咨询过校园场馆，尚未预约。' and len(hit.source_message_ids)==5
        assert current_budget.get().memory_calls==1 and current_budget.get().llm_calls==2
        candidates=await reopened.query([1.,0.],repo.owner_key('u'),['episodic'],12)
        assert await repo.resolve_hits('foreign',candidates,prepared.user_memory_revision)==[]
        await MemoryManagementService(repo,embedding,reopened,cfg).delete('u',hit.memory_id,1,str(uuid4()))
        # Stale vectors remain until cleanup; SQL withdrawal takes effect now.
        assert await reopened.query([1.,0.],repo.owner_key('u'),['episodic'],12)
        assert (await search.revalidate(context,recalled,prepared))[0].items==[]
        async with db.session() as s: assert await s.scalar(select(func.count()).select_from(Message))==16
    finally:
        current_budget.reset(token);await transport.close();await reopened.close()


@pytest.mark.parametrize('document',[None,'已损坏的摘要'])
async def test_corrupt_private_document_blocks_archive_then_recovers_without_reextraction(memory_db,tmp_path,document):
    from app.adapters.private_memory import PrivateMemoryVectorStore
    from app.services.memory_compaction import MemoryCompactionService
    from test_memory_compaction import Extraction,Embedding
    cfg,db,chat,repo=memory_db
    cfg=cfg.model_copy(update={'memory_chroma_persist_dir':tmp_path/'private'})
    context=await seed(chat)
    class CorruptStore(PrivateMemoryVectorStore):
        corrupt=True
        async def upsert(self,records,vectors):
            await super().upsert(records,vectors)
            if self.corrupt:
                def damage():
                    collection=self._collection()
                    for record,vector in zip(records,vectors):
                        raw=collection.get(ids=[record['id']],include=['metadatas'])
                        collection.delete(ids=[record['id']])
                        args=dict(ids=[record['id']],embeddings=[vector],metadatas=raw['metadatas'])
                        if document is not None: args['documents']=[document]
                        collection.upsert(**args)
                await self._call(damage)
    store=CorruptStore(cfg);extraction=Extraction()
    service=MemoryCompactionService(repo,extraction,Embedding(),store,cfg)
    try:
        outcome=await service.process_one(context)
        assert outcome.status=='failed' and outcome.error_code=='MEMORY_INDEX_INCONSISTENT'
        assert (await chat.state('u',context.conversation_id))['working_archived_through_seq']==0
        assert len(await repo.working_messages('u',context.conversation_id,100))==16
        await repo.reset_retry('u',context.conversation_id);store.corrupt=False
        assert (await service.process_one(context)).status=='committed'
        assert extraction.calls==1
        assert len(await repo.working_messages('u',context.conversation_id,100))==11
    finally: await store.close()


@pytest.mark.skipif(not os.getenv('TEST_REDIS_URL'),reason='TEST_REDIS_URL not configured')
async def test_real_redis_v2_odd_boundary_version_and_ttl():
    from app.adapters.memory import RedisMemoryStore
    cfg=memory_settings(redis_url=os.environ['TEST_REDIS_URL'])
    store=RedisMemoryStore(cfg);cid='test-memory-'+uuid4().hex
    state=dict(context_version=2,working_archived_through_seq=5)
    rows=[dict(role='assistant',content='remaining',seq=6,run_id='r')]
    try:
        await store.put_working('test-user',cid,state,rows)
        assert await store.get_working('test-user',cid,2,5)==rows
        await store.put_working('test-user',cid,dict(context_version=1,working_archived_through_seq=0),[])
        assert await store.get_working('test-user',cid,2,5)==rows
        assert await store.get_working('test-user',cid,2,0) is None
        assert 0<await store.client.ttl(store.working_key('test-user',cid))<=cfg.memory_ttl_seconds
    finally:
        await store.client.delete(store.working_key('test-user',cid))
        await store.close()
async def test_profile_open_category_persists_in_real_private_chroma(memory_db,tmp_path):
    from app.adapters.private_memory import PrivateMemoryVectorStore
    from app.services.memory_profiles import MemoryProfileService
    from test_memory_profiles import archive,ProfileExtraction
    from test_memory_compaction import Embedding
    cfg,db,chat,repo=memory_db
    cfg=cfg.model_copy(update={'memory_chroma_persist_dir':tmp_path/'profile-private'})
    embedding=Embedding();store=PrivateMemoryVectorStore(cfg)
    try:
        contexts=await archive(chat,repo,cfg,embedding=embedding,vector=store)
        assert (await MemoryProfileService(repo,ProfileExtraction(),embedding,store,cfg).process_one(contexts[-1])).status=='committed'
        rows=await repo.repair_records(20,user='u')
        preference=next(r for r in rows if r['kind']=='preference')
        assert preference['text']=='learning_style: 先给示例再解释'
        assert await store.verify([preference])
        candidates=await store.query([1.,0.],repo.owner_key('u'),['preference'],3)
        hits=await repo.resolve_hits('u',candidates,await repo.revision('u'))
        assert len(hits)==1 and hits[0].text=='learning_style: 先给示例再解释'
        assert await store.query([1.,0.],repo.owner_key('other'),['preference'],3)==[]
    finally: await store.close()
