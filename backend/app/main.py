import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.core.errors import AppError, envelope, current_request_id
from app.adapters.database import Database
from app.adapters.llm import OpenAIModel
from app.adapters.memory import RedisMemoryStore
from app.repositories.chat import ChatRepository
from app.services.memory import MemoryService
from app.services.chat import ChatService
from app.services.intent import IntentRoutingService
from app.services.intent_matchers import EmbeddingIntentMatcher, KeywordIntentMatcher
from app.repositories.tools import ToolRepository
from app.services.tools import ToolExecutor
from app.services.agent import AgentService
from app.services.agent import specialist_policy
from app.services.agents.base import AgentRegistry
from app.services.agents.general import GeneralAgent
from app.services.agents.knowledge import KnowledgeAgent
from app.services.agents.business import BusinessAgent
from app.services.dispatch import SingleAgentDispatcher
from app.services.planner import PlannerService
from app.services.orchestration import MultiAgentOrchestrator
from app.services.business import BusinessQueryService
from app.adapters.business import SQLBusinessAdapter
from app.repositories.business import BusinessRepository
from app.services.workflow import BusinessWorkflowService
from app.services.ingestion import IngestionService
from app.services.knowledge_upload import KnowledgeUploadService
from app.services.remote_knowledge_importer import RemoteKnowledgeImporter
from app.api.chat import router as chat_router
from app.api.demo import router as demo_router
from app.api.health import router as health_router
from app.api.knowledge import router as knowledge_router
from app.api.intent import router as intent_router

log = logging.getLogger(__name__)


