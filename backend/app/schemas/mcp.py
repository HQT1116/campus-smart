"""Application contracts independent of the MCP SDK."""
from dataclasses import dataclass
from typing import Any, Literal
from pydantic import Field, model_validator
from app.schemas.knowledge import KnowledgeSource, DegradedStep
from app.schemas.tools import StrictModel, BillResult, ReservationResult, ToolContext, RuntimeToolContext

ServerId = Literal['venue', 'billing', 'knowledge', 'academic']
Projection = Literal['legacy_v1', 'runtime_v1']


class RuntimeBill(StrictModel):
    bill_id: str
    bill_type: str
    amount_cents: int = Field(ge=1, le=10000000)
    due_date: str
    status: str


class RuntimeBills(StrictModel):
    simulated: Literal[True] = True
    items: list[RuntimeBill] = Field(max_length=20)
    complete: bool


class RuntimeReservations(ReservationResult):
    complete: bool


class CorrelatedToolContext(ToolContext):
    tool_call_id: str


class CorrelatedRuntimeToolContext(RuntimeToolContext):
    tool_call_id: str


class WireResult(StrictModel):
    contract_version: Literal[1] = 1
    data: dict[str, Any]


class Invocation(StrictModel):
    server_id: ServerId
    name: str
    contract_version: Literal[1] = 1
    arguments_digest: str
    context: dict[str, Any]
    tool_call_id: str
    projection_mode: Projection
    expires_at: float = Field(allow_inf_nan=False)
    request_id: str
    working_history: list[dict[str, str]] = Field(default_factory=list, max_length=8)
    rewrite_reserved: bool = False

    @model_validator(mode='after')
    def history_boundary(self):
        import json
        if len(json.dumps(self.working_history,ensure_ascii=False).encode())>4000: raise ValueError('History limit')
        if any(set(row)!={'role','content'} or row['role'] not in ('user','assistant') for row in self.working_history):
            raise ValueError('Invalid working history')
        if self.server_id!='knowledge' and (self.working_history or self.rewrite_reserved): raise ValueError('Domain history boundary')
        if bool(self.working_history)!=self.rewrite_reserved: raise ValueError('Rewrite budget boundary')
        return self


class SourceReadInvocation(StrictModel):
    operation: Literal['source_read'] = 'source_read'
    user_id: str = Field(min_length=1)
    chunk_id: str = Field(min_length=1, max_length=128)
    expires_at: float = Field(allow_inf_nan=False)


class KnowledgeSearchArgs(StrictModel):
    query: str = Field(min_length=1, max_length=1000)
    context_budget: int | None = Field(default=None, ge=1, le=24000)
    document_id: str | None = Field(default=None, min_length=1, max_length=128)
    @model_validator(mode='after')
    def nonempty(self):
        if not self.query.strip(): raise ValueError('Empty query')
        return self


class KnowledgeItem(StrictModel):
    id: str
    document_id: str
    version_id: str
    version: int
    title: str
    content: str
    content_hash: str
    chunk_index: int | None = None
    heading_path: list[str] = Field(default_factory=list)
    line_start: int | None = None
    line_end: int | None = None
    page_start: int | None = None
    page_end: int | None = None
    source_url: str | None = None


class KnowledgeSearchResult(StrictModel):
    status: Literal['matched', 'no_evidence']
    knowledge_base_revision: int = Field(ge=0)
    knowledge_base_id: str
    sources: list[KnowledgeSource] = Field(max_length=10)
    items: list[KnowledgeItem] = Field(max_length=10)
    degraded_steps: list[DegradedStep] = Field(default_factory=list, max_length=4)
    needs_clarification: bool = False

    @model_validator(mode='after')
    def actual_evidence(self):
        import hashlib
        items = {item.id:item for item in self.items}
        if len(items) != len(self.items) or {source.chunk_id for source in self.sources} != set(items):
            raise ValueError('Sources and body differ')
        if (self.status == 'matched') != bool(self.sources): raise ValueError('Evidence status mismatch')
        for source in self.sources:
            item = items[source.chunk_id]
            if (source.version_id != item.version_id or source.content_hash != item.content_hash
                    or source.document_id != item.document_id or source.version != item.version
                    or hashlib.sha256(item.content.encode()).hexdigest() != item.content_hash):
                raise ValueError('Evidence digest mismatch')
        return self


@dataclass(frozen=True)
class GatewayCallContext:
    context: ToolContext | RuntimeToolContext
    deadline: float
    budget: Any = None
    action_reserved: bool = False
    agent_id: str | None = None
    purpose: str | None = None


@dataclass(frozen=True)
class GatewayResult:
    data: dict
    tool_call_id: str
    cache_status: str = 'disabled'
