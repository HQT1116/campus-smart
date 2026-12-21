"""Profile cadence uses real SQL; only model and vector boundaries are injected."""
from uuid import uuid4
import pytest
from sqlalchemy import select
from test_memory_repository import memory_db,seed
from test_memory_compaction import Extraction,Embedding,Vector


async def archive(chat,repo,cfg,count=5,user='u',embedding=None,vector=None):
    from app.services.memory_compaction import MemoryCompactionService
    service=MemoryCompactionService(repo,Extraction(),embedding or Embedding(),vector or Vector(),cfg)
    contexts=[]
    for _ in range(count):
        context=await seed(chat,user=user)
        assert (await service.process_one(context)).status=='committed'
        contexts.append(context)
    return contexts


class ProfileExtraction:
    def __init__(self,key='learning_style',value='先给示例再解释',empty=False):
        self.key,self.value,self.empty=key,value,empty
        self.calls=[]
    async def extract(self,messages,source_ids,existing_preferences):
        self.calls.append((messages,source_ids,existing_preferences))
        return {'preferences':[] if self.empty else [dict(preference_key=self.key,value=self.value,
            basis='explicit',confidence=.95,source_message_ids=[next(m.id for m in messages if m.role=='user')])]}


async def test_episode_compaction_never_extracts_profile_from_legacy_candidates(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    from app.schemas.memory import PreferenceCandidate
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    extraction=Extraction()
    first=(await repo.working_messages('u',context.conversation_id,100,oldest=True))[0]
    extraction.preferences=[PreferenceCandidate(preference_key='preferred_sport',value='羽毛球',basis='explicit',confidence=.95,source_message_ids=[first.id])]
    assert (await MemoryCompactionService(repo,extraction,Embedding(),Vector(),cfg).process_one(context)).status=='committed'
    assert await repo.existing_preferences('u')=={}


async def test_fifth_successful_episode_schedules_one_cross_conversation_profile(memory_db):
    cfg,db,chat,repo=memory_db
    contexts=await archive(chat,repo,cfg,4)
    assert await repo.profiles.claim('u',str(uuid4())) is None
    contexts+=await archive(chat,repo,cfg,1)
    claim=await repo.profiles.claim('u',str(uuid4()))
    assert claim is not None and len(claim.messages)==25
    assert len(set(claim.source_ids))==25
    assert await repo.profiles.claim('u',str(uuid4())) is None
    assert await repo.profiles.claim('other',str(uuid4())) is None
    from app.models.memory import MemoryProfileJob
    async with db.session() as s:
        jobs=list((await s.scalars(select(MemoryProfileJob))).all())
        assert len(jobs)==1 and len(jobs[0].compaction_ids)==5


async def test_profile_custom_key_empty_dedup_and_failure_resume(memory_db):
    from app.services.memory_profiles import MemoryProfileService
    cfg,db,chat,repo=memory_db
    embedding,vector=Embedding(),Vector()
    contexts=await archive(chat,repo,cfg,embedding=embedding,vector=vector)
    extraction=ProfileExtraction()
    service=MemoryProfileService(repo,extraction,embedding,vector,cfg)
    embedding.fail=True
    assert (await service.process_one(contexts[-1])).status=='failed'
    for c in contexts: assert (await chat.state('u',c.conversation_id))['working_archived_through_seq']==5
    assert await repo.existing_preferences('u')=={}
    await repo.profiles.reset_retry('u');embedding.fail=False
    assert (await service.process_one(contexts[-1])).status=='committed'
    assert len(extraction.calls)==1
    assert await repo.existing_preferences('u')=={'learning_style':'先给示例再解释'}
    indexed_attempts=embedding.texts.count('learning_style: 先给示例再解释')
    more=await archive(chat,repo,cfg,embedding=embedding,vector=vector)
    assert (await service.process_one(more[-1])).status=='committed'
    assert extraction.calls[-1][2]=={'learning_style':'先给示例再解释'}
    assert embedding.texts.count('learning_style: 先给示例再解释')==indexed_attempts
    empty=ProfileExtraction(empty=True)
    more=await archive(chat,repo,cfg)
    assert (await MemoryProfileService(repo,empty,embedding,vector,cfg).process_one(more[-1])).status=='committed'
    assert (await service.process_one(more[-1])).status=='skipped'


@pytest.mark.parametrize('key,value,valid',[('learning_style','先给示例',True),('preferred_editor','VS Code',True),
    ('preferred_book_name','算法导论',True),('keyboard_layout','QWERTY',True),
    ('answer_length','verbose',False),('api_key','secret',False),('unsafe/path','value',False),('x'*65,'value',False)])
def test_open_preference_keys_keep_validation(key,value,valid):
    from app.services.memory_preferences import valid_value
    assert valid_value(key,value) is valid


async def test_profile_manual_edit_forget_and_foreign_claim_win(memory_db):
    from app.services.memory_management import MemoryManagementService
    from app.schemas.memory import ProfileDraft
    from app.core.errors import AppError
    cfg,db,chat,repo=memory_db
    contexts=await archive(chat,repo,cfg)
    claim=await repo.profiles.claim('u',str(uuid4()))
    candidate=await ProfileExtraction().extract(claim.messages,claim.source_ids,{})
    from dataclasses import replace
    with pytest.raises(AppError): await repo.profiles.save_extracted(replace(claim,user_id='other'),ProfileDraft.model_validate(candidate))
    await repo.profiles.save_extracted(claim,ProfileDraft.model_validate(candidate))
    embedding,vector=Embedding(),Vector()
    staged=await repo.profiles.staged_records(claim)
    await vector.upsert(staged,await embedding.embed([r['text'] for r in staged]))
    manual=MemoryManagementService(repo,embedding,vector,cfg)
    row=await manual.edit('u','learning_style','先说明概念',0,str(uuid4()))
    await manual.delete('u',row['id'],row['record_version'],str(uuid4()))
    await repo.profiles.mark_indexed(claim)
    assert await repo.profiles.commit(claim)==0
    assert await repo.existing_preferences('u')=={}
    assert any(op['record_id']==staged[0]['id'] for op in await repo.cleanup_operations(10))


@pytest.mark.parametrize('mode',['foreign','assistant','confidence','same'])
async def test_profile_rejects_unsupported_evidence_without_vector_writes(memory_db,mode):
    from app.services.memory_profiles import MemoryProfileService
    from app.services.memory_management import MemoryManagementService
    cfg,db,chat,repo=memory_db
    contexts=await archive(chat,repo,cfg);embedding,vector=Embedding(),Vector()
    if mode=='same': await MemoryManagementService(repo,embedding,vector,cfg).edit('u','learning_style','先给示例再解释',0,str(uuid4()))
    before=len(embedding.texts)
    class Invalid(ProfileExtraction):
        async def extract(self,messages,source_ids,existing_preferences):
            raw=await super().extract(messages,source_ids,existing_preferences);candidate=raw['preferences'][0]
            if mode=='foreign': candidate['source_message_ids']=['foreign']
            if mode=='assistant': candidate['source_message_ids']=[next(m.id for m in messages if m.role=='assistant')]
            if mode=='confidence': candidate['confidence']=.2
            return raw
    assert (await MemoryProfileService(repo,Invalid(),embedding,vector,cfg).process_one(contexts[-1])).status=='committed'
    assert len(embedding.texts)==before


async def test_profile_defers_for_parent_budget_and_bootstraps_existing_batches(memory_db):
    from app.services.memory_profiles import MemoryProfileService
    from app.models.memory import MemoryCompaction,MemoryProfileJob
    from app.services.run_budget import current_budget,RunBudgetState
    from time import monotonic
    cfg,db,chat,repo=memory_db;contexts=await archive(chat,repo,cfg)
    async with db.session() as s,s.begin():
        for batch in (await s.scalars(select(MemoryCompaction))).all(): batch.profile_job_id=None
        await s.flush()
        for job in (await s.scalars(select(MemoryProfileJob))).all(): await s.delete(job)
    due=await repo.profiles.due_users(1)
    assert [r['user_id'] for r in due]==['u']
    extraction=ProfileExtraction(empty=True);service=MemoryProfileService(repo,extraction,Embedding(),Vector(),cfg)
    budget=RunBudgetState(1,1,monotonic()+60);budget.llm_calls=1;token=current_budget.set(budget)
    try: assert (await service.process_one(contexts[-1])).status=='deferred'
    finally: current_budget.reset(token)
    assert not extraction.calls
    assert (await service.process_one(contexts[-1])).status=='committed'
    assert len(extraction.calls)==1


def test_profile_migration_preserves_existing_data_and_resumes(tmp_path):
    import sqlite3
    from test_migrations import migrate
    path=tmp_path/'profile-migration.db';url=f'sqlite+aiosqlite:///{path}'
    migrate(url,'upgrade','0007_three_level_memory')
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO memory_user_states VALUES ('u',7,'{}')")
    migrate(url,'upgrade','head')
    with sqlite3.connect(path) as conn:
        assert conn.execute('SELECT revision FROM memory_user_states').fetchone()==(7,)
        conn.execute("UPDATE alembic_version SET version_num='0007_three_level_memory'")
    migrate(url,'upgrade','head')
    migrate(url,'downgrade','0007_three_level_memory')
    with sqlite3.connect(path) as conn:
        assert conn.execute('SELECT revision FROM memory_user_states').fetchone()==(7,)
        assert 'profile_job_id' not in {r[1] for r in conn.execute('PRAGMA table_info(memory_records)')}
async def test_profile_model_failure_backoff_blocked_and_cancellation_preserve_episodes(memory_db):
    import asyncio
    from datetime import timedelta
    from app.models.chat import utcnow
    from app.models.memory import MemoryProfileJob,MemoryCompaction
    from app.services.memory_profiles import MemoryProfileService
    from app.core.errors import AppError
    cfg,db,chat,repo=memory_db;contexts=await archive(chat,repo,cfg)
    class Fails:
        async def extract(self,*args): raise AppError('MEMORY_PROFILE_OUTPUT_TRUNCATED','safe',503)
    service=MemoryProfileService(repo,Fails(),Embedding(),Vector(),cfg)
    for attempt in range(1,4):
        assert (await service.process_one(contexts[-1])).error_code=='MEMORY_PROFILE_OUTPUT_TRUNCATED'
        assert (await service.process_one(contexts[-1])).status=='skipped'
        async with db.session() as s,s.begin():
            job=await s.scalar(select(MemoryProfileJob))
            assert job.attempt_count==attempt and job.error_code=='MEMORY_PROFILE_OUTPUT_TRUNCATED'
            if attempt==3: assert job.phase=='blocked'
            job.next_attempt_at=utcnow()-timedelta(seconds=1)
    await repo.profiles.reset_retry('u')
    class Cancels:
        async def extract(self,*args): raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await MemoryProfileService(repo,Cancels(),Embedding(),Vector(),cfg).process_one(contexts[-1])
    async with db.session() as s:
        job=await s.scalar(select(MemoryProfileJob))
        assert job.error_code=='MEMORY_INTERRUPTED' and job.claim_token is None
        assert all(b.phase=='committed' for b in (await s.scalars(select(MemoryCompaction))).all())


async def test_profile_source_mutation_is_blocked_before_model(memory_db):
    from app.models.memory import MemoryProfileJob,MemoryCompaction
    from app.models.chat import Message
    from app.services.memory_profiles import MemoryProfileService
    cfg,db,chat,repo=memory_db;contexts=await archive(chat,repo,cfg)
    async with db.session() as s,s.begin():
        batch=await s.scalar(select(MemoryCompaction))
        message=await s.get(Message,batch.source_message_ids[0]);message.content='来源已更改'
    extraction=ProfileExtraction()
    assert (await MemoryProfileService(repo,extraction,Embedding(),Vector(),cfg).process_one(contexts[-1])).status=='skipped'
    assert not extraction.calls
    async with db.session() as s:
        job=await s.scalar(select(MemoryProfileJob))
        assert job.phase=='blocked' and job.error_code=='MEMORY_PROFILE_SOURCE_CHANGED'
async def test_profile_cli_dry_run_is_read_only_and_never_constructs_paid_adapters(memory_db,monkeypatch):
    from app.cli import memory as cli
    from app.models.memory import MemoryProfileJob
    cfg,db,chat,repo=memory_db;await archive(chat,repo,cfg)
    def unexpected(*args,**kwargs): raise AssertionError('dry run must not construct paid or vector adapters')
    for name in ('OpenAIModel','OpenAIEmbedding','PrivateMemoryVectorStore'): monkeypatch.setattr(cli,name,unexpected)
    args=cli.parser().parse_args(['process-profiles','--user-id','u','--dry-run'])
    assert await cli.execute(args,cfg)=={'dry_run':True,'eligible':1}
    async with db.session() as s:
        job=await s.scalar(select(MemoryProfileJob))
        assert job.phase=='pending' and job.attempt_count==0
