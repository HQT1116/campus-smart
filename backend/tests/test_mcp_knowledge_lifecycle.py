from app.core.config import Settings


def test_mcp_backend_does_not_construct_public_vector_or_reranker(monkeypatch):
    from app.main import create_app
    from app.adapters.vector import ChromaVectorStore
    from app.adapters.remote_rag import RemoteRagService
    from app.services.knowledge_reading import KnowledgeReadingService
    def forbidden(*args, **kwargs): raise AssertionError('backend must not own public vector')
    monkeypatch.setattr(ChromaVectorStore, '__init__', forbidden)
    cfg = Settings(_env_file=None, mcp_enabled=True, rag_enabled=True, redis_url='redis://127.0.0.1:6379/15',
        mcp_venue_service_token='venue-test',mcp_billing_service_token='billing-test',mcp_knowledge_service_token='knowledge-test',
        embedding_base_url='https://unused.invalid',embedding_api_key='test',embedding_model='test',rag_max_cosine_distance=.5)
    app = create_app(cfg)
    assert isinstance(app.state.chat.rag, KnowledgeReadingService)
    assert isinstance(app.state.chat.rag.backend, RemoteRagService)
    assert app.state.tool_gateway is not None
