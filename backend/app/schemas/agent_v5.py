"""Typed application-owned agent execution and recoverable auto-chat state."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from app.schemas.intent_v2 import AgentId, IntentId, IntentRouteV2 as IntentRoute, IntentScoresV2 as IntentScores
from app.schemas.academic_runtime import AcademicEvent
from app.schemas.knowledge import KnowledgeSource, DegradedStep
from app.schemas.tools import ToolActivity

EFFECTIVE_MODES = {'general_agent':'chat', 'knowledge_agent':'knowledge',
                   'venue_agent':'tools', 'billing_agent':'tools','academic_agent':'academic'}
AGENT_TOOLS = {
    'academic_agent': frozenset(('search_papers','get_paper')),
    'general_agent': frozenset(), 'knowledge_agent': frozenset(),
    'venue_agent': frozenset(('list_venues','check_availability','list_reservations','preview_reservation')),
    'billing_agent': frozenset(('list_bills','preview_bill')),
}


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)


class AgentContext(FrozenModel):
    user_id: str
    conversation_id: str
    run_id: str
    user_message_id: str
    assistant_message_id: str
    message: str = Field(min_length=1, max_length=8000)
    deadline: float = Field(allow_inf_nan=False)

    def ids(self):
        return {name: getattr(self, name) for name in
                ('conversation_id','run_id','user_message_id','assistant_message_id')}


class ToolPolicy(FrozenModel):
    allowed_tools: frozenset[str]
    system_prompt: str = Field(min_length=1)


class RoutingSummary(FrozenModel):
    schema_version: Literal[2] = 2
    route_type: Literal['single_agent','multi_agent','clarification']
    intents: list[IntentId] = Field(max_length=5)
    target_agents: list[AgentId] = Field(max_length=5)
    reason_code: Literal['simple_expression','single_intent','multiple_intents','ambiguous_intent','low_confidence']
    source: Literal['prefilter','llm','fusion','fallback']
    elapsed_ms: int = Field(ge=0)
    context_version: int = Field(ge=0)

    @classmethod
    def from_route(cls, route: IntentRoute):
        return cls.model_validate({name: getattr(route, name) for name in cls.model_fields})

    @model_validator(mode='after')
    def consistent(self):
        IntentRoute(**self.model_dump(), scores=IntentScores(general=0, knowledge=0, venue=0, billing=0, academic=0),
                    clarification_question='请补充信息' if self.route_type == 'clarification' else None)
        return self


class ExecutionSummary(FrozenModel):
    agent_id: AgentId | None = None
    effective_mode: Literal['chat','knowledge','tools','academic'] | None = None
    status: Literal['pending','running','completed','failed','interrupted','skipped'] = 'pending'
    elapsed_ms: int | None = Field(default=None, ge=0)
    error_code: str | None = None

    @model_validator(mode='after')
    def consistent(self):
        if self.effective_mode != EFFECTIVE_MODES.get(self.agent_id):
            raise ValueError('Agent and mode must match')
        if self.status in ('running','completed') and self.agent_id is None:
            raise ValueError('Execution needs a target')
        if self.status == 'skipped' and self.agent_id is not None:
            raise ValueError('Skipped execution has no target')
        if self.status not in ('pending','running') and self.elapsed_ms is None:
            raise ValueError('Terminal execution needs elapsed time')
        if self.error_code and self.status not in ('failed','interrupted'):
            raise ValueError('Unexpected execution error')
        return self


class KnowledgeMetadata(FrozenModel):
    schema_version: Literal[1] = 1
    answer_mode: Literal['knowledge'] = 'knowledge'
    answer_status: Literal['pending','answered','insufficient_evidence'] = 'pending'
    knowledge_base_revision: int = Field(ge=0)
    sources: list[KnowledgeSource] = Field(max_length=10)
    cited_source_ids: list[str] = Field(default_factory=list, max_length=10)
    degraded_steps: list[DegradedStep] = Field(default_factory=list, max_length=4)


class AgentResult(FrozenModel):
    agent_id: AgentId
    answer_status: Literal['answered','insufficient_evidence','needs_clarification','pending_confirmation']
    model: str | None = None
    usage: dict[str, int] | None = None
    cited_source_ids: list[str] = Field(default_factory=list, max_length=10)
    preview_ids: list[str] = Field(default_factory=list, max_length=4)

    @model_validator(mode='after')
    def capability(self):
        if self.agent_id not in ('knowledge_agent','academic_agent') and self.cited_source_ids:
            raise ValueError('Only knowledge can cite sources')
        if self.agent_id in ('general_agent','knowledge_agent','academic_agent') and self.preview_ids:
            raise ValueError('No business preview capability')
        if self.agent_id == 'general_agent' and self.answer_status != 'answered':
            raise ValueError('Invalid general result')
        if self.agent_id in ('knowledge_agent','academic_agent') and self.answer_status == 'pending_confirmation':
            raise ValueError('Invalid knowledge result')
        if self.agent_id in ('venue_agent','billing_agent') and self.answer_status == 'insufficient_evidence':
            raise ValueError('Invalid business result')
        if (self.answer_status == 'pending_confirmation') != bool(self.preview_ids):
            raise ValueError('Preview and pending confirmation must match')
        if len(set(self.preview_ids)) != len(self.preview_ids) or len(set(self.cited_source_ids)) != len(self.cited_source_ids):
            raise ValueError('Duplicate references')
        return self


class TextDelta(FrozenModel):
    kind: Literal['text_delta'] = 'text_delta'
    content: str = Field(min_length=1)


class RetrievalEvent(FrozenModel):
    kind: Literal['retrieval_result'] = 'retrieval_result'
    status: Literal['matched','no_evidence']
    knowledge_base_revision: int = Field(ge=0)
    sources: list[KnowledgeSource] = Field(max_length=10)
    degraded_steps: list[DegradedStep] = Field(default_factory=list, max_length=4)
    needs_clarification: bool = False

    @model_validator(mode='after')
    def matches(self):
        if (self.status == 'matched') != bool(self.sources):
            raise ValueError('Evidence state mismatch')
        return self


class ToolEvent(FrozenModel):
    kind: Literal['tool_start','tool_result']
    activity: ToolActivity


class CompletedEvent(FrozenModel):
    kind: Literal['completed'] = 'completed'
    result: AgentResult


AgentEvent = Annotated[TextDelta | RetrievalEvent | AcademicEvent | ToolEvent | CompletedEvent, Field(discriminator='kind')]
AGENT_EVENT = TypeAdapter(AgentEvent)


class AutoMessageMetadata(FrozenModel):
    schema_version: Literal[2] = 2
    answer_mode: Literal['auto'] = 'auto'
    answer_status: Literal['pending','answered','insufficient_evidence','needs_clarification','needs_split','pending_confirmation'] = 'pending'
    routing: RoutingSummary | None = None
    execution: ExecutionSummary = Field(default_factory=ExecutionSummary)
    knowledge: KnowledgeMetadata | None = None
    preview_ids: list[str] = Field(default_factory=list, max_length=4)

    @model_validator(mode='after')
    def consistent(self):
        if self.execution.agent_id:
            if not self.routing or self.routing.route_type != 'single_agent' or self.routing.target_agents != [self.execution.agent_id]:
                raise ValueError('Execution must match selected target')
        if self.execution.status == 'skipped':
            if not self.routing or self.routing.route_type == 'single_agent':
                raise ValueError('Only non-single routes may skip')
        if self.knowledge and self.execution.agent_id != 'knowledge_agent':
            raise ValueError('Knowledge metadata needs knowledge agent')
        if self.preview_ids and self.execution.agent_id not in ('venue_agent','billing_agent'):
            raise ValueError('Preview metadata needs business agent')
        if self.execution.status == 'completed':
            AgentResult(agent_id=self.execution.agent_id, answer_status=self.answer_status,
                cited_source_ids=self.knowledge.cited_source_ids if self.knowledge else [], preview_ids=self.preview_ids)
            if self.execution.agent_id == 'knowledge_agent' and self.knowledge is None:
                raise ValueError('Completed knowledge needs retrieval metadata')
        if self.execution.status == 'skipped':
            expected = 'needs_split' if self.routing.route_type == 'multi_agent' else 'needs_clarification'
            if self.answer_status != expected:
                raise ValueError('Skipped answer must match routing')
        return self
