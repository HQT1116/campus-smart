from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


DegradedStep = Literal['rewrite_unavailable', 'bm25_unavailable', 'dense_unavailable', 'rerank_unavailable']


class QueryRewrite(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    rewritten_query: str = Field(min_length=1, max_length=1000)
    needs_clarification: bool


class KnowledgeSource(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_id: str
    document_id: str
    version_id: str
    version: int
    chunk_id: str
    title: str
    heading_path: list[str] = Field(default_factory=list)
    line_start: int | None = None
    line_end: int | None = None
    page_start: int | None = None
    page_end: int | None = None
    content_hash: str
    excerpt: str
    source_url: str | None = None


class RetrievalResult(BaseModel):
    status: Literal['matched', 'no_evidence']
    knowledge_base_revision: int
    sources: list[KnowledgeSource] = Field(default_factory=list)
    degraded_steps: list[DegradedStep] = Field(default_factory=list)
