from uuid import UUID
from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from pydantic import ValidationError
from app.api.chat import user_context, response
from app.core.errors import AppError
from app.schemas.knowledge_upload import UploadMetadata, KnowledgeImportStatus
from app.services.rag import verified_source

router = APIRouter(prefix="/api/v1/knowledge")


def _upload_service(request: Request):
    if not request.app.state.settings.rag_enabled:
        raise AppError("RAG_NOT_CONFIGURED", "校园资料服务尚未配置。", 503)
    service = getattr(request.app.state, "knowledge_upload", None)
    if service is None:
        raise AppError("KNOWLEDGE_UPLOAD_UNAVAILABLE", "当前知识库由独立服务管理，暂不支持在此上传。", 503)
    return service


@router.get("/documents")
async def documents(request: Request, user=Depends(user_context)):
    if not request.app.state.settings.rag_enabled:
        raise AppError("RAG_NOT_CONFIGURED", "校园资料服务尚未配置。", 503)
    service = getattr(request.app.state, "knowledge_upload", None)
    if service is not None and hasattr(service, 'list_documents'):
        return response(request, await service.list_documents())
    if not request.app.state.settings.mcp_enabled and request.app.state.knowledge_repo is not None:
        return response(request, await request.app.state.knowledge_repo.list_documents())
    if service is None or not hasattr(service, 'list_documents'):
        raise AppError("KNOWLEDGE_UPLOAD_UNAVAILABLE", "知识库导入服务尚未启动。", 503)


@router.post("/documents/upload", status_code=201)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    source_key: str = Form(...),
    title: str = Form(...),
    source_url: str | None = Form(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user=Depends(user_context),
):
    if request.app.state.settings.mcp_enabled and not idempotency_key:
        raise AppError("IDEMPOTENCY_KEY_REQUIRED", "MCP 模式上传必须提供 Idempotency-Key。", 400)
    service = _upload_service(request)
    try:
        metadata = UploadMetadata(source_key=source_key, title=title, source_url=source_url)
    except ValidationError as exc:
        raise AppError("DOCUMENT_METADATA_INVALID", "资料标识、标题或来源网址无效。", 400) from exc
    if idempotency_key is None:
        result = await service.upload(file, metadata)
    else:
        result = await service.upload(file, metadata, idempotency_key)
    return response(request, result)


@router.get("/imports/{idempotency_key}")
async def import_status(idempotency_key: UUID, request: Request, user=Depends(user_context)):
    service = _upload_service(request)
    if not hasattr(service, "import_status"):
        raise AppError("KNOWLEDGE_IMPORT_UNAVAILABLE", "导入状态查询暂不可用。", 503)
    return response(request, KnowledgeImportStatus.model_validate(
        await service.import_status(str(idempotency_key))).model_dump())


@router.get("/chunks/{chunk_id}")
async def chunk(chunk_id: UUID, request: Request, user=Depends(user_context)):
    repo = request.app.state.knowledge_repo
    if repo is None:
        raise AppError("KNOWLEDGE_NOT_FOUND", "资料不存在。", 404)
    rag = request.app.state.chat.rag
    if hasattr(rag, 'gateway'):
        item = await rag.source(str(chunk_id), user=user)
        item = {**item, 'chunk_id':item.get('chunk_id', item.get('id'))}
    else:
        item = verified_source(await repo.chunk(str(chunk_id)))
    allowed = ("chunk_id","document_id","version_id","version","title","heading_path",
        "content","content_hash","line_start","line_end","page_start","page_end","source_url","version_status")
    return response(request, {k:item.get(k) for k in allowed})
