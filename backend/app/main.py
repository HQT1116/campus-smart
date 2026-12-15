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
from app.repositories.tools import ToolRepository
from app.services.tools import ToolExecutor
from app.services.agent import AgentService
from app.services.business import BusinessQueryService
from app.adapters.business import SQLBusinessAdapter
from app.repositories.business import BusinessRepository
from app.services.workflow import BusinessWorkflowService
from app.api.chat import router as chat_router
from app.api.demo import router as demo_router
from app.api.health import router as health_router
from app.api.knowledge import router as knowledge_router

log = logging.getLogger(__name__)


def create_app(settings=None, llm=None, cache=None, rag=None):
    settings = settings or Settings()
    database = Database(settings.mysql_url)
    repo = ChatRepository(database, settings)
    model = llm if llm is not None else (OpenAIModel(settings) if settings.model_configured else None)
    cache = cache if cache is not None else RedisMemoryStore(settings)
    memory = MemoryService(repo, cache, model, settings)
    knowledge_repo = None
    embedding = vector = lexical = reranker = None
    if settings.rag_enabled:
        from app.repositories.knowledge import KnowledgeRepository
        knowledge_repo = KnowledgeRepository(database, settings)
        if rag is None:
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
    executor = ToolExecutor(business, tool_repo, settings, workflow=workflow)
    agent = AgentService(model, executor, settings) if settings.agent_enabled else None
    chat = ChatService(repo, memory, model, settings, rag, agent)

    async def recover_once():
        try:
            await repo.recover()
            if database.engine:
                await tool_repo.recover()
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
            await cache.close()
            if model and hasattr(model, "close"):
                await model.close()
            if embedding:
                await embedding.close()
            if vector:
                await vector.close()
            if lexical:
                await lexical.close()
            if reranker:
                await reranker.close()
            await database.close()

    app = FastAPI(title="Campus Intelligent Service Platform", version="0.2.0", lifespan=lifespan)
    app.state.settings, app.state.database, app.state.repo = settings, database, repo
    app.state.chat, app.state.memory, app.state.cache = chat, memory, cache
    app.state.knowledge_repo = knowledge_repo
    app.state.tool_repo = tool_repo
    app.state.business, app.state.workflow = business, workflow
    app.state.tool_executor = executor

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
    return app


app = create_app()
