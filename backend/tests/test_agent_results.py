from decimal import Decimal
import pytest
from app.core.errors import AppError
from app.services.agent_results import normalize_amount_cents, BindingRegistry, TaskLedger
from app.schemas.agent_runtime import TaskProposal, TaskAssignment, TaskReport, OutputAdapter


@pytest.mark.parametrize('value', [12.3, True, Decimal('NaN'), Decimal('1.001'), Decimal('-1')])
def test_currency_rejects_untrusted_or_lossy_values(value):
    with pytest.raises(ValueError): normalize_amount_cents(value)


def test_decimal_amount_is_exact():
    assert normalize_amount_cents(Decimal('12.30')) == 1230


def test_literal_binding_must_be_supported_by_original_text():
    task = TaskProposal(goal_ids=['g1'], agent_id='venue_agent', purpose='query_availability',
        objective='查询',request_excerpt='查询',input_bindings=[dict(kind='literal',target_field='venue_id',
        value='gym-a',source_ref=dict(kind='message_excerpt',excerpt='查询'))])
    with pytest.raises(AppError) as error:
        BindingRegistry().resolve(task, [], '查询', {}, 1)
    assert error.value.code == 'TASK_BINDING_INVALID'


def test_same_batch_or_failed_output_is_not_bindable():
    output = OutputAdapter.validate_python(dict(output_id='o1',type='venue_availability',evidence_refs=['e1'],
        data=dict(venue_id='gym-a',date='2099-12-20',start_time='18:00',end_time='19:00',available=True,
                  observed_at='2099-12-01T00:00:00+08:00',simulated=True)))
    report = TaskReport(task_id='t1',round_no=1,agent_id='venue_agent',goal_ids=['g1'],execution_status='completed',
        outcome='answered',answer='可用',outputs=[output],evidence_refs=['e1'],elapsed_ms=1)
    task = TaskProposal(goal_ids=['g1'],agent_id='venue_agent',purpose='query_availability',objective='查询',
        request_excerpt='查询',input_bindings=[dict(kind='output_ref',source_task_id='t1',output_id='o1',source_field='venue_id',target_field='venue_id')])
    with pytest.raises(AppError): BindingRegistry().resolve(task,[report],'查询',{},1)
    assert BindingRegistry().resolve(task,[report],'查询',{},2)['venue_id'] == 'gym-a'


def test_task_key_does_not_depend_on_objective_synonyms():
    task = TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='venue_agent',
        purpose='query_venues',objective='查场馆',request_excerpt='查场馆')
    assert TaskLedger.key(task) == TaskLedger.key(task.model_copy(update={'objective':'请查询校园场馆'}))


def test_same_evidence_digest_with_new_task_and_id_does_not_count_as_progress():
    from app.services.agent_results import EvidenceRegistry
    registry=EvidenceRegistry()
    e1=registry.register('t1',1,'tool','call-a',{'items':[]})
    e2=registry.register('t2',1,'tool','call-b',{'items':[]})
    reports=[TaskReport(task_id=f't{i}',round_no=i,agent_id='billing_agent',goal_ids=['g1'],execution_status='completed',
        outcome='answered',answer='空列表',evidence_refs=[e.evidence_id],elapsed_ms=0) for i,e in enumerate((e1,e2),1)]
    ledger=TaskLedger()
    assert ledger.observe_progress([reports[0]],registry)
    assert not ledger.observe_progress([reports[1]],registry)
