from collections.abc import AsyncIterator
from types import MappingProxyType
from typing import Protocol

from app.core.errors import AppError
from app.schemas.agent import AgentContext, AgentEvent, EFFECTIVE_MODES
from app.schemas.intent import AgentId


class SpecialistAgent(Protocol):
    agent_id: AgentId
    def stream(self, context: AgentContext, *, task_context=None) -> AsyncIterator[AgentEvent]: ...


class AgentRegistry:
    def __init__(self, agents):
        registry = {}
        for agent in agents:
            if agent.agent_id not in {*EFFECTIVE_MODES,'academic_agent'} or agent.agent_id in registry:
                raise ValueError('Invalid or duplicate agent')
            registry[agent.agent_id] = agent
        self._agents = MappingProxyType(registry)

    def get(self, agent_id: AgentId) -> SpecialistAgent:
        if agent_id not in self._agents:
            raise AppError('AGENT_TARGET_NOT_AVAILABLE', '对应服务助手暂时不可用。', 503)
        return self._agents[agent_id]
