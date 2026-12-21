import pytest
from sqlalchemy import select,func
from app.models.chat import Message
from test_memory_repository import memory_db,seed


class Extraction:
    def __init__(self): self.calls=0;self.preferences=[]
    async def extract(self,messages,source_ids,existing_preferences):
        from app.schemas.memory import CompactionDraft
        self.calls+=1
        return CompactionDraft(summary='曾咨询过校园场馆，尚未预约。',source_message_ids=list(source_ids),preferences=self.preferences)


class Embedding:
    def __init__(self): self.fail=False;self.texts=[]
    async def embed(self,texts):
        self.texts.extend(texts)
        if self.fail: raise RuntimeError('external unavailable')
        return [[1.,0.] for _ in texts]


class Vector:
    def __init__(self): self.records={};self.fail=False
    async def upsert(self,records,vectors):
        if self.fail: raise RuntimeError('unavailable')
        self.records.update({r['id']:dict(r) for r in records})
    async def verify(self,records): return all(r['id'] in self.records for r in records)
    async def query(self,vector,owner_key,kinds,limit):
        return [dict(id=r['id'],distance=.1,content_hash=r['content_hash'],record_version=r['record_version'])
            for r in self.records.values() if r['owner_key']==owner_key and r['kind'] in kinds][:limit]
    async def delete(self,owner_key,ids):
        for key in ids: self.records.pop(key,None)


async def test_archive_only_after_index_success_and_reuse_extraction(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    from app.models.memory import MemoryRecord
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    extraction,embedding,vector=Extraction(),Embedding(),Vector()
    service=MemoryCompactionService(repo,extraction,embedding,vector,cfg)
    embedding.fail=True
    assert (await service.process_one(context)).status=='failed'
    assert len(await repo.working_messages('u',context.conversation_id,100))==16
    await repo.reset_retry('u',context.conversation_id)
    embedding.fail=False
    assert (await service.process_one(context)).status=='committed'
    assert extraction.calls==1
    working=await repo.working_messages('u',context.conversation_id,100)
    assert len(working)==11 and working[0].seq==6 and working[0].role=='assistant'
    async with db.session() as session:
        assert await session.scalar(select(func.count()).select_from(Message))==16
        records=list((await session.scalars(select(MemoryRecord))).all())
        assert len(records)==1 and records[0].status=='active'
    assert (await service.process_one(context)).status=='skipped'


async def test_episode_batches_do_not_write_profile_candidates(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    from app.models.memory import MemoryRecord
    from app.schemas.memory import PreferenceCandidate
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    extraction,embedding,vector=Extraction(),Embedding(),Vector()
    source=(await repo.working_messages('u',context.conversation_id,100,oldest=True))[0].id
    extraction.preferences=[PreferenceCandidate(preference_key='preferred_sport',value='羽毛球',basis='explicit',confidence=.95,source_message_ids=[source])]
    service=MemoryCompactionService(repo,extraction,embedding,vector,cfg)
    assert (await service.process_one(context)).status=='committed'
    context=await seed(chat,2,cid=context.conversation_id)
    source=next(m.id for m in await repo.working_messages('u',context.conversation_id,100,oldest=True) if m.role=='user')
    extraction.preferences=[PreferenceCandidate(preference_key='preferred_sport',value=' 羽毛球 ',basis='explicit',confidence=.99,source_message_ids=[source])]
    assert (await service.process_one(context)).status=='committed'
    async with db.session() as session:
        preferences=list((await session.scalars(select(MemoryRecord).where(MemoryRecord.kind=='preference'))).all())
        assert preferences==[]
    assert sum('preferred_sport' in text for text in embedding.texts)==0


async def test_large_backlog_enqueues_next_fixed_batch_without_processing_it(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    cfg,db,chat,repo=memory_db;context=await seed(chat,20)
    extraction=Extraction()
    service=MemoryCompactionService(repo,extraction,Embedding(),Vector(),cfg)
    assert (await service.process_one(context)).status=='committed'
    assert extraction.calls==1
    assert len(await repo.working_messages('u',context.conversation_id,100))==35
    due=await repo.due_compactions(10)
    assert len(due)==1
    assert (await service.process_one(context)).status=='committed'
    assert extraction.calls==2
    assert len(await repo.working_messages('u',context.conversation_id,100))==30


async def test_pre_answer_maintenance_preserves_final_time_and_model_allowance(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    from app.services.run_budget import current_budget,RunBudgetState
    from time import monotonic
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    extraction=Extraction()
    service=MemoryCompactionService(repo,extraction,Embedding(),Vector(),cfg)
    near_deadline=context.model_copy(update={'deadline':monotonic()+cfg.orchestration_finalize_reserve_seconds/2})
    assert (await service.process_one(near_deadline,reserve_final=True)).status=='deferred'
    budget=RunBudgetState(12,8,context.deadline);budget.llm_calls=10
    token=current_budget.set(budget)
    try:
        assert (await service.process_one(context,reserve_final=True)).status=='deferred'
    finally: current_budget.reset(token)
    assert extraction.calls==0
    assert len(await repo.working_messages('u',context.conversation_id,100))==16


@pytest.mark.parametrize('reason,expected', [
    ('summary','MEMORY_EXTRACTION_SUMMARY_LIMIT'),
    ('source','MEMORY_EXTRACTION_SOURCE_INVALID'),
    ('schema','MEMORY_EXTRACTION_SCHEMA_INVALID'),
])
async def test_extraction_limits_keep_source_and_persist_specific_failure(memory_db,reason,expected):
    from app.services.memory_compaction import MemoryCompactionService
    from app.schemas.memory import CompactionDraft
    from app.models.memory import MemoryCompaction,MemoryAccessAudit
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    class InvalidExtraction:
        async def extract(self,messages,source_ids,existing_preferences):
            if reason=='schema': return {'summary':'invalid-fields'}
            return CompactionDraft(summary='摘'*180 if reason=='summary' else '简短摘要。',
                source_message_ids=list(source_ids) if reason=='summary' else ['foreign'],preferences=[])
    embedding,vector=Embedding(),Vector()
    outcome=await MemoryCompactionService(repo,InvalidExtraction(),embedding,vector,cfg).process_one(context)
    assert outcome.status=='failed' and outcome.error_code==expected
    assert (await chat.state('u',context.conversation_id))['working_archived_through_seq']==0
    assert len(await repo.working_messages('u',context.conversation_id,100))==16
    assert not embedding.texts and not vector.records
    async with db.session() as session:
        task=await session.scalar(select(MemoryCompaction))
        audit=await session.scalar(select(MemoryAccessAudit))
        assert task.error_code==audit.error_code==expected
        assert task.phase=='pending' and task.draft is None
