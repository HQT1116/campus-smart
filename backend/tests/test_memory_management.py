from uuid import uuid4
import pytest
from app.core.errors import AppError
from app.services.memory_management import MemoryManagementService
from test_memory_repository import memory_db
from test_memory_compaction import Embedding,Vector
from test_memory_compaction import Extraction


async def test_manual_edit_dedup_idempotency_delete_and_index_failure(memory_db):
    cfg,db,chat,repo=memory_db
    embedding,vector=Embedding(),Vector()
    service=MemoryManagementService(repo,embedding,vector,cfg)
    key=str(uuid4())
    first=await service.edit('u','answer_length','concise',0,key)
    assert first['record_version']==1
    assert await service.edit('u','answer_length','concise',0,key)==first
    before=len(embedding.texts)
    same=await service.edit('u','answer_length','concise',1,str(uuid4()))
    assert same['id']==first['id'] and len(embedding.texts)==before
    embedding.fail=True
    with pytest.raises(AppError): await service.edit('u','answer_length','detailed',1,str(uuid4()))
    assert (await repo.detail('u',first['id']))['value']=='concise'
    with pytest.raises(AppError) as error: await service.delete('other',first['id'],1,str(uuid4()))
    assert error.value.status==404
    deletion_key=str(uuid4())
    await service.delete('u',first['id'],1,deletion_key)
    assert (await service.delete('u',first['id'],1,deletion_key))['status']=='deleted'
    assert (await repo.list_records('u',None,1,20))['items']==[]
    with pytest.raises(AppError): await repo.detail('u',first['id'])


async def test_memory_list_scopes_episodes_to_conversation_but_keeps_preferences_global(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    cfg,db,chat,repo=memory_db
    first=await __import__('test_memory_repository').seed(chat,8)
    second=await __import__('test_memory_repository').seed(chat,8)
    service=MemoryCompactionService(repo,Extraction(),Embedding(),Vector(),cfg)
    assert (await service.process_one(first)).status=='committed'
    assert (await service.process_one(second)).status=='committed'
    preference=await MemoryManagementService(repo,Embedding(),Vector(),cfg).edit('u','answer_length','concise',0,str(uuid4()))
    scoped=await repo.list_records('u',None,1,20,first.conversation_id)
    assert {row['kind'] for row in scoped['items']}=={'episodic','preference'}
    assert all(row['kind']=='preference' or row['source_conversation_id']==first.conversation_id for row in scoped['items'])
    assert all(row['source_conversation_id']!=second.conversation_id for row in scoped['items'] if row['kind']=='episodic')
