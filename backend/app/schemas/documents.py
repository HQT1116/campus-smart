"""Normalized PDF evidence, independent of the parser vendor."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ParsedBlock(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    block_type: Literal['heading', 'text', 'list', 'table', 'equation', 'code']
    text: str = Field(min_length=1)
    heading_path: list[str] = Field(default_factory=list)
    page_start: int = Field(ge=1, le=200)
    page_end: int = Field(ge=1, le=200)


class ParsedDocument(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    page_count: int = Field(ge=1, le=200)
    blocks: list[ParsedBlock] = Field(min_length=1, max_length=20000)
