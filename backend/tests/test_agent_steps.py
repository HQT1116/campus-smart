import sqlite3
from time import monotonic
import pytest
from test_migrations import migrate
from test_tools import tools
from app.core.errors import AppError
from app.schemas.agent import AgentContext
from app.schemas.agent_runtime import TaskAssignment
from app.schemas.planner_loop import TaskSnapshotV4,RoundSnapshot
from app.repositories.agent_steps import AgentStepRepository
from test_planner_loop_service import initial_state


def test_step_migration_is_reversible_and_preserves_legacy_audits(tmp_path):
    path = tmp_path/'steps.db'
    url = f'sqlite+aiosqlite:///{path}'
    migrate(url,'upgrade','0005_tool_task_id')
    migrate(url,'upgrade','head')
    with sqlite3.connect(path) as db:
        assert 'step_no' in {r[1] for r in db.execute('pragma table_info(tool_calls)')}
        assert 'agent_steps' in {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
    migrate(url,'downgrade','0005_tool_task_id')
    with sqlite3.connect(path) as db:
        assert 'step_no' not in {r[1] for r in db.execute('pragma table_info(tool_calls)')}
    migrate(url,'upgrade','head')


@pytest.mark.parametrize('stage',['column','index','table','complete'])
def test_step_migration_resumes_after_partial_ddl_was_committed(tmp_path,stage):
    path=tmp_path/'partial_steps.db'
    url=f'sqlite+aiosqlite:///{path}'
    migrate(url,'upgrade','0005_tool_task_id')
    if stage in ('table','complete'):
        migrate(url,'upgrade','0006_agent_steps')
        with sqlite3.connect(path) as db:
            if stage=='table': db.execute('DROP INDEX ix_agent_step_run')
            db.execute("UPDATE alembic_version SET version_num='0005_tool_task_id'")
    else:
        with sqlite3.connect(path) as db:
            db.execute('ALTER TABLE tool_calls ADD COLUMN step_no INTEGER NULL')
            if stage=='index': db.execute('CREATE INDEX ix_tool_run_task_step ON tool_calls(run_id,task_id,step_no,created_at,id)')
    migrate(url,'upgrade','head')
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0008_profile_memory'
        assert db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='agent_steps'").fetchone()[0]==1


def test_step_migration_does_not_silently_accept_conflicting_existing_column(tmp_path):
    import subprocess
    path=tmp_path/'conflicting_steps.db'
    url=f'sqlite+aiosqlite:///{path}'
    migrate(url,'upgrade','0005_tool_task_id')
    with sqlite3.connect(path) as db:
        db.execute('ALTER TABLE tool_calls ADD COLUMN step_no TEXT NULL')
    with pytest.raises(subprocess.CalledProcessError) as error:
        migrate(url,'upgrade','head')
    assert 'Unexpected existing tool_calls.step_no' in error.value.stderr


async def test_step_owner_live_membership_uniqueness_and_recovery(tools):
    executor,scope,emit,events,adapter,tool_audit,repo=tools
    audit=AgentStepRepository(repo.db,repo)
    ctx=AgentContext(**scope.model_dump(exclude={'task_id'}),user_message_id='u',assistant_message_id='a',message='查询',deadline=monotonic()+60)
    with pytest.raises(AppError): await audit.start(ctx,'t1',1,dict(kind='tool',name='list_venues'))
    state=initial_state().model_dump()
    assignment=TaskAssignment(task_id='t1',ordinal=1,round_no=1,agent_id='venue_agent',goal_ids=['g1'],purpose='query_venues',objective='查询',request_excerpt='查询')
    state['rounds']=[RoundSnapshot(round_no=1,task_ids=['t1']).model_dump()]
    state['tasks']=[TaskSnapshotV4(assignment=assignment,status='running').model_dump()]
    await repo.save_metadata(ctx.user_id,ctx.conversation_id,ctx.run_id,state)
    foreign=ctx.model_copy(update={'user_id':'bob'})
    with pytest.raises(AppError): await audit.start(foreign,'t1',1,dict(kind='tool',name='list_venues'))
    identity,snapshot=await audit.start(ctx,'t1',1,dict(kind='tool',name='list_venues'))
    assert snapshot['status']=='running'
    with pytest.raises(AppError): await audit.finish(foreign,identity,'succeeded',None,1)
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError): await audit.start(ctx,'t1',1,dict(kind='tool',name='list_venues'))
    await repo.finish(ctx.user_id,ctx.conversation_id,ctx.run_id,'','interrupted',metadata=state)
    await audit.recover()
    result=await audit.finish(ctx,identity,'succeeded',None,1)
    assert result['status']=='interrupted'
    with pytest.raises(AppError): await audit.start(ctx,'t1',2,dict(kind='finish',name='finish'))
