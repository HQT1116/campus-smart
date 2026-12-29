"""Application-owned action/observation protocol. No reasoning or model-owned identities."""
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol
import json

from pydantic import Field, TypeAdapter, model_validator
from app.schemas.agent import FrozenModel, AgentContext
from app.schemas.academic_runtime import PaperSource
from app.schemas.intent_v2 import AgentId, IntentId
from app.schemas.orchestration import PreparedMemory, SafeError
from app.schemas.knowledge import KnowledgeSource
from app.schemas.memory import ChatHistoryArgs,MemorySearchArgs,MemorySourceArgs,MemoryObservation
from app.schemas.memory_retrieval import MemoryRetrievalArgs

TaskId = Annotated[str, Field(pattern=r'^t[1-8]$')]
GoalId = Annotated[str, Field(pattern=r'^g[1-5]$')]
EvidenceId = Annotated[str, Field(pattern=r'^e(?:[1-9]|[1-5][0-9]|6[0-4])$')]
OutputId = Annotated[str, Field(pattern=r'^o[1-4]$')]
Outcome = Literal['answered','insufficient_evidence','needs_clarification','pending_confirmation','unable_to_complete']
Purpose = Literal['answer','retrieve_evidence','query_venues','query_availability','query_bills',
                  'query_reservations','prepare_reservation','prepare_bill','research_papers']
PURPOSES = {
    'research_papers': ('academic_agent', frozenset({'search_papers','get_paper'})),
    'answer': ('general_agent', frozenset()), 'retrieve_evidence': ('knowledge_agent', frozenset()),
    'query_venues': ('venue_agent', frozenset({'list_venues'})),
    'query_availability': ('venue_agent', frozenset({'list_venues','check_availability'})),
    'query_reservations': ('venue_agent', frozenset({'list_reservations'})),
    'query_bills': ('billing_agent', frozenset({'list_bills'})),
    'prepare_reservation': ('venue_agent', frozenset({'list_venues','check_availability','preview_reservation'})),
    'prepare_bill': ('billing_agent', frozenset({'list_bills','preview_bill'})),
}


class RuntimeModel(FrozenModel):
    model_config={'allow_inf_nan':False}
    @model_validator(mode='before')
    @classmethod
    def no_boolean_version(cls, value):
        if isinstance(value, dict) and 'schema_version' in value and type(value['schema_version']) is not int:
            raise ValueError('Version must be an integer')
        return value


class Criterion(RuntimeModel):
    kind: Literal['answer_available','evidence_available','query_result_available','preview_ready']
    output_type: Literal['venue_list','venue_availability','bill_summary','reservation_list','knowledge_evidence','business_preview','paper_evidence'] | None = None


class GoalSpec(RuntimeModel):
    goal_id: GoalId
    intent: IntentId
    request_excerpt: str = Field(min_length=1,max_length=1000)
    objective: str = Field(min_length=1,max_length=1000)
    completion_criteria: list[Criterion] = Field(min_length=1,max_length=3)


class MessageSource(RuntimeModel):
    kind: Literal['message_excerpt']
    excerpt: str = Field(min_length=1,max_length=1000)


class DraftSource(RuntimeModel):
    kind: Literal['draft_snapshot']
    draft_ref: str = Field(min_length=1,max_length=64)
    field: str = Field(min_length=1,max_length=64)


InputField = Literal['venue_id','date','start_time','end_time','bill_type','amount','due_date']


class LiteralBinding(RuntimeModel):
    kind: Literal['literal']
    target_field: InputField
    value: str | float | int
    source_ref: Annotated[MessageSource | DraftSource, Field(discriminator='kind')]


class OutputBinding(RuntimeModel):
    kind: Literal['output_ref']
    source_task_id: TaskId
    output_id: OutputId
    source_field: Literal['venue_id','date','start_time','end_time','selected_venue_id']
    target_field: InputField


class ExecutionCondition(RuntimeModel):
    kind: Literal['availability_is_true','query_has_items','query_is_empty']
    source_task_id: TaskId
    output_id: OutputId


