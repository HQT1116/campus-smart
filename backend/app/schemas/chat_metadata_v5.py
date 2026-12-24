"""Explicit v5 envelope. Legacy metadata decoders are never widened."""
from typing import Annotated, Literal
from pydantic import Field, TypeAdapter, model_validator
from app.schemas.agent import FrozenModel, KnowledgeMetadata
from app.schemas.agent_v5 import RoutingSummary, ExecutionSummary, AgentResult
from app.schemas.academic_runtime import AcademicMetadata
from app.schemas.orchestration_v5 import MultiAgentMessageMetadata
from app.schemas.planner_loop_v5 import PlannerLoopMetadata


class SingleState(FrozenModel):
    agent_id: str | None = None
    answer_status: Literal['pending','answered','insufficient_evidence','needs_clarification','needs_split','pending_confirmation','failed','interrupted'] = 'pending'
    knowledge: KnowledgeMetadata | None = None
    academic: AcademicMetadata | None = None
    preview_ids: list[str] = Field(default_factory=list,max_length=4)
    execution: ExecutionSummary = Field(default_factory=ExecutionSummary)

    @model_validator(mode='after')
    def capability(self):
        if self.agent_id!=self.execution.agent_id: raise ValueError('Execution identity mismatch')
        if self.knowledge and self.agent_id!='knowledge_agent': raise ValueError('Knowledge capability')
        if self.academic and self.agent_id!='academic_agent': raise ValueError('Academic capability')
        if self.preview_ids and self.agent_id not in ('venue_agent','billing_agent'): raise ValueError('Preview capability')
        if self.execution.status=='completed':
            refs=self.academic.cited_source_ids if self.academic else self.knowledge.cited_source_ids if self.knowledge else []
            AgentResult(agent_id=self.agent_id,answer_status=self.answer_status,cited_source_ids=refs,preview_ids=self.preview_ids)
            if self.agent_id=='academic_agent' and (not self.academic or self.answer_status=='answered' and not refs):
                raise ValueError('Missing paper evidence')
        return self


class Envelope(FrozenModel):
    schema_version: Literal[5] = 5
    answer_mode: Literal['auto'] = 'auto'
    routing: RoutingSummary


class SingleMetadata(Envelope):
    execution_kind: Literal['single'] = 'single'
    state: SingleState = Field(default_factory=SingleState)

    @model_validator(mode='after')
    def route(self):
        state=self.state
        if state.agent_id and (self.routing.route_type!='single_agent' or self.routing.target_agents!=[state.agent_id]):
            raise ValueError('Execution route mismatch')
        if state.execution.status=='skipped':
            if self.routing.route_type=='single_agent' or state.answer_status!=('needs_split' if self.routing.route_type=='multi_agent' else 'needs_clarification'):
                raise ValueError('Skipped route mismatch')
        return self


class ParallelMetadata(Envelope):
    execution_kind: Literal['independent_parallel'] = 'independent_parallel'
    state: MultiAgentMessageMetadata

    @model_validator(mode='after')
    def route(self):
        if self.routing!=self.state.routing: raise ValueError('Route mismatch')
        return self


class LoopMetadata(Envelope):
    execution_kind: Literal['planner_loop'] = 'planner_loop'
    state: PlannerLoopMetadata

    @model_validator(mode='after')
    def route(self):
        if self.routing!=self.state.routing: raise ValueError('Route mismatch')
        return self


MetadataV5 = Annotated[SingleMetadata | ParallelMetadata | LoopMetadata,Field(discriminator='execution_kind')]
METADATA_V5 = TypeAdapter(MetadataV5)


def wrap_loop(state):
    return LoopMetadata(routing=state['routing'],state=state).model_dump()


def wrap_parallel(state):
    return ParallelMetadata(routing=state['routing'],state=state).model_dump()
