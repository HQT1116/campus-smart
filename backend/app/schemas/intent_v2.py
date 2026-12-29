"""Strict classification and non-executable routing contracts."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

IntentId = Literal['general', 'knowledge', 'venue', 'billing', 'academic']
AgentId = Literal['general_agent', 'knowledge_agent', 'venue_agent', 'billing_agent', 'academic_agent']
TARGET_AGENTS: dict[IntentId, AgentId] = {
    'general': 'general_agent', 'knowledge': 'knowledge_agent',
    'venue': 'venue_agent', 'billing': 'billing_agent', 'academic': 'academic_agent',
}
Score = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]


class IntentRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    conversation_id: UUID
    message: str = Field(strict=True, min_length=1, max_length=8000)

    @field_validator('message')
    @classmethod
    def nonempty_message(cls, value):
        if not value.strip():
            raise ValueError('消息不能为空')
        return value.strip()


class IntentScoresV2(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    general: Score
    knowledge: Score
    venue: Score
    billing: Score
    academic: Score


class IntentClassificationV2(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    scores: IntentScoresV2
    needs_clarification: bool


class IntentRouteV2(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    schema_version: Literal[2] = 2
    route_type: Literal['single_agent', 'multi_agent', 'clarification']
    intents: list[IntentId] = Field(max_length=5)
    target_agents: list[AgentId] = Field(max_length=5)
    scores: IntentScoresV2
    reason_code: Literal['simple_expression', 'single_intent', 'multiple_intents', 'ambiguous_intent', 'low_confidence']
    clarification_question: str | None
    source: Literal['prefilter', 'llm', 'fusion', 'fallback']
    elapsed_ms: int = Field(ge=0)
    context_version: int = Field(ge=0)
    execution_status: Literal['not_dispatched'] = 'not_dispatched'

    @model_validator(mode='after')
    def consistent_decision(self):
        if len(set(self.intents)) != len(self.intents):
            raise ValueError('Duplicate intents')
        if self.target_agents != [TARGET_AGENTS[intent] for intent in self.intents]:
            raise ValueError('Targets must match intents')
        if self.route_type == 'clarification':
            if self.intents or not self.clarification_question or not self.clarification_question.strip():
                raise ValueError('Clarification requires a question and no targets')
            if self.reason_code not in ('ambiguous_intent', 'low_confidence') or self.source not in ('llm', 'fusion'):
                raise ValueError('Invalid clarification reason')
        else:
            if self.clarification_question is not None:
                raise ValueError('Unexpected clarification question')
            if self.route_type == 'single_agent':
                if len(self.intents) != 1 or self.reason_code not in ('single_intent', 'simple_expression'):
                    raise ValueError('Single route requires one intent')
            elif len(self.intents) < 2 or self.reason_code != 'multiple_intents':
                raise ValueError('Multiple route requires multiple intents')
        if self.source == 'prefilter':
            if self.intents != ['general'] or self.reason_code != 'simple_expression':
                raise ValueError('Prefilter handles only pure simple expressions')
        elif self.reason_code == 'simple_expression':
            raise ValueError('Simple expressions must come from prefilter')
        return self