class TaskProposal(RuntimeModel):
    goal_ids: list[GoalId] = Field(min_length=1,max_length=5)
    agent_id: AgentId
    purpose: Purpose
    objective: str = Field(min_length=1,max_length=1000)
    request_excerpt: str = Field(min_length=1,max_length=1000)
    search_query: str | None = Field(default=None,min_length=1,max_length=1000)
    input_bindings: list[Annotated[LiteralBinding | OutputBinding, Field(discriminator='kind')]] = Field(default_factory=list,max_length=8)
    execution_condition: ExecutionCondition | None = None
    supersedes_task_id: TaskId | None = None

    @model_validator(mode='after')
    def capability(self):
        if PURPOSES[self.purpose][0] != self.agent_id or len(set(self.goal_ids)) != len(self.goal_ids):
            raise ValueError('Task capability mismatch')
        if (self.purpose in ('retrieve_evidence','research_papers')) != bool(self.search_query):
            raise ValueError('Retrieval needs a typed query')
        fields = [b.target_field for b in self.input_bindings]
        if len(set(fields)) != len(fields): raise ValueError('Duplicate input binding')
        return self


class TaskAssignment(TaskProposal):
    task_id: TaskId
    ordinal: int = Field(ge=1,le=8)
    round_no: int = Field(ge=1,le=3)
    resolved_inputs: dict[str, str | float | int] = Field(default_factory=dict)

    @model_validator(mode='after')
    def identity(self):
        if self.task_id != f't{self.ordinal}': raise ValueError('Task identity mismatch')
        if not set(self.resolved_inputs) <= {'venue_id','date','start_time','end_time','bill_type','amount','due_date'}:
            raise ValueError('Unexpected resolved inputs')
        return self


class UnresolvedItem(RuntimeModel):
    code: Literal['missing_input','evidence_gap','unsupported_capability','dependency_blocked','recoverable_read_failure','budget_exhausted']
    goal_id: GoalId
    missing_fields: list[str] = Field(default_factory=list,max_length=8)
    message: str = Field(min_length=1,max_length=1000)
    suggested_agent_id: AgentId | None = None


class ClaimEvidence(RuntimeModel):
    text: str = Field(min_length=1,max_length=1000)
    evidence_refs: list[EvidenceId] = Field(min_length=1,max_length=8)


class ToolAction(RuntimeModel):
    kind: Literal['tool']
    name: Literal['list_venues','check_availability','list_bills','list_reservations','preview_reservation','preview_bill']
    arguments: dict[str, str | float | int | bool | None]


class RetrieveAction(RuntimeModel):
    kind: Literal['retrieve']
    query: str = Field(min_length=1,max_length=1000)


class FinishAction(RuntimeModel):
    kind: Literal['finish']
    proposed_outcome: Outcome
    answer: str = Field(min_length=1,max_length=16384)
    selected_output_ids: list[OutputId] = Field(default_factory=list,max_length=4)
    claim_evidence: list[ClaimEvidence] = Field(default_factory=list,max_length=8)
    unresolved_items: list[UnresolvedItem] = Field(default_factory=list,max_length=5)


class MemorySearchAction(RuntimeModel):
    kind: Literal['memory_search']
    arguments: MemorySearchArgs


class MemoryReadSourceAction(RuntimeModel):
    kind: Literal['memory_read_source']
    arguments: MemorySourceArgs


class MemoryQueryHistoryAction(RuntimeModel):
    kind: Literal['memory_query_history']
    arguments: ChatHistoryArgs


class MemoryRetrieveAction(RuntimeModel):
    kind: Literal['memory_retrieve']
    arguments: MemoryRetrievalArgs


AgentAction = Annotated[ToolAction | RetrieveAction | MemorySearchAction | MemoryReadSourceAction | MemoryQueryHistoryAction | MemoryRetrieveAction | FinishAction, Field(discriminator='kind')]
ActionAdapter = TypeAdapter(AgentAction)


class VenueItem(RuntimeModel):
    venue_id: str
    name: str
    type: str


class VenueListData(RuntimeModel):
    items: list[VenueItem] = Field(max_length=20)
    selected_venue_id: str | None = None
    complete: bool


class AvailabilityData(RuntimeModel):
    venue_id: str
    date: str
    start_time: str
    end_time: str
    available: bool
    observed_at: str
    simulated: Literal[True] = True


class BillItem(RuntimeModel):
    bill_id: str
    bill_type: str
    amount_cents: int = Field(ge=1,le=10000000)
    due_date: str
    status: str


class BillSummaryData(RuntimeModel):
    items: list[BillItem] = Field(max_length=20)
    returned_count: int = Field(ge=0,le=20)
    total_amount_cents: int = Field(ge=0)
    complete: bool
    simulated: Literal[True] = True

    @model_validator(mode='after')
    def totals(self):
        if self.returned_count != len(self.items) or self.total_amount_cents != sum(x.amount_cents for x in self.items):
            raise ValueError('Invalid bill totals')
        return self


