"""Typed academic decisions and public snapshots."""
from typing import Annotated, Literal
from datetime import datetime
from pydantic import Field, TypeAdapter, model_validator
from app.schemas.agent import FrozenModel
from app.schemas.papers import PaperSearchArgs, PaperGetArgs, PaperRecord
from app.schemas.memory import MemoryObservation


class PaperSource(FrozenModel):
    source_id: str = Field(pattern=r'^(P(?:[1-9]|10)|E(?:[1-9]|[1-5][0-9]|6[0-4]))$')
    provider: Literal['arxiv'] = 'arxiv'
    paper_id: str
    version: int = Field(ge=1)
    title: str = Field(min_length=1,max_length=500)
    authors: list[str] = Field(max_length=20)
    abs_url: str
    doi: str | None = None
    published_at: str
    updated_at: str
    excerpt: str = Field(max_length=240)
    abstract_complete: bool
    observed_at: str

    @model_validator(mode='after')
    def identity(self):
        PaperGetArgs(paper_id=self.paper_id,version=self.version)
        if self.abs_url != f'https://arxiv.org/abs/{self.paper_id}v{self.version}':
            raise ValueError('Invalid paper URL')
        for value in (self.published_at,self.updated_at,self.observed_at):
            if datetime.fromisoformat(value.replace('Z','+00:00')).tzinfo is None:
                raise ValueError('Paper timestamp needs timezone')
        return self


class AcademicMetadata(FrozenModel):
    schema_version: Literal[1] = 1
    basis: Literal['abstract'] = 'abstract'
    sources: list[PaperSource] = Field(default_factory=list,max_length=10)
    cited_source_ids: list[str] = Field(default_factory=list,max_length=10)

    @model_validator(mode='after')
    def references(self):
        ids=[s.source_id for s in self.sources]
        if len(set(ids))!=len(ids) or len(set(self.cited_source_ids))!=len(self.cited_source_ids) or not set(self.cited_source_ids)<=set(ids):
            raise ValueError('Invalid academic references')
        return self


class SearchAction(FrozenModel):
    kind: Literal['academic_tool']
    name: Literal['search_papers']
    arguments: PaperSearchArgs


class GetAction(FrozenModel):
    kind: Literal['academic_tool']
    name: Literal['get_paper']
    arguments: PaperGetArgs


class AcademicFinish(FrozenModel):
    kind: Literal['finish']
    answer_status: Literal['answered','insufficient_evidence','needs_clarification']
    answer: str = Field(min_length=1,max_length=8000)
    cited_source_ids: list[str] = Field(default_factory=list,max_length=10)


AcademicToolAction = Annotated[SearchAction | GetAction, Field(discriminator='name')]
AcademicAction = Annotated[AcademicToolAction | AcademicFinish, Field(discriminator='kind')]
AcademicActionAdapter = TypeAdapter(AcademicAction)


class AcademicObservation(FrozenModel):
    step_no: int = Field(ge=1,le=3)
    name: Literal['search_papers','get_paper']
    status: Literal['succeeded','failed'] = 'succeeded'
    papers: list[PaperRecord] = Field(default_factory=list,max_length=10)
    source_ids: list[str] = Field(default_factory=list,max_length=10)
    coverage: str = ''
    cache_status: str = ''
    error: dict | None = None


class AcademicHistoryMessage(FrozenModel):
    role: Literal['user','assistant']
    content: str = Field(max_length=131072)


class AcademicRequest(FrozenModel):
    message: str = Field(min_length=1,max_length=8000)
    objective: str = Field(min_length=1,max_length=1000)
    observations: list[AcademicObservation] = Field(max_length=3)
    step_no: int = Field(ge=1,le=4)
    finish_only: bool
    history: list[AcademicHistoryMessage] = Field(default_factory=list,max_length=64)
    summary: str = Field(default='',max_length=65536)
    memory_observations: list[MemoryObservation] = Field(default_factory=list,max_length=9)


class AcademicEvent(FrozenModel):
    kind: Literal['academic_result'] = 'academic_result'
    academic: AcademicMetadata
