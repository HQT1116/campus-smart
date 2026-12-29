"""Construct only the resources owned by a gateway or domain server."""
from contextlib import asynccontextmanager,AsyncExitStack
from app.adapters.mcp_context import McpInvocationStore


def invocation_store(settings, redis=None):
    if redis is None:
        from redis.asyncio import Redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry
        redis = Redis.from_url(settings.redis_url, decode_responses=True,
            socket_connect_timeout=settings.redis_connect_timeout_seconds,
            socket_timeout=settings.redis_socket_timeout_seconds, retry=Retry(NoBackoff(), 0))
    return McpInvocationStore(redis, ttl=settings.mcp_ticket_ttl_seconds,
        namespace=f'campus:{settings.app_env}:mcp:invocation:')


def build_gateway(settings, audit, *, redis=None, transport=None):
    from app.adapters.mcp_client import McpClientAdapter
    from app.services.tool_gateway import ToolGateway
    return ToolGateway(McpClientAdapter(settings, transport=transport), invocation_store(settings, redis), audit, settings)


def build_server(server_id, settings, *, redis=None):
    if server_id not in ('venue', 'billing', 'knowledge', 'academic'):
        raise ValueError('Domain has not been implemented')
    if not getattr(settings, f'mcp_{server_id}_service_token').get_secret_value():
        raise ValueError('Selected MCP domain requires a service credential')
    if redis is None and not settings.redis_url: raise ValueError('MCP server requires Redis')
    if server_id=='knowledge' and not settings.rag_enabled: raise ValueError('Knowledge server requires enabled RAG')
    from app.adapters.database import Database
    from app.adapters.business import SQLBusinessAdapter
    from app.repositories.chat import ChatRepository
    from app.repositories.tools import ToolRepository
    from app.repositories.business import BusinessRepository
    from app.services.business import BusinessQueryService
    from app.services.workflow import BusinessWorkflowService
    from app.mcp_servers.common import create_business_server
    database = Database(settings.mysql_url)
    chat = ChatRepository(database, settings)
    store = invocation_store(settings, redis)
    rag = model = provider = None
    if server_id == 'academic':
        from app.adapters.arxiv import ArxivProvider
        from app.adapters.paper_cache import RedisPaperCache
        from app.services.papers import PaperService
        from app.mcp_servers.academic import create_server
        provider=ArxivProvider()
        app=create_server(settings,store,PaperService(provider,RedisPaperCache(store.redis,settings),settings))
    elif server_id == 'knowledge':
        if not settings.rag_enabled: raise ValueError('Knowledge server requires enabled RAG')
        from app.bootstrap.rag import DeferredRag
        from app.mcp_servers.knowledge import create_server
        rag = DeferredRag()
        app = create_server(settings, store, ToolRepository(database, chat), rag)
    else:
        app = create_business_server(server_id, settings, store, ToolRepository(database, chat),
            BusinessQueryService(SQLBusinessAdapter(database)), BusinessWorkflowService(BusinessRepository(database, chat)))
    original = app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(application):
        async with AsyncExitStack() as owned:
            def own(resource):
                owned.push_async_callback(resource.close)
                return resource
            own(database);own(store)
            if provider: own(provider)
            if rag:
                from app.bootstrap.rag import build_rag
                model=None
                if settings.rag_rewrite_enabled and settings.model_configured:
                    from app.adapters.llm import OpenAIModel
                    model=own(OpenAIModel(settings))
                rag.service=build_rag(settings,database,model,own=own)
                from app.services.ingestion import IngestionService
                from app.services.knowledge_upload import KnowledgeUploadService
                app.state.knowledge_import = KnowledgeUploadService(
                    IngestionService(rag.service.repository, rag.service.embedding, rag.service.vector, settings),
                    rag.service.repository, settings,
                )
            if rag and rag.reranker: await rag.reranker.start()
            async with original(application): yield
    app.router.lifespan_context = lifespan
    app.state.server_id, app.state.database = server_id, database
    return app
