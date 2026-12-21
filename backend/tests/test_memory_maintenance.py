from datetime import timedelta
from sqlalchemy import select
from app.models.memory import MemoryRecord
from app.models.chat import utcnow
from app.services.memory_management import MemoryManagementService
from test_memory_repository import memory_db,seed
from test_memory_compaction import Extraction,Embedding,Vector


async def test_expiration_invalidates_sql_before_cleanup_and_clears_private_body(memory_db):
    cfg,db,chat,repo=memory_db;embedding,vector=Embedding(),Vector()
    service=MemoryManagementService(repo,embedding,vector,cfg)
    from uuid import uuid4
    row=await service.edit('u','answer_length','concise',0,str(uuid4()))
    async with db.session() as s,s.begin():
        record=await s.get(MemoryRecord,row['id']);record.expires_at=utcnow()-timedelta(seconds=1)
    assert await repo.expire_records(10)==1
    assert not (await repo.list_records('u',None,1,20))['items']
    for op in await repo.cleanup_operations(10):
        await vector.delete(repo.owner_key(op['user_id']),[op['record_id']])
        await repo.complete_cleanup(op['operation_id'])
    assert not vector.records
    async with db.session() as s:
        record=await s.get(MemoryRecord,row['id'])
        assert record.text=='' and record.value is None and record.status=='expired'


async def test_due_tasks_are_bounded_and_read_only(memory_db):
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    rows=await repo.due_compactions(1)
    assert len(rows)==1 and rows[0]['conversation_id']==context.conversation_id
    assert len(await repo.working_messages('u',context.conversation_id,100))==16
    assert await repo.repair_records(10)==[]


async def test_episode_cleanup_clears_compaction_draft_but_preserves_chat_history(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    from app.models.memory import MemoryCompaction
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    embedding,vector=Embedding(),Vector()
    assert (await MemoryCompactionService(repo,Extraction(),embedding,vector,cfg).process_one(context)).status=='committed'
    async with db.session() as s,s.begin():
        record=await s.scalar(select(MemoryRecord));record.expires_at=utcnow()-timedelta(seconds=1)
    assert await repo.expire_records(10)==1
    for op in await repo.cleanup_operations(10):
        await vector.delete(repo.owner_key(op['user_id']),[op['record_id']])
        await repo.complete_cleanup(op['operation_id'])
    async with db.session() as s:
        record=await s.scalar(select(MemoryRecord));task=await s.get(MemoryCompaction,record.compaction_id)
        assert record.text=='' and not record.source_message_ids and task.draft is None
    assert len(await chat.completed('u',context.conversation_id,0,100))==16
