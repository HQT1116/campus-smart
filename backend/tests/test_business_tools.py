"""Durable slot completion and restricted tools share the real HTTP workflow."""
from uuid import uuid4

import pytest
from sqlalchemy import text
from app.core.errors import AppError
from app.schemas.tools import ToolContext, ToolRequest
from test_business_api import business, confirmation


async def setup_run(app, cid=None):
    repo = app.state.repo
    cid = cid or (await repo.create('demo-user','预约'))['conversation_id']
    ids = await repo.accept('demo-user',cid,str(uuid4()),'继续预约','tools')
    await repo.start('demo-user',cid,ids['run_id'])
    return ToolContext(user_id='demo-user',conversation_id=cid,run_id=ids['run_id'])


async def invoke(app, context, name, arguments):
    events = []
    async def emit(kind, body):
        events.append((kind,body))
    result = await app.state.tool_executor.execute(context,ToolRequest(id='model-1',name=name,arguments=arguments),emit)
    return result,events


async def test_partial_parameters_survive_runs_and_only_button_confirm_writes(business):
    client,app,_ = business
    context = await setup_run(app)
    first,events = await invoke(app,context,'preview_reservation',{'venue_id':'gym-a'})
    assert first['status'] == 'needs_clarification'
    assert first['missing_fields'] == ['date','start_time','end_time']
    assert events[-1][1]['status'] == 'succeeded'
    await app.state.repo.finish('demo-user',context.conversation_id,context.run_id,'请补充日期和时间','completed')
    second = await setup_run(app,context.conversation_id)
    complete,_ = await invoke(app,second,'preview_reservation',{'date':'2099-12-20','start_time':'18:00','end_time':'19:00'})
    assert complete['fields']['venue_id'] == 'gym-a' and complete['status'] == 'pending_confirmation'
    assert (await client.get('/api/v1/reservations')).json()['data'] == []
    # Even a model-supplied explicit confirmation cannot reach the write API.
    with pytest.raises(AppError) as denied:
        await invoke(app,second,'confirm_reservation',confirmation(complete))
    assert denied.value.code == 'TOOL_NOT_ALLOWED'
    result = await client.post('/api/v1/reservations/confirm',json=confirmation(complete))
    assert result.status_code == 200
    listing,_ = await invoke(app,second,'list_reservations',{})
    assert len(listing['items']) == 1
    async with app.state.database.session() as s:
        assert await s.scalar(text('select count(*) from business_drafts')) == 0
        summaries = (await s.execute(text('select arguments_summary from tool_calls'))).scalars().all()
        assert '2099' not in str(summaries) and 'gym-a' not in str(summaries)


async def test_changed_slots_invalidate_old_preview_and_reset_forgets_prior_fields(business):
    client,app,_ = business
    context = await setup_run(app)
    first,_ = await invoke(app,context,'preview_bill',{'bill_type':'facility_fee','amount':20.0,'due_date':'2099-12-31'})
    second,_ = await invoke(app,context,'preview_bill',{'amount':30.0})
    assert first['preview_id'] != second['preview_id']
    old = (await client.get('/api/v1/business/previews/' + first['preview_id'])).json()['data']
    assert old['status'] == 'cancelled'
    reset,_ = await invoke(app,context,'preview_bill',{'reset':True,'bill_type':'utilities'})
    assert reset['missing_fields'] == ['amount','due_date']
    assert (await client.post('/api/v1/bills/confirm',json=confirmation(first))).status_code == 409


async def test_preview_tools_reject_injected_identity_and_inactive_context(business):
    _,app,_ = business
    context = await setup_run(app)
    with pytest.raises(AppError) as invalid:
        await invoke(app,context,'preview_bill',{'user_id':'other','amount':20.0})
    assert invalid.value.code == 'TOOL_ARGUMENTS_INVALID'
    await app.state.repo.finish('demo-user',context.conversation_id,context.run_id,'停止','completed')
    with pytest.raises(AppError) as expired:
        await invoke(app,context,'preview_bill',{'bill_type':'other'})
    assert expired.value.code == 'RUN_EXPIRED'


async def test_invalid_preview_result_cannot_become_model_evidence(business):
    _,app,_ = business
    context = await setup_run(app)
    async def malformed(*args,**kwargs):
        return {'simulated':True,'status':'confirmed','kind':'bill','fields':{'amount':'secret'}}
    app.state.workflow.prepare=malformed
    with pytest.raises(AppError) as error:
        await invoke(app,context,'preview_bill',{'bill_type':'other'})
    assert error.value.code == 'TOOL_DEPENDENCY_ERROR'
