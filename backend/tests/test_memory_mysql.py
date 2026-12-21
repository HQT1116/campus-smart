"""Disposable schema only; no application data or configured schema mutations."""
import asyncio
import os
from pathlib import Path
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from app.adapters.database import Database
from app.repositories.chat import ChatRepository
from app.repositories.memory import MemoryRepository
from app.services.memory_management import MemoryManagementService
from test_memory_repository import memory_settings,seed
from test_memory_compaction import Extraction,Embedding,Vector
from test_migrations import migrate


@pytest.mark.skipif(not os.getenv('TEST_MYSQL_MIGRATION_URL'),reason='TEST_MYSQL_MIGRATION_URL not configured')
@pytest.mark.parametrize('partial',[False,True])
async def test_real_mysql_memory_migration_compaction_and_user_lock(partial):
    source=make_url(os.environ['TEST_MYSQL_MIGRATION_URL'])
    name='campus_memory_'+uuid4().hex[:12]+'_test'
    assert source.get_backend_name()=='mysql' and name!=source.database
    admin=create_async_engine(source.set(database='information_schema'))
    target_url=source.set(database=name).render_as_string(hide_password=False)
    db=None;created=False
    try:
        async with admin.begin() as c: await c.execute(text(f'CREATE DATABASE {name} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci'))
        created=True
        migrate(target_url,'upgrade','0006_agent_steps')
        db=Database(target_url)
        if partial:
            migrate(target_url,'upgrade','0007_three_level_memory')
            async with db.engine.begin() as c:
                await c.execute(text("UPDATE alembic_version SET version_num='0006_agent_steps'"))
                await c.execute(text('DROP INDEX ix_memory_audit_run ON memory_access_audits'))
        migrate(target_url,'upgrade','head')
        cfg=memory_settings(mysql_url=target_url)
        chat=ChatRepository(db,cfg);repo=MemoryRepository(db,chat,cfg);chat.memory_repo=repo
        context=await seed(chat)
        from app.services.memory_compaction import MemoryCompactionService
        assert (await MemoryCompactionService(repo,Extraction(),Embedding(),Vector(),cfg).process_one(context)).status=='committed'
        assert len(await repo.working_messages('u',context.conversation_id,100))==11
        service=MemoryManagementService(repo,Embedding(),Vector(),cfg)
        results=await asyncio.gather(service.edit('new-user','answer_length','concise',0,str(uuid4())),
            service.edit('new-user','answer_length','detailed',0,str(uuid4())),return_exceptions=True)
        assert sum(isinstance(r,dict) for r in results)==1
        async with db.engine.connect() as c:
            assert await c.scalar(text('SELECT version_num FROM alembic_version'))=='0008_profile_memory'
            assert await c.scalar(text("SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS WHERE TABLE_SCHEMA=:db AND TABLE_NAME='memory_compactions' AND CONSTRAINT_TYPE='FOREIGN KEY'"),{'db':name})==3
        migrate(target_url,'downgrade','0006_agent_steps')
        migrate(target_url,'upgrade','head')
    finally:
        if db: await db.close()
        if created:
            assert name.startswith('campus_memory_') and name.endswith('_test') and name!=source.database
            async with admin.begin() as c: await c.execute(text(f'DROP DATABASE {name}'))
        await admin.dispose()
