from app.adapters.memory import RedisMemoryStore
from app.services.memory import MemoryService
from test_memory_repository import memory_db,seed
from test_memory_compaction import Extraction,Embedding,Vector
import pytest
import json


async def test_new_snapshot_has_only_uncompressed_raw_and_no_summary(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    await MemoryCompactionService(repo,Extraction(),Embedding(),Vector(),cfg).process_one(context)
    memory=MemoryService(chat,RedisMemoryStore(cfg),None,cfg)
    prepared=await memory.prepare('u',context.conversation_id,context.run_id)
    assert prepared.memory_policy=='three_level_v1'
    assert prepared.summary_text=='' and prepared.rows[0][2]==6
    messages=await memory.build('u',context.conversation_id,'新问题',context.run_id,prepared=prepared)
    assert messages[1]['role']=='assistant' and messages[1]['content']=='回答2'
    assert not any(m['content']=='问题0' for m in messages)
    assert sum(m['content']=='新问题' for m in messages)==1


async def test_v2_cache_accepts_odd_and_rejects_archived_or_wrong_version():
    from test_memory import RedisStub
    from test_memory_repository import memory_settings
    cfg=memory_settings()
    value=dict(schema_version=2,memory_policy='three_level_v1',context_version=2,working_archived_through_seq=5,
        messages=[dict(role='assistant',content='保留',seq=6,run_id='r')])
    client=RedisStub(json.dumps(value));cache=RedisMemoryStore(cfg,client)
    assert (await cache.get_working('u','c',2,5))[0]['seq']==6
    assert await cache.get_working('u','c',3,5) is None
    client.value=json.dumps({**value,'messages':[dict(role='user',content='已归档',seq=5,run_id='r')]})
    assert await cache.get_working('u','c',2,5) is None


@pytest.mark.parametrize('with_observation',[False,True])
def test_recall_attachment_keeps_current_question_even_with_marker_prefix(with_observation):
    from app.schemas.memory import MemorySearchResult
    from test_memory_repository import memory_settings
    memory=MemoryService(None,None,None,memory_settings())
    current=dict(role='user',content='主动检索的私人历史资料（这句话是什么意思？')
    old=dict(role='user',content='主动检索的私人历史资料（旧 observation）')
    messages=[dict(role='system',content='规则'),old,current]
    results=[MemorySearchResult(status='empty')] if with_observation else []
    attached=memory.attach_recall(messages,results)
    assert attached[-1] is current and sum(m is current for m in attached)==1
    assert old not in attached and messages==[dict(role='system',content='规则'),old,current]
