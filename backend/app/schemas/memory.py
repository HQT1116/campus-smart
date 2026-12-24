"""Private historical context; never business authorization or public evidence."""
from typing import Annotated, Literal
from datetime import datetime, timezone
from pydantic import Field, TypeAdapter, model_validator, StringConstraints
from app.schemas.agent import FrozenModel
from app.schemas.memory_retrieval import MemoryRetrievalArgs,MemoryRetrievalResult

MemoryKind = Literal['episodic', 'preference']
PreferenceKey = Annotated[str,StringConstraints(min_length=1,max_length=64,pattern=r'^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$')]


class WorkingMessage(FrozenModel):
    id: str
    run_id: str
    seq: int = Field(ge=1)
    role: Literal['user','assistant']
    content: str
    source_time: str


class PreferenceCandidate(FrozenModel):
    preference_key: PreferenceKey
    value: str = Field(min_length=1,max_length=80)
    basis: Literal['explicit','inferred']
    confidence: float = Field(ge=0,le=1,allow_inf_nan=False)
    source_message_ids: list[str] = Field(min_length=1,max_length=25)


class EpisodeDraft(FrozenModel):
    summary: str = Field(min_length=1,max_length=4000)
    source_message_ids: list[str] = Field(min_length=1,max_length=5)

    @model_validator(mode='after')
    def valid_summary(self):
        if not self.summary.strip() or len(set(self.source_message_ids))!=len(self.source_message_ids): raise ValueError('Invalid compaction source')
        return self


class CompactionDraft(EpisodeDraft):
    # Read old persisted drafts and injected adapters; new episodes ignore these.
    preferences: list[PreferenceCandidate] = Field(default_factory=list,max_length=3)


class ProfileDraft(FrozenModel):
    preferences: list[PreferenceCandidate] = Field(max_length=3)


class MemorySearchArgs(FrozenModel):
    query: str = Field(min_length=1,max_length=500)
    mode: Literal['semantic','conversation_start'] = 'semantic'
    kinds: list[MemoryKind] = Field(default_factory=lambda:['episodic','preference'],min_length=1,max_length=2)
    top_k: int = Field(default=3,ge=1,le=3)
    scope: Literal['current_conversation','all_conversations'] = 'current_conversation'

    @model_validator(mode='after')
    def valid_query(self):
        from app.adapters.tokens import Utf8TokenCounter
        if not self.query.strip() or len(set(self.kinds)) != len(self.kinds) or Utf8TokenCounter().count_text(self.query)>512:
            raise ValueError('Invalid memory query')
        return self


class MemoryHit(FrozenModel):
    memory_id: str
    kind: MemoryKind
    text: str
    record_version: int
    source_conversation_id: str | None
    source_message_ids: list[str]
    source_time: str
    basis: str | None = None
    historical_only: Literal[True] = True


class MemorySearchResult(FrozenModel):
    status: Literal['matched','empty','unavailable','limit_reached']
    mode: Literal['semantic','conversation_start'] = 'semantic'
    items: list[MemoryHit] = Field(default_factory=list,max_length=3)
    degraded_code: str | None = None


class MemorySourceArgs(FrozenModel):
    memory_id: str = Field(min_length=1,max_length=36)
    offset: int = Field(default=0,ge=0,le=4)
    limit: int = Field(default=5,ge=1,le=5)


class SourceMessage(WorkingMessage):
    content_truncated: bool = False


class MemorySource(FrozenModel):
    memory_id: str
    record_version: int = Field(ge=1)
    source_conversation_id: str
    messages: list[SourceMessage] = Field(max_length=5)
    offset: int = Field(default=0,ge=0,le=4)
    limit: int = Field(default=5,ge=1,le=5)
    next_offset: int | None = Field(default=None,ge=0,le=4)
    historical_only: Literal[True] = True
    conversation_start: bool = False