def create_app(settings=None, llm=None, cache=None, rag=None, intent_classifier=None, agent_registry=None, planner_model=None,
               planner_loop_model=None, action_model=None, memory_extraction=None,memory_embedding=None,memory_vector=None,memory_recall=None,memory_profile_extraction=None):
    settings = settings or Settings()
    database = Database(settings.mysql_url)
    repo = ChatRepository(database, settings)
    model = llm if llm is not None else (OpenAIModel(settings) if settings.model_configured else None)
    cache = cache if cache is not None else RedisMemoryStore(settings)
    memory = MemoryService(repo, cache, model, settings)
    from app.repositories.memory import MemoryRepository
    memory_repo=MemoryRepository(database,repo,settings)
    repo.memory_repo=memory_repo
    compaction=search=management=profiles=None
    if settings.three_level_memory_enabled:
        from app.adapters.embedding import OpenAIEmbedding
        from app.adapters.private_memory import PrivateMemoryVectorStore
        from app.adapters.memory_extraction import MemoryExtractionModel
        from app.adapters.memory_recall import MemoryRecallModel
        from app.services.memory_compaction import MemoryCompactionService
        from app.services.memory_profiles import MemoryProfileService
        from app.adapters.profile_extraction import ProfileExtractionModel
        from app.services.memory_search import MemorySearchService,RecallController
        memory_embedding=memory_embedding or OpenAIEmbedding(settings)
        memory_vector=memory_vector or PrivateMemoryVectorStore(settings)
        compaction=MemoryCompactionService(memory_repo,memory_extraction or MemoryExtractionModel(model,settings),memory_embedding,memory_vector,settings)
        profiles=MemoryProfileService(memory_repo,memory_profile_extraction or ProfileExtractionModel(model,settings),memory_embedding,memory_vector,settings)
        search=MemorySearchService(memory_repo,memory_embedding,memory_vector,settings)
        memory.recall_controller=RecallController(memory_recall or MemoryRecallModel(model,settings),search,settings)
        from app.services.memory_management import MemoryManagementService
        management=MemoryManagementService(memory_repo,memory_embedding,memory_vector,settings)
    # Intent branches are independent.  The LLM classifier, optional embedding
    # matcher and deterministic keyword matcher run in parallel per request;
    # the routing service fuses whichever branches return valid results.
    intent_embedding = None
    if settings.intent_enabled and settings.embedding_configured:
        from app.adapters.embedding import OpenAIEmbedding
        intent_embedding = OpenAIEmbedding(settings)
    intent = IntentRoutingService(repo, intent_classifier if intent_classifier is not None else model, settings,
        semantic_matcher=EmbeddingIntentMatcher(intent_embedding, academic=settings.academic_enabled,
            min_confidence=settings.intent_min_confidence) if intent_embedding else None,
        keyword_matcher=KeywordIntentMatcher(academic=settings.academic_enabled))
    knowledge_repo = None
    embedding = vector = lexical = reranker = None
    if settings.rag_enabled:
        from app.repositories.knowledge import KnowledgeRepository
        knowledge_repo = KnowledgeRepository(database, settings)
        if rag is None and not settings.mcp_enabled:
            from app.adapters.embedding import OpenAIEmbedding
            from app.adapters.vector import ChromaVectorStore
            from app.services.rag import RagService
            embedding, vector = OpenAIEmbedding(settings), ChromaVectorStore(settings)
            if settings.rag_bm25_enabled:
                from app.adapters.lexical import BM25Retriever
                lexical = BM25Retriever(knowledge_repo)
            if settings.rag_rerank_enabled:
                from app.adapters.rerank import HTTPReranker, LocalReranker
                reranker = LocalReranker(settings) if settings.rerank_provider == 'local' else HTTPReranker(settings)
            rag = RagService(knowledge_repo, embedding, vector, settings, lexical=lexical, reranker=reranker, rewriter=model)
    tool_repo = ToolRepository(database, repo)
    business = BusinessQueryService(SQLBusinessAdapter(database))
    workflow = BusinessWorkflowService(BusinessRepository(database, repo))
    gateway = None
    if settings.mcp_enabled:
        from app.bootstrap.mcp import build_gateway
        gateway = build_gateway(settings, tool_repo)
        if settings.rag_enabled and rag is None:
            from app.adapters.remote_rag import RemoteRagService
            rag = RemoteRagService(gateway, settings)
    knowledge_upload = None
    if (settings.rag_enabled and not settings.mcp_enabled and knowledge_repo is not None
            and rag is not None and all(hasattr(rag, name) for name in ("embedding", "vector"))):
        knowledge_upload = KnowledgeUploadService(
            IngestionService(knowledge_repo, rag.embedding, rag.vector, settings),
            knowledge_repo, settings,
        )
    elif settings.rag_enabled and settings.mcp_enabled:
        knowledge_upload = RemoteKnowledgeImporter(settings)
    if settings.rag_enabled:
        from app.services.intent_catalog import PublishedCatalog
        provider = knowledge_upload if settings.mcp_enabled else knowledge_repo
        if provider is not None:
            intent.catalog_provider = PublishedCatalog(provider).get
    if rag is not None:
        from app.services.knowledge_reading import KnowledgeReadingService
        rag = KnowledgeReadingService(rag, model, settings)
    executor = ToolExecutor(business, tool_repo, settings, workflow=workflow, gateway=gateway)
    agent = AgentService(model, executor, settings) if settings.agent_enabled else None
    from app.adapters.agent_runtime import StructuredAgentModel
    structured=StructuredAgentModel(model)
    from app.services.academic_runtime import AcademicRuntime
    from app.services.agents.academic import AcademicAgent
    if agent: agent.memory=memory;agent.memory_consumer='tools_agent'
    registry = agent_registry if agent_registry is not None else AgentRegistry([
        GeneralAgent(memory, model, settings), KnowledgeAgent(memory, rag, model, settings),
        *[BusinessAgent(identity, memory, AgentService(model, executor, settings, specialist_policy(identity)), settings)
          for identity in ('venue_agent','billing_agent')],
        *([AcademicAgent(AcademicRuntime(action_model or structured,gateway,settings=settings,memory=memory))] if settings.academic_enabled else [])])
    dispatcher=SingleAgentDispatcher(registry,repo)
    if agent_registry is None:
        for identity in ('venue_agent','billing_agent'):
            specialist=registry.get(identity)
            specialist.agent.memory=memory;specialist.agent.memory_consumer=identity
    Planner=PlannerService
    Orchestrator=MultiAgentOrchestrator
    if settings.academic_enabled:
        from app.services.planner_v5 import PlannerService as Planner
        from app.services.orchestration_v5 import MultiAgentOrchestrator as Orchestrator
    planner=Planner(planner_model if planner_model is not None else model,settings)
    planner.memory=memory
    orchestrator=Orchestrator(planner,dispatcher.executor,memory,repo,settings,tool_repo)
    from app.adapters.agent_runtime import StructuredAgentModel
    from app.repositories.agent_steps import AgentStepRepository
    from app.services.react_runtime import ReActRuntime
    from app.services.planner_loop import PlannerLoopService
    from app.services.planner_loop_orchestration import PlannerLoopOrchestrator
    if settings.academic_enabled:
        from app.services.react_runtime_v5 import ReActRuntime
        from app.services.planner_loop_v5 import PlannerLoopService
        from app.services.planner_loop_orchestration_v5 import PlannerLoopOrchestrator
    structured=StructuredAgentModel(model)
    step_repo=AgentStepRepository(database,repo)
    runtime=ReActRuntime(action_model or structured,executor,rag,step_repo,repo,settings,memory_search=search)
    if settings.academic_enabled: runtime.memory=memory
    loop_planner=PlannerLoopService(planner_loop_model or structured,settings)
    loop_planner.memory=memory
    loop=PlannerLoopOrchestrator(loop_planner,runtime,
        memory,repo,settings,tool_repo,step_repo)
    chat = ChatService(repo, memory, model, settings, rag, agent, intent=intent,
                       dispatcher=dispatcher,orchestrator=orchestrator,planner_loop=loop,compaction=compaction,profiles=profiles)

    async def recover_once():
        try:
            await repo.recover()
            if database.engine:
                await tool_repo.recover()
                await step_repo.recover()
        except Exception as exc:
            log.warning("run_recovery_unavailable error_type=%s", type(exc).__name__)

    async def recovery_loop():
        while True:
            await asyncio.sleep(30)
            await recover_once()

    @asynccontextmanager
    async def lifespan(app):
        if reranker:
            try:
                await reranker.start()
            except AppError as exc:
                log.warning('rerank_startup_failed code=%s', exc.code)
        await recover_once()
        recovery = asyncio.create_task(recovery_loop())
        try:
            yield
        finally:
            recovery.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await recovery
            await chat.close()
            if gateway:
                await gateway.client.close()
                await gateway.store.close()
            await cache.close()
            if model and hasattr(model, "close"):
                await model.close()
            if embedding:
                await embedding.close()
            if vector:
                await vector.close()
            if memory_embedding and hasattr(memory_embedding,'close'): await memory_embedding.close()
            if memory_vector and hasattr(memory_vector,'close'): await memory_vector.close()
            if intent_embedding: await intent_embedding.close()
            if lexical:
                await lexical.close()
            if reranker:
                await reranker.close()
            await database.close()

    app = FastAPI(title="Campus Intelligent Service Platform", version="0.2.0", lifespan=lifespan)
    app.state.settings, app.state.database, app.state.repo = settings, database, repo
    app.state.chat, app.state.memory, app.state.cache = chat, memory, cache
    app.state.intent = intent
    app.state.knowledge_repo = knowledge_repo
    app.state.knowledge_upload = knowledge_upload
    app.state.tool_repo = tool_repo
    app.state.business, app.state.workflow = business, workflow
    app.state.tool_executor = executor
    app.state.tool_gateway = gateway
    app.state.step_repo = step_repo
    app.state.memory_repo,app.state.memory_compaction=memory_repo,compaction
    app.state.memory_management=management
    app.state.memory_profiles=profiles

    @app.middleware("http")
    async def request_identity(request: Request, call_next):
        rid = str(uuid4())
        request.state.request_id = rid
        token = current_request_id.set(rid)
        try:
            response = await call_next(request)
            response.headers["X-Request-Id"] = rid
            return response
        finally:
            current_request_id.reset(token)

    def failure(request, status, code, message, details=None):
        rid = request.state.request_id
        error = {"code":code, "message":message, "request_id":rid}
        if details is not None:
            error["details"] = details
        return JSONResponse(status_code=status, content=envelope(request_id=rid, error=error))

    @app.exception_handler(AppError)
    async def domain_error(request, exc):
        return failure(request, exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return failure(request, 400, "VALIDATION_ERROR", "请求参数不符合接口要求。",
                       [{"field":".".join(map(str,e["loc"])), "type":e["type"]} for e in exc.errors()])

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, exc):
        log.warning("database_unavailable request_id=%s error_type=%s", request.state.request_id, type(exc).__name__)
        return failure(request, 503, "DATABASE_UNAVAILABLE", "数据库不可用，请检查 MYSQL_URL 并执行迁移。")

    app.include_router(health_router)
    app.include_router(chat_router)
    app.include_router(demo_router)
    app.include_router(knowledge_router)
    app.include_router(intent_router)
    from app.api.memories import router as memories_router
    app.include_router(memories_router)
    return app


app = create_app()
