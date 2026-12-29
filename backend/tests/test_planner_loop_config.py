import pytest
from pydantic import ValidationError
from app.core.config import Settings


def test_loop_is_default_off_and_requires_other_flags_and_timeout_lease():
    assert Settings(_env_file=None).planner_loop_enabled is False
    for values in [dict(planner_loop_enabled=True),dict(planner_loop_enabled=True,intent_enabled=True,multi_agent_enabled=True),
        dict(planner_loop_enabled=True,intent_enabled=True,multi_agent_enabled=True,chat_total_timeout_seconds=300,run_lease_seconds=329)]:
        with pytest.raises(ValidationError): Settings(_env_file=None,**values)
    cfg=Settings(_env_file=None,planner_loop_enabled=True,intent_enabled=True,multi_agent_enabled=True,chat_total_timeout_seconds=300,run_lease_seconds=330)
    assert cfg.planner_max_rounds==3 and cfg.react_max_steps==4


@pytest.mark.parametrize('key,value',[('planner_max_rounds',4),('planner_max_total_tasks',9),('react_max_steps',6),
    ('react_max_retrievals',3),('orchestration_max_tool_calls',17),('orchestration_max_llm_calls',41),('runtime_input_max_tokens',0)])
def test_runtime_limits_cannot_exceed_hard_bounds(key,value):
    with pytest.raises(ValidationError): Settings(_env_file=None,**{key:value})


def test_loop_budget_includes_one_shared_planning_retry():
    flags=dict(planner_loop_enabled=True,intent_enabled=True,multi_agent_enabled=True,run_lease_seconds=330)
    # Previous minimum was 272 seconds; one retry and up to .6s backoff
    # raises the default minimum to 280.6 seconds.
    with pytest.raises(ValidationError): Settings(_env_file=None,chat_total_timeout_seconds=280,**flags)
    assert Settings(_env_file=None,chat_total_timeout_seconds=281,**flags).planner_review_timeout_seconds==8
