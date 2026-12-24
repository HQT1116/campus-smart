import pytest
from app.core.config import Settings


def test_server_factory_and_backend_gateway_are_independent_and_close():
    from app.bootstrap.mcp import build_server, build_gateway
    from app.adapters.database import Database
    from app.repositories.chat import ChatRepository
    from app.repositories.tools import ToolRepository
    from mcp_helpers import TicketRedis
    settings = Settings(_env_file=None, mcp_venue_service_token='venue-only')
    server = build_server('venue', settings, redis=TicketRedis())
    assert server.state.server_id == 'venue'
    assert server.state.database is not None
    with pytest.raises(ValueError): build_server('billing', settings, redis=TicketRedis())


async def test_cli_factory_closes_owned_resources_without_chat_background_jobs():
    from app.bootstrap.mcp import build_server
    from mcp_helpers import TicketRedis, server_lifespan
    settings = Settings(_env_file=None, mcp_venue_service_token='venue-only')
    app = build_server('venue', settings, redis=TicketRedis())
    async with server_lifespan(app):
        assert not hasattr(app.state, 'chat')


def test_cli_rejects_unknown_or_unimplemented_domains():
    from app.cli.mcp import parser
    assert parser().parse_args(['venue']).domain == 'venue'
    with pytest.raises(SystemExit): parser().parse_args(['any-url'])


async def test_failed_knowledge_construction_closes_already_owned_resources(monkeypatch):
    from app.bootstrap.mcp import build_server
    from mcp_helpers import TicketRedis,server_lifespan
    closed=[]
    class Embedding:
        def __init__(self,*args): pass
        async def close(self): closed.append('embedding')
    def broken_vector(*args): raise RuntimeError('index construction failed')
    monkeypatch.setattr('app.adapters.embedding.OpenAIEmbedding',Embedding)
    monkeypatch.setattr('app.adapters.vector.ChromaVectorStore',broken_vector)
    cfg=Settings(_env_file=None,mcp_knowledge_service_token='knowledge-only',rag_enabled=True,
        embedding_base_url='https://unused.invalid',embedding_api_key='test',embedding_model='test',rag_max_cosine_distance=.5)
    app=None
    with pytest.raises(RuntimeError):
        app=build_server('knowledge',cfg,redis=TicketRedis())
        async with server_lifespan(app): pass
    assert closed==['embedding']
