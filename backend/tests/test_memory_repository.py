from time import monotonic
from uuid import uuid4
import pytest
from sqlalchemy import select, func
from app.core.config import Settings
from app.adapters.database import Database
from app.repositories.chat import ChatRepository
from app.models.chat import Base, Message
from app.schemas.agent import AgentContext


def memory_settings(**kwargs):
    return Settings(_env_file=None,three_level_memory_enabled=True,llm_base_url='https://llm.invalid',
        llm_api_key='fake',llm_model='test',embedding_base_url='https://embed.invalid',
        embedding_api_key='fake',embedding_model='embed',embedding_dimensions=2,**kwargs)


@pytest.fixture
async def memory_db(tmp_path):
    from app.repositories.memory import MemoryRepository
    cfg=memory_settings(mysql_url=f'sqlite+aiosqlite:///{tmp_path / "memory.db"}')
    db=Database(cfg.mysql_url)
    chat=ChatRepository(db,cfg)
    repo=MemoryRepository(db,chat,cfg)
    chat.memory_repo=repo
    async with db.engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)
    yield cfg,db,chat,repo
    await db.close()


async def seed(chat,count=8,user='u',cid=None):
    cid=cid or (await chat.create(user,'记忆测试'))['conversation_id']
    for i in range(count):
        ids=await chat.accept(user,cid,str(uuid4()),f'问题{i}')
        await chat.start(user,cid,ids['run_id'])
        await chat.finish(user,cid,ids['run_id'],f'回答{i}','completed')
    return AgentContext(user_id=user,message='当前问题',deadline=monotonic()+120,
        **{k:ids[k] for k in ('conversation_id','run_id','user_message_id','assistant_message_id')})


async def test_exact_sources_claim_cas_and_foreign_access(memory_db):
    cfg,db,chat,repo=memory_db
    context=await seed(chat)
    claim=await repo.claim('u',context.conversation_id,'worker')
    assert [x.seq for x in claim.messages]==[1,2,3,4,5]
    assert await repo.claim('u',context.conversation_id,'other') is None
    from app.core.errors import AppError
    with pytest.raises(AppError) as error: await repo.claim('other',context.conversation_id,'bad')
    assert error.value.status==404
    assert not await repo.commit_archive(claim)
    assert len(await repo.working_messages('u',context.conversation_id,100))==16


async def test_migration_adds_memory_and_preserves_legacy(tmp_path):
    from test_migrations import migrate
    import sqlite3
    path=tmp_path/'migration.db'; url=f'sqlite+aiosqlite:///{path}'
    migrate(url,'upgrade','0006_agent_steps')
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO conversations (id,user_id,title,next_message_seq,context_version,summary_through_seq,created_at,updated_at) VALUES ('old','u','old',1,0,0,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)")
    migrate(url,'upgrade','head')
    with sqlite3.connect(path) as conn:
        assert conn.execute('select memory_policy,working_archived_through_seq from conversations').fetchone()==('legacy_v1',0)
        assert conn.execute('select version_num from alembic_version').fetchone()[0]=='0008_profile_memory'
    migrate(url,'downgrade','0006_agent_steps')


def test_memory_migration_can_resume_and_rejects_conflicting_constraints(tmp_path):
    from test_migrations import migrate
    import sqlite3,subprocess
    path=tmp_path/'reentry.db';url=f'sqlite+aiosqlite:///{path}'
    migrate(url,'upgrade','0007_three_level_memory')
    with sqlite3.connect(path) as conn:
        conn.execute('DROP INDEX ix_memory_audit_run')
        conn.execute("UPDATE alembic_version SET version_num='0006_agent_steps'")
    migrate(url,'upgrade','0007_three_level_memory')
    with sqlite3.connect(path) as conn:
        assert conn.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0007_three_level_memory'
        conn.execute('DROP TABLE memory_operations')
        conn.execute("UPDATE alembic_version SET version_num='0006_agent_steps'")
    migrate(url,'upgrade','0007_three_level_memory')
    with sqlite3.connect(path) as conn:
        conn.execute('ALTER TABLE memory_operations ADD COLUMN unexpected INTEGER')
        conn.execute("UPDATE alembic_version SET version_num='0006_agent_steps'")
    with pytest.raises(subprocess.CalledProcessError): migrate(url,'upgrade','head')
