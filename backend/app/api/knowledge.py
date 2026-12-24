from uuid import UUID
from fastapi import APIRouter, Depends, Request
from app.api.chat import user_context, response
from app.core.errors import AppError
from app.services.rag import verified_source

router = APIRouter(prefix="/api/v1/knowledge")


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
