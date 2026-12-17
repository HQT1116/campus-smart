import pytest

from app.core.errors import AppError
from app.schemas.tools import ToolRequest
from test_tools import tools


@pytest.mark.parametrize('agent_id,name', [('venue_agent','list_bills'),('venue_agent','preview_bill'),
    ('billing_agent','list_venues'),('billing_agent','check_availability'),
    ('billing_agent','list_reservations'),('billing_agent','preview_reservation')])
async def test_registered_out_of_scope_tools_are_blocked_and_audited(tools, agent_id, name):
    from app.services.agent import specialist_policy
    executor, context, emit, events, adapter, audit, _ = tools
    async def forbidden(*args, **kwargs):
        pytest.fail('Cross-domain business dependency was invoked')
    adapter.list_bills = adapter.list_venues = adapter.check_availability = adapter.list_reservations = forbidden
    with pytest.raises(AppError) as error:
        await executor.execute(context, ToolRequest(id='cross', name=name, arguments={}), emit,
                               policy=specialist_policy(agent_id))
    assert error.value.code == 'TOOL_NOT_ALLOWED'
    rows = (await audit.list_for_runs('alice', context.conversation_id, [context.run_id]))[context.run_id]
    assert rows[0]['status'] == 'blocked' and rows[0]['error_code'] == 'TOOL_NOT_ALLOWED'
    assert [e[0] for e in events] == ['tool_start','tool_result']


def test_tool_definitions_are_local_to_immutable_policy():
    from app.services.agent import specialist_policy
    from app.services.tools import ToolExecutor
    executor = ToolExecutor(None, None, None)
    venue = executor.definitions(specialist_policy('venue_agent'))
    bills = executor.definitions(specialist_policy('billing_agent'))
    assert {d['function']['name'] for d in venue} == {'list_venues','check_availability','list_reservations','preview_reservation'}
    assert {d['function']['name'] for d in bills} == {'list_bills','preview_bill'}
    assert len(executor.definitions()) == 6
