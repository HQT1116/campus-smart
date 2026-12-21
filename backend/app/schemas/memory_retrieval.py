"""Model-generated, application-validated unified private retrieval protocol."""
from datetime import datetime,timedelta,timezone
from typing import Literal
from pydantic import Field,model_validator
from app.schemas.agent import FrozenModel

RetrievalKind=Literal['episodic','preference','chat_message']
RetrievalField=Literal['content','source_time','role','conversation_id','seq','source_message_ids','record_version','score','matched_by']


def utc(value):
    result=datetime.fromisoformat(value.replace('Z','+00:00'))
    if result.tzinfo is None or result.utcoffset() is None: raise ValueError('Timezone required')
    return result.astimezone(timezone.utc)


class MemoryRetrievalArgs(FrozenModel):
    mode: Literal['semantic','keyword','time','hybrid','list']
    targets: list[RetrievalKind]=Field(default_factory=lambda:['episodic','preference','chat_message'],min_length=1,max_length=3)
    query: str|None=Field(default=None,min_length=1,max_length=500)
    rewritten_query: str|None=Field(default=None,min_length=1,max_length=500)
    keywords: list[str]=Field(default_factory=list,max_length=5)
    keyword_match: Literal['all','any']='all'
    start_time: str|None=Field(default=None,max_length=64)
    end_time: str|None=Field(default=None,max_length=64)
    time_point: str|None=Field(default=None,max_length=64)
    time_window_seconds: int=Field(default=3600,ge=1,le=86400)
    scope: Literal['current_conversation','all_conversations']='current_conversation'
    role: Literal['user','assistant','all']='all'
    order: Literal['asc','desc']='asc'
    limit: int=Field(default=10,ge=1,le=50)
    return_fields: list[RetrievalField]=Field(default_factory=lambda:['content','source_time','role'],min_length=1,max_length=9)
    cursor: str|None=Field(default=None,min_length=1,max_length=64)

    @model_validator(mode='after')
    def validate_parameters(self):
        if len(set(self.targets))!=len(self.targets) or len(set(self.return_fields))!=len(self.return_fields): raise ValueError('Duplicate selection')
        if any(not k.strip() or len(k)>80 for k in self.keywords): raise ValueError('Invalid keyword')
        for value in (self.query,self.rewritten_query):
            if value is not None and (not value.strip() or len(value.encode('utf-8'))>512): raise ValueError('Invalid query')
        if self.mode in ('semantic','hybrid'):
            if not (self.query or self.rewritten_query): raise ValueError('Semantic query required')
        elif self.query is not None or self.rewritten_query is not None: raise ValueError('Query unused for this mode')
        if self.mode in ('keyword','hybrid'):
            if not self.keywords: raise ValueError('Keywords required')
        elif self.keywords: raise ValueError('Keywords unused for this mode')
        if self.time_point and (self.start_time or self.end_time): raise ValueError('Conflicting time filters')
        start,end=self.interval()
        if start and end and start>=end: raise ValueError('Invalid time interval')
        if self.mode=='time' and not (start or end): raise ValueError('Time required')
        return self

    def interval(self):
        if self.time_point:
            point=utc(self.time_point);window=timedelta(seconds=self.time_window_seconds)
            return point-window,point+window
        return utc(self.start_time) if self.start_time else None,utc(self.end_time) if self.end_time else None

    def normalized(self):
        start,end=self.interval()
        values=self.model_dump(exclude={'cursor'})
        values.update(start_time=start.isoformat() if start else None,end_time=end.isoformat() if end else None,time_point=None)
        values['targets']=sorted(values['targets']);values['return_fields']=sorted(values['return_fields'])
        values['keywords']=sorted(set(k.lower() for k in values['keywords']))
        return MemoryRetrievalArgs(**values)


class MemoryRetrievalItem(FrozenModel):
    id: str
    kind: RetrievalKind
    fields: dict[str,str|int|float|list[str]|None]
    content_truncated: bool=False


class MemoryRetrievalResult(FrozenModel):
    operation: Literal['retrieve']='retrieve'
    status: Literal['matched','empty','unavailable','limit_reached']
    mode: Literal['semantic','keyword','time','hybrid','list']
    query_id: str|None=None
    retrieval_id: str|None=None
    items: list[MemoryRetrievalItem]=Field(default_factory=list,max_length=50)
    returned_fields: list[RetrievalField]=Field(default_factory=list,max_length=9)
    total_matches: int|None=Field(default=None,ge=0)
    candidate_count: int|None=Field(default=None,ge=0)
    offset: int=Field(default=0,ge=0)
    has_more: bool=False
    next_cursor: str|None=None
    complete: bool=False
    partial: bool=True
    notices: list[str]=Field(default_factory=list,max_length=12)
    message: str=''
    degraded_code: str|None=None
