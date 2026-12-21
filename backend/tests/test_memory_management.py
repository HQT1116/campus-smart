from uuid import uuid4
import pytest
from app.core.errors import AppError
from app.services.memory_management import MemoryManagementService
from test_memory_repository import memory_db
from test_memory_compaction import Embedding,Vector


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