class ReservationItem(RuntimeModel):
    reservation_id: str
    venue_id: str
    date: str
    start_time: str
    end_time: str
    status: Literal['confirmed']


class ReservationListData(RuntimeModel):
    items: list[ReservationItem] = Field(max_length=20)
    complete: bool
    simulated: Literal[True] = True


class KnowledgeData(RuntimeModel):
    evidence_refs: list[EvidenceId] = Field(max_length=20)
    insufficient_evidence: bool


class PreviewData(RuntimeModel):
    preview_id: str = Field(min_length=36,max_length=36)
    kind: Literal['reservation','bill']
    status: Literal['pending_confirmation']
    expires_at: str


class OutputBase(RuntimeModel):
    output_id: OutputId
    evidence_refs: list[EvidenceId] = Field(max_length=20)


class VenueListOutput(OutputBase):
    type: Literal['venue_list']
    data: VenueListData


class VenueAvailabilityOutput(OutputBase):
    type: Literal['venue_availability']
    data: AvailabilityData


class BillSummaryOutput(OutputBase):
    type: Literal['bill_summary']
    data: BillSummaryData


class ReservationListOutput(OutputBase):
    type: Literal['reservation_list']
    data: ReservationListData


class KnowledgeOutput(OutputBase):
    type: Literal['knowledge_evidence']
    data: KnowledgeData


class PaperData(RuntimeModel):
    sources: list[PaperSource] = Field(max_length=10)
    basis: Literal['abstract'] = 'abstract'


class PaperOutput(OutputBase):
    type: Literal['paper_evidence']
    data: PaperData


class PreviewOutput(OutputBase):
    type: Literal['business_preview']
    data: PreviewData


DomainOutput = Annotated[VenueListOutput | VenueAvailabilityOutput | BillSummaryOutput | ReservationListOutput |
                         KnowledgeOutput | PreviewOutput | PaperOutput, Field(discriminator='type')]
OutputAdapter = TypeAdapter(DomainOutput)


class EvidenceRef(RuntimeModel):
    evidence_id: EvidenceId
    task_id: TaskId
    step_no: int = Field(ge=1,le=5)
    kind: Literal['tool','knowledge','paper']
    origin_id: str = Field(min_length=1,max_length=128)
    observed_at: str
    source_version: str
    digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    source: KnowledgeSource | None = None
    paper: PaperSource | None = None

    @model_validator(mode='after')
    def provenance(self):
        if (self.kind=='paper')!=(self.paper is not None): raise ValueError('Paper evidence mismatch')
        if (self.kind=='knowledge')!=(self.source is not None): raise ValueError('Knowledge evidence mismatch')
        if self.paper and (self.paper.source_id!=self.evidence_id.upper()
                or self.origin_id!=f'arxiv/{self.paper.paper_id}/v{self.paper.version}'
                or self.source_version!=str(self.paper.version)):
            raise ValueError('Paper identity mismatch')
        return self


class ObservationError(RuntimeModel):
    code: str
    safe_message: str = Field(max_length=200)
    recoverability: Literal['retryable_read','invalid_input','non_retryable','fatal']
    missing_fields: list[str] = Field(default_factory=list,max_length=8)


class OutputRef(RuntimeModel):
    task_id: TaskId
    output_id: OutputId


class ToolObservationData(RuntimeModel):
    kind: Literal['tool_observation'] = 'tool_observation'
    outputs: list[DomainOutput] = Field(max_length=4)


class RetrievalObservationData(RuntimeModel):
    kind: Literal['retrieval_observation'] = 'retrieval_observation'
    query: str
    reading_scope: str = Field(default='', max_length=500)
    insufficient_evidence: bool
    degraded_steps: list[str] = Field(default_factory=list,max_length=4)
    sources: list[KnowledgeSource] = Field(max_length=10)
    evidence_refs: list[EvidenceId] = Field(max_length=10)
    content: dict[EvidenceId,str] = Field(default_factory=dict,max_length=10)


