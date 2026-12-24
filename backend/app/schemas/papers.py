"""Strict abstract-only paper contracts."""
import re
from datetime import date, datetime
from typing import Annotated, Literal
from pydantic import Field, field_validator, model_validator
from app.schemas.tools import StrictModel

PAPER_ID = r'^(?:[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}|[a-z][a-z0-9-]*(?:\.[A-Z]{2})?/[0-9]{2}(?:0[1-9]|1[0-2])[0-9]{3})$'
Category = Annotated[str, Field(min_length=1, max_length=40, pattern=r'^[a-z][a-z0-9-]*(?:\.[A-Z]{2})?$')]
Author = Annotated[str, Field(min_length=1, max_length=100)]


class PaperSearchArgs(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    authors: list[Author] = Field(default_factory=list, max_length=3)
    categories: list[Category] = Field(default_factory=list, max_length=3)
    submitted_from: str | None = None
    submitted_to: str | None = None
    sort: Literal['relevance','submitted_desc','updated_desc'] = 'relevance'
    limit: int = Field(default=5, ge=1, le=10)
    offset: int = Field(default=0, ge=0, le=40)

    @model_validator(mode='after')
    def filters(self):
        if not self.query.strip() or any(not author.strip() for author in self.authors): raise ValueError('Empty search')
        for value in (self.submitted_from, self.submitted_to):
            if value is not None and (not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value) or not date.fromisoformat(value)):
                raise ValueError('Invalid date')
        if self.submitted_from and self.submitted_to and self.submitted_from > self.submitted_to: raise ValueError('Reversed dates')
        if self.offset + self.limit > 50: raise ValueError('Search window exceeded')
        return self


class PaperGetArgs(StrictModel):
    paper_id: str = Field(pattern=PAPER_ID)
    version: int | None = Field(default=None, ge=1, le=10000)


class PaperRecord(StrictModel):
    provider: Literal['arxiv'] = 'arxiv'
    paper_id: str = Field(pattern=PAPER_ID)
    version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=500)
    authors: list[Author] = Field(min_length=1, max_length=20)
    abstract: str = Field(min_length=1, max_length=4000)
    categories: list[Category] = Field(min_length=1, max_length=20)
    published_at: str
    updated_at: str
    abs_url: str
    doi: str | None = Field(default=None, max_length=256)
    fetched_at: str
    abstract_complete: bool
    abstract_original_chars: int = Field(ge=1)
    authors_complete: bool

    @model_validator(mode='after')
    def provenance(self):
        if self.abs_url != f'https://arxiv.org/abs/{self.paper_id}v{self.version}': raise ValueError('Invalid arXiv URL')
        for value in (self.published_at, self.updated_at, self.fetched_at):
            parsed = datetime.fromisoformat(value.replace('Z','+00:00'))
            if parsed.tzinfo is None: raise ValueError('Timestamp needs timezone')
        if self.abstract_complete != (len(self.abstract) == self.abstract_original_chars): raise ValueError('Invalid abstract completeness')
        if self.abstract_original_chars < len(self.abstract): raise ValueError('Invalid abstract length')
        return self


class PaperSearchResult(StrictModel):
    items: list[PaperRecord] = Field(max_length=10)
    returned_count: int = Field(ge=0, le=10)
    total_matches: int = Field(ge=0)
    offset: int = Field(ge=0, le=40)
    next_offset: int | None = Field(default=None, ge=0, le=50)
    has_more: bool
    coverage: Literal['page','bounded_window']
    query_filters: PaperSearchArgs
    cache_status: Literal['hit','miss']
    fetched_at: str
    @model_validator(mode='after')
    def pagination(self):
        if self.returned_count != len(self.items) or self.offset != self.query_filters.offset: raise ValueError('Invalid page')
        if self.returned_count>self.query_filters.limit or self.total_matches<self.returned_count: raise ValueError('Invalid page count')
        if len({(p.paper_id,p.version) for p in self.items})!=len(self.items): raise ValueError('Duplicate paper')
        if self.has_more!=(self.offset+self.returned_count<self.total_matches): raise ValueError('Invalid coverage')
        if self.next_offset is not None and self.next_offset != self.offset+self.returned_count: raise ValueError('Skipped page records')
        if self.next_offset is not None and not self.has_more: raise ValueError('Invalid next page')
        if self.coverage=='bounded_window' and self.offset+self.returned_count<50: raise ValueError('Invalid bounded window')
        return self


class PaperGetResult(StrictModel):
    paper: PaperRecord
    cache_status: Literal['hit','miss']
    fetched_at: str
