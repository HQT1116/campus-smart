"""Public-document reading contracts, independent of Agent instructions."""
from typing import Literal
from pydantic import Field, model_validator
from app.schemas.tools import StrictModel
from app.schemas.mcp import KnowledgeItem


class KnowledgeReadArgs(StrictModel):
    anchor_chunk_id: str = Field(min_length=1, max_length=128)
    mode: Literal['neighbors', 'section', 'document', 'outline'] = 'section'
    offset: int = Field(default=0, ge=0, le=10000)
    limit: int = Field(default=5, ge=1, le=10)
    context_budget: int = Field(default=4000, ge=1, le=24000)


class OutlineEntry(StrictModel):
    heading_path: list[str]
    anchor_chunk_id: str
    chunk_index: int


class KnowledgeReadResult(StrictModel):
    document_id: str
    version_id: str
    knowledge_base_revision: int = Field(ge=0)
    items: list[KnowledgeItem] = Field(max_length=10)
    outline: list[OutlineEntry] = Field(default_factory=list, max_length=200)
    total: int = Field(ge=0)
    next_offset: int = Field(ge=0)
    has_more: bool
    truncated: bool

    @model_validator(mode='after')
    def consistent(self):
        import hashlib
        if self.next_offset > self.total or self.has_more != (self.next_offset < self.total):
            raise ValueError('Invalid read cursor')
        for item in self.items:
            if (item.document_id != self.document_id or item.version_id != self.version_id
                    or hashlib.sha256(item.content.encode()).hexdigest() != item.content_hash):
                raise ValueError('Invalid document body')
        return self


class KnowledgeReadingDecision(StrictModel):
    action: Literal['finish', 'search', 'neighbors', 'section', 'document', 'outline']
    query: str | None = Field(default=None, min_length=1, max_length=1000)
    anchor_chunk_id: str | None = Field(default=None, min_length=1, max_length=128)
    offset: int = Field(default=0, ge=0, le=10000)

    @model_validator(mode='after')
    def arguments(self):
        if self.action == 'search' and not self.query:
            raise ValueError('Search requires query')
        if self.action not in ('search', 'finish') and not self.anchor_chunk_id:
            raise ValueError('Read requires anchor')
        return self