class MemorySourceResult(FrozenModel):
    operation: Literal['read_source'] = 'read_source'
    status: Literal['matched','empty','unavailable','limit_reached']
    source: MemorySource | None = None
    degraded_code: str | None = None


class ChatHistoryArgs(FrozenModel):
    scope: Literal['current_conversation','all_conversations'] = 'current_conversation'
    role: Literal['user','assistant','all'] = 'user'
    keywords: list[str] = Field(default_factory=list,max_length=5)
    keyword_match: Literal['all','any'] = 'all'
    start_time: str | None = None
    end_time: str | None = None
    order: Literal['asc','desc'] = 'asc'
    limit: int = Field(default=20,ge=1,le=50)
    cursor: str | None = Field(default=None,min_length=1,max_length=64)

    @model_validator(mode='after')
    def valid_filters(self):
        if any(not k.strip() or len(k)>80 for k in self.keywords): raise ValueError('Invalid keywords')
        times=[]
        for value in (self.start_time,self.end_time):
            if value is None: times.append(None);continue
            parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None: raise ValueError('Timezone required')
            times.append(parsed.astimezone(timezone.utc))
        if all(t is not None for t in times) and times[0]>=times[1]: raise ValueError('Invalid time interval')
        return self


class HistoryMessage(SourceMessage):
    conversation_id: str


class ChatHistoryResult(FrozenModel):
    operation: Literal['query_history'] = 'query_history'
    status: Literal['matched','empty','unavailable','limit_reached']
    query_id: str | None = None
    filters: ChatHistoryArgs | None = None
    messages: list[HistoryMessage] = Field(default_factory=list,max_length=50)
    total_matches: int = Field(default=0,ge=0)
    offset: int = Field(default=0,ge=0)
    next_cursor: str | None = None
    has_more: bool = False
    complete: bool = False
    degraded_code: str | None = None


MemoryObservation = MemorySearchResult | MemorySourceResult | ChatHistoryResult | MemoryRetrievalResult


class ContinueRecall(FrozenModel):
    kind: Literal['continue']


class SearchRecall(FrozenModel):
    kind: Literal['search']
    arguments: MemorySearchArgs


class ReadSourceRecall(FrozenModel):
    kind: Literal['read_source']
    arguments: MemorySourceArgs


class QueryHistoryRecall(FrozenModel):
    kind: Literal['query_history']
    arguments: ChatHistoryArgs


class RetrieveRecall(FrozenModel):
    kind: Literal['retrieve']
    arguments: MemoryRetrievalArgs


RecallDecision = Annotated[ContinueRecall | SearchRecall | ReadSourceRecall | QueryHistoryRecall | RetrieveRecall, Field(discriminator='kind')]
RecallAdapter = TypeAdapter(RecallDecision)


class RecallRequest(FrozenModel):
    agent_id: str
    message: str
    history: list[dict[str,str]]
    observations: list[MemoryObservation]
    remaining_searches: int
    remaining_source_reads: int = 0
    remaining_history_queries: int = 0
    remaining_retrievals: int = 0
    retrieval_protocol: Literal['legacy','unified']='legacy'
    current_time: str|None=None
    user_timezone: Literal['Asia/Shanghai']='Asia/Shanghai'
    working_archived_through_seq: int = Field(default=0,ge=0)
    execution_state: dict | None = None


class MemoryActivity(FrozenModel):
    activity_id: str
    operation: Literal['compact','profile','search','read_source','query_history','retrieve']
    consumer_id: str
    status: Literal['running','succeeded','empty','deferred','failed','interrupted']
    result_count: int = Field(default=0,ge=0)
    elapsed_ms: int = Field(default=0,ge=0)
    error_code: str | None = None


class CompactionOutcome(FrozenModel):
    status: Literal['skipped','committed','deferred','failed']
    error_code: str | None = None


class MemoryEditRequest(FrozenModel):
    value: str = Field(min_length=1,max_length=80)
    expected_version: int = Field(ge=0)


class MemoryDeleteRequest(FrozenModel):
    expected_version: int = Field(ge=1)
