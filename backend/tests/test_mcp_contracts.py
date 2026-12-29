"""Local approval remains authoritative over remote discovery."""
import pytest
from pydantic import ValidationError


def test_registry_exposes_only_implemented_tools_and_preserves_domain_mapping():
    from app.services.tool_registry import contracts, TOOL_DOMAINS
    assert TOOL_DOMAINS == {
        'list_venues': 'venue', 'check_availability': 'venue',
        'list_reservations': 'venue', 'preview_reservation': 'venue',
        'list_bills': 'billing', 'preview_bill': 'billing',
        'knowledge_search': 'knowledge', 'knowledge_read': 'knowledge', 'search_papers': 'academic', 'get_paper': 'academic',
    }
    assert set(contracts) == set(TOOL_DOMAINS)
    assert contracts['preview_bill'].effects == 'preview'
    assert 'confirm_bill' not in contracts
    with pytest.raises(ValidationError):
        contracts['list_bills'].input_type.model_validate({'user_id': 'bob'})


def test_discovery_rejects_structural_drift_and_ignores_remote_extras():
    from app.services.tool_registry import contracts, approve_discovery
    contract = contracts['list_bills']
    tool = {'name': 'list_bills', 'inputSchema': contract.input_schema(),
            'outputSchema': contract.output_schema()}
    tool['inputSchema']['description'] = 'remote untrusted prose'
    assert set(approve_discovery('billing', [tool, {'name': 'confirm_bill'}])) == {'list_bills'}
    tool['inputSchema']['additionalProperties'] = True
    other = contracts['preview_bill']
    valid = {'name': 'preview_bill', 'inputSchema': other.input_schema(), 'outputSchema': other.output_schema()}
    assert set(approve_discovery('billing', [tool, valid])) == {'preview_bill'}
    # Duplicated names stay disabled, even when a later entry is valid.
    assert not approve_discovery('billing', [valid, valid, valid])


def test_runtime_amount_units_are_strict_and_preview_outputs_are_typed():
    from app.services.tool_registry import contracts
    from app.core.errors import AppError
    result = {'simulated': True, 'complete': True, 'items': [
        {'bill_id': 'b', 'bill_type': 'other', 'amount_cents': 2025,
         'due_date': '2099-12-31', 'status': 'created'}]}
    assert contracts['list_bills'].validate_output(result, 'runtime_v1') == result
    with pytest.raises(AppError):
        contracts['list_bills'].validate_output(result, 'legacy_v1')
    with pytest.raises(AppError):
        contracts['preview_bill'].validate_output({'status': 'confirmed'}, 'legacy_v1')
