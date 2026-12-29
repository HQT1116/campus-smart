"""Static approval; remote discovery cannot add capabilities."""
from dataclasses import dataclass
from typing import Literal
from pydantic import BaseModel, TypeAdapter, ValidationError
from app.core.errors import AppError
from app.schemas.tools import StrictModel, EmptyArguments, AvailabilityArguments, VenueResult, AvailabilityResult, BillResult, ReservationResult
from app.schemas.business import ReservationSlots, BillSlots, BusinessPreviewResult, ClarificationResult
from app.schemas.mcp import RuntimeBills, RuntimeReservations, KnowledgeSearchArgs, KnowledgeSearchResult
from app.schemas.knowledge_reading import KnowledgeReadArgs, KnowledgeReadResult
from app.schemas.papers import PaperSearchArgs, PaperGetArgs, PaperSearchResult, PaperGetResult

TOOL_DOMAINS = dict(list_venues='venue', check_availability='venue', list_reservations='venue',
    preview_reservation='venue', list_bills='billing', preview_bill='billing',
    knowledge_search='knowledge', knowledge_read='knowledge', search_papers='academic', get_paper='academic')


@dataclass(frozen=True)
class ToolContract:
    server_id: str
    name: str
    input_type: type[BaseModel]
    output_type: object
    runtime_output_type: object | None = None
    effects: Literal['read', 'preview'] = 'read'
    contract_version: int = 1
    max_bytes: int = 12000

    def input_schema(self):
        return self.input_type.model_json_schema()

    def output_schema(self):
        output = self.output_type
        if self.runtime_output_type is not None:
            output = output | self.runtime_output_type
        # Generate one schema with shared $defs; nested standalone schemas would
        # leave their references pointing at the wrong document root.
        from pydantic import create_model
        model = create_model('ToolWireResult', __base__=StrictModel,
                             contract_version=(Literal[1], 1), data=(output, ...))
        return model.model_json_schema()

    def validate_output(self, data, projection):
        output = self.runtime_output_type if projection == 'runtime_v1' and self.runtime_output_type else self.output_type
        try:
            value = TypeAdapter(output).validate_python(data, strict=True)
            return value.model_dump()
        except (ValueError, TypeError, ValidationError):
            raise AppError('MCP_RESULT_INVALID', '工具返回结果不符合契约。', 503) from None


contracts = {name: ToolContract(TOOL_DOMAINS[name], name, args, output, runtime, effects)
    for name, args, output, runtime, effects in [
        ('list_venues', EmptyArguments, VenueResult, None, 'read'),
        ('check_availability', AvailabilityArguments, AvailabilityResult, None, 'read'),
        ('list_bills', EmptyArguments, BillResult, RuntimeBills, 'read'),
        ('list_reservations', EmptyArguments, ReservationResult, RuntimeReservations, 'read'),
        ('preview_reservation', ReservationSlots, BusinessPreviewResult | ClarificationResult, None, 'preview'),
        ('preview_bill', BillSlots, BusinessPreviewResult | ClarificationResult, None, 'preview'),
    ]}
contracts['knowledge_search'] = ToolContract('knowledge', 'knowledge_search', KnowledgeSearchArgs, KnowledgeSearchResult, max_bytes=32768)
contracts['knowledge_read'] = ToolContract('knowledge', 'knowledge_read', KnowledgeReadArgs, KnowledgeReadResult, max_bytes=32768)
contracts['search_papers'] = ToolContract('academic', 'search_papers', PaperSearchArgs, PaperSearchResult)
contracts['get_paper'] = ToolContract('academic', 'get_paper', PaperGetArgs, PaperGetResult)


def structural_schema(value):
    if isinstance(value, list):
        return [structural_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in ('description', 'title', 'examples', '$comment'):
            continue
        if key in ('properties', '$defs'):
            result[key] = {name: structural_schema(schema) for name, schema in item.items()}
        elif key == 'required':
            result[key] = sorted(item)
        else:
            result[key] = structural_schema(item)
    return result


def approve_discovery(server_id, tools):
    approved = {}
    seen = set()
    for tool in tools:
        name = tool.get('name')
        if name not in contracts or contracts[name].server_id != server_id:
            continue
        contract = contracts[name]
        duplicate = name in seen
        seen.add(name)
        if duplicate or any(structural_schema(tool.get(field)) != structural_schema(expected)
                for field, expected in [('inputSchema', contract.input_schema()), ('outputSchema', contract.output_schema())]):
            approved.pop(name, None)
            continue
        approved[name] = contract
    return approved