class ActionObservation(RuntimeModel):
    action_id: str
    step_no: int = Field(ge=1,le=5)
    kind: Literal['tool','retrieve']
    name: str
    status: Literal['succeeded','failed','blocked']
    output_refs: list[OutputRef] = Field(default_factory=list,max_length=4)
    evidence_refs: list[EvidenceId] = Field(default_factory=list,max_length=20)
    data: Annotated[ToolObservationData | RetrievalObservationData, Field(discriminator='kind')] | None = None
    error: ObservationError | None = None

    @model_validator(mode='after')
    def consistent(self):
        if (self.status == 'succeeded') != (self.error is None): raise ValueError('Observation state mismatch')
        if self.status != 'succeeded' and self.data is not None: raise ValueError('Failed observation has data')
        if self.data and len(self.data.model_dump_json().encode()) > 12288: raise ValueError('Observation too large')
        return self


class TaskReport(RuntimeModel):
    schema_version: Literal[1] = 1
    task_id: TaskId
    round_no: int = Field(ge=1,le=3)
    agent_id: AgentId
    goal_ids: list[GoalId] = Field(min_length=1,max_length=5)
    execution_status: Literal['completed','failed','interrupted']
    outcome: Outcome | None
    answer: str = ''
    outputs: list[DomainOutput] = Field(default_factory=list,max_length=4)
    evidence_refs: list[EvidenceId] = Field(default_factory=list,max_length=64)
    unresolved_items: list[UnresolvedItem] = Field(default_factory=list,max_length=5)
    preview_ids: list[str] = Field(default_factory=list,max_length=2)
    error: SafeError | None = None
    elapsed_ms: int = Field(ge=0)

    @model_validator(mode='after')
    def consistent(self):
        if self.execution_status == 'completed':
            if self.outcome is None or not self.answer.strip() or self.error: raise ValueError('Incomplete result')
            if self.outcome == 'pending_confirmation' and not self.preview_ids: raise ValueError('Missing preview')
            required = {'insufficient_evidence':'evidence_gap','needs_clarification':'missing_input'}
            if self.outcome in required and not any(x.code == required[self.outcome] for x in self.unresolved_items):
                raise ValueError('Missing unresolved item')
            if self.outcome == 'unable_to_complete' and not self.unresolved_items: raise ValueError('Missing limitation')
        elif self.outcome or self.answer or self.outputs or not self.error:
            raise ValueError('Unverified failed result')
        if any(x.goal_id not in self.goal_ids for x in self.unresolved_items): raise ValueError('Foreign goal')
        if len({x.output_id for x in self.outputs}) != len(self.outputs): raise ValueError('Duplicate output')
        if any(not set(x.evidence_refs) <= set(self.evidence_refs) for x in self.outputs): raise ValueError('Missing evidence')
        if self.agent_id in ('general_agent','knowledge_agent','academic_agent') and self.preview_ids: raise ValueError('Preview capability')
        if len(set(self.goal_ids))!=len(self.goal_ids) or len(set(self.evidence_refs))!=len(self.evidence_refs) or len(set(self.preview_ids))!=len(self.preview_ids):
            raise ValueError('Duplicate report references')
        if self.preview_ids and self.execution_status=='completed' and self.outcome!='pending_confirmation': raise ValueError('Preview outcome mismatch')
        if len(self.answer.encode()) > 16384 or len(self.model_dump_json().encode()) > 40960:
            raise ValueError('Report too large')
        if len(json.dumps([x.model_dump() for x in self.outputs],ensure_ascii=False).encode()) > 12288:
            raise ValueError('Outputs too large')
        return self


class AgentActionRequest(RuntimeModel):
    assignment: TaskAssignment
    message: str
    summary: str
    history: list[dict[str,str]]
    observations: list[ActionObservation] = Field(max_length=5)
    allowed_tools: list[str]
    step_no: int = Field(ge=1,le=5)
    step_limit: int = Field(ge=1,le=5)
    memory_observations: list[MemoryObservation] = Field(default_factory=list,max_length=9)
    memory_search_enabled: bool = False
    current_time: str|None=None
    user_timezone: Literal['Asia/Shanghai']='Asia/Shanghai'


class RunBudget(Protocol):
    async def reserve_llm(self) -> None: ...
    async def reserve_action(self) -> None: ...
    async def reserve_read(self,key: str) -> None: ...
    async def finish_read(self,key: str,succeeded: bool) -> None: ...
    async def reserve_preview(self,kind: str) -> None: ...
    def ensure_time(self) -> None: ...


@dataclass(frozen=True)
class TaskRunContext:
    context: AgentContext
    prepared: PreparedMemory
    budget: RunBudget


class AgentActionModel(Protocol):
    async def propose_action(self, request: AgentActionRequest) -> AgentAction: ...
