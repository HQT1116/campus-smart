"""Opt-in regression using disposable schemas, never the configured application DB."""
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

ROOT=Path(__file__).resolve().parents[2]


@pytest.mark.skipif(not os.getenv('TEST_MYSQL_MIGRATION_URL'),reason='TEST_MYSQL_MIGRATION_URL not configured')
@pytest.mark.parametrize('partial',[False,True])
async def test_mysql_step_migration_matches_legacy_collation_and_can_resume(partial):
    source=make_url(os.environ['TEST_MYSQL_MIGRATION_URL'])
    name='campus_migration_'+uuid4().hex[:12]+'_test'
    assert source.get_backend_name()=='mysql' and source.database!=name
    admin=create_async_engine(source.set(database='information_schema'))
    target=create_async_engine(source.set(database=name))
    created=False
    def migrate(*args):
        env={**os.environ,'MYSQL_URL':source.set(database=name).render_as_string(hide_password=False)}
        result=subprocess.run([sys.executable,'-s','-m','alembic','-c',str(ROOT/'backend/alembic.ini'),*args],
            cwd=ROOT,env=env,capture_output=True)
        assert result.returncode==0,'isolated Alembic migration failed'
    try:
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE DATABASE {name} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci'))
        created=True
        migrate('upgrade','0005_tool_task_id')
        if partial:
            async with target.begin() as connection:
                await connection.execute(text('ALTER TABLE tool_calls ADD COLUMN step_no INTEGER NULL'))
                await connection.execute(text('CREATE INDEX ix_tool_run_task_step ON tool_calls(run_id,task_id,step_no,created_at,id)'))
        migrate('upgrade','head')
        async with target.connect() as connection:
            assert await connection.scalar(text('SELECT version_num FROM alembic_version'))=='0008_profile_memory'
            rows=(await connection.execute(text("SELECT TABLE_NAME,COLUMN_NAME,COLLATION_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=:db AND (TABLE_NAME='chat_runs' AND COLUMN_NAME IN ('id','conversation_id') OR TABLE_NAME='agent_steps' AND COLUMN_NAME IN ('run_id','conversation_id'))"),dict(db=name))).all()
            assert len(rows)==4 and {row[2] for row in rows}=={'utf8mb4_bin'}
            assert await connection.scalar(text("SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS WHERE TABLE_SCHEMA=:db AND TABLE_NAME='agent_steps' AND CONSTRAINT_TYPE='FOREIGN KEY'"),dict(db=name))==1
            assert await connection.scalar(text('SELECT COUNT(*) FROM venues'))==2
        migrate('downgrade','0005_tool_task_id')
        migrate('upgrade','head')
    finally:
        await target.dispose()
        if created:
            assert name.startswith('campus_migration_') and name.endswith('_test') and source.database!=name
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP DATABASE {name}'))
        await admin.dispose()
