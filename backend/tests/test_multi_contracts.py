import pytest
from pydantic import ValidationError
from app.schemas.orchestration import PlannerDecision, TaskSnapshot, decode_chat_metadata


def task(intent='billing'):
    return dict(intent=intent, agent_id=intent+'_agent', request_excerpt='查询', objective='查询本人资料', depends_on=[])


def test_execute_requires_distinct_matching_independent_targets():
    value = dict(schema_version=1, decision='execute', reason_code='independent_tasks', tasks=[task('venue'), task()])
    assert len(PlannerDecision.model_validate(value).tasks) == 2
    for tasks in ([task(), task()], [task(), {**task('venue'), 'agent_id':'billing_agent'}],
                  [task(), {**task('venue'), 'depends_on':['t1']}], [task()]):
        with pytest.raises(ValidationError):
            PlannerDecision.model_validate({**value, 'tasks':tasks})


@pytest.mark.parametrize('change', [dict(schema_version=True), dict(extra='ignore'),
    dict(reason_code='dependency_required'), dict(tasks=[{**task('venue'),'request_excerpt':'x'*1001},task()])])
def test_planner_rejects_invalid_protocol(change):
    with pytest.raises(ValidationError):
        PlannerDecision.model_validate({**dict(schema_version=1,decision='execute',reason_code='independent_tasks',
            tasks=[task('venue'),task()]),**change})


def test_snapshot_does_not_publish_unverified_partial_text():
    base = dict(task_id='t1',ordinal=1,intent='billing',agent_id='billing_agent')
    assert TaskSnapshot(**base).status == 'queued'
    for change in (dict(status='failed',content='半截事实',error={'code':'FAILED','message':'失败'},elapsed_ms=1),
                   dict(status='completed',content='',answer_status='answered',elapsed_ms=1),
                   dict(status='completed',content='完成',answer_status='pending_confirmation',elapsed_ms=1)):
        with pytest.raises(ValidationError):
            TaskSnapshot(**base, **change)


def test_old_auto_metadata_still_decodes():
    from app.schemas.agent import AutoMessageMetadata
    assert decode_chat_metadata(AutoMessageMetadata().model_dump()).schema_version == 2
