import pytest
from pydantic import ValidationError

from app.schemas.agent_runtime import ActionAdapter, TaskReport, TaskAssignment
from app.schemas.planner_loop import PlannerLoopDecision, PlannerLoopMetadata


def assignment(**changes):
    return dict(task_id='t1', ordinal=1, round_no=1, goal_ids=['g1'], agent_id='venue_agent',
                purpose='query_venues', objective='查询场馆', request_excerpt='查询场馆', **changes)


@pytest.mark.parametrize('extra', [{'thought': 'private'}, {'user_id': 'other'}, {'run_id': 'fake'}])
def test_model_action_cannot_control_identity_or_expose_thought(extra):
    with pytest.raises(ValidationError):
        ActionAdapter.validate_python(dict(kind='tool', name='list_venues', arguments={}, **extra))


def test_task_identity_and_capability_are_not_coercible():
    assert TaskAssignment(**assignment()).task_id == 't1'
    for changes in ({'task_id': 't9'}, {'task_id': 't2'}, {'purpose': 'prepare_bill'}, {'ordinal': True}):
        value = {**assignment(), **changes}
        with pytest.raises(ValidationError):
            TaskAssignment(**value)


def test_failed_report_cannot_carry_executable_output_or_partial_answer():
    value = dict(task_id='t1', round_no=1, agent_id='venue_agent', goal_ids=['g1'],
                 execution_status='failed', outcome=None, answer='', error={'code':'FAIL','message':'失败'}, elapsed_ms=0)
    assert TaskReport(**value).execution_status == 'failed'
    with pytest.raises(ValidationError):
        TaskReport(**{**value, 'answer':'未经验证的内容'})


def test_continue_requires_tasks_and_terminal_forbids_tasks():
    with pytest.raises(ValidationError):
        PlannerLoopDecision(decision='continue', reason_code='initial_plan', goal_assessments=[], next_tasks=[])
    with pytest.raises(ValidationError):
        PlannerLoopDecision(decision='finalize', reason_code='goals_satisfied', goal_assessments=[],
                            next_tasks=[{k:v for k,v in assignment().items() if k not in ('task_id','ordinal','round_no')}])


def test_version_boolean_and_unknown_metadata_fields_rejected():
    for value in ({'schema_version': True}, {'schema_version':4, 'thought':'secret'}):
        with pytest.raises(ValidationError):
            PlannerLoopMetadata.model_validate(value)


@pytest.mark.parametrize('raw',['{"kind":"finish","kind":"tool"}','{"kind":NaN}','[]','x'*25000])
def test_model_parser_rejects_duplicate_nonfinite_and_oversize_json(raw):
    from app.adapters.agent_runtime import parse_json
    from app.core.errors import AppError
    with pytest.raises(AppError) as error: parse_json(raw,ActionAdapter,24576,'AGENT_ACTION_INVALID')
    assert error.value.code=='AGENT_ACTION_INVALID'


def test_model_parser_returns_structured_error_for_invalid_unicode():
    from app.adapters.agent_runtime import parse_json
    from app.core.errors import AppError
    with pytest.raises(AppError) as error:
        parse_json('\ud800',ActionAdapter,24576,'AGENT_ACTION_INVALID')
    assert error.value.code=='AGENT_ACTION_INVALID'
    assert error.value.details=={'reason':'json_invalid'}
