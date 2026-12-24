from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,Header,Query,Request
from app.api.chat import user_context,response
from app.core.errors import AppError
from app.schemas.memory import MemoryEditRequest,MemoryDeleteRequest,PreferenceKey

router=APIRouter(prefix='/api/v1/memories')


def enabled(request):
    if request.app.state.memory_management is None: raise AppError('MEMORY_DISABLED','三级记忆尚未启用。',503)
    return request.app.state.memory_management


@router.get('')
async def list_memories(request:Request,kind:Literal['episodic','preference']|None=None,
    page:int=Query(1,ge=1),page_size:int=Query(20,ge=1,le=100),conversation_id:UUID|None=Query(None),user=Depends(user_context)):
    enabled(request)
    return response(request,await request.app.state.memory_repo.list_records(user,kind,page,page_size,
        str(conversation_id) if conversation_id else None))


@router.get('/{memory_id}')
async def detail(memory_id:UUID,request:Request,user=Depends(user_context)):
    enabled(request)
    return response(request,await request.app.state.memory_repo.detail(user,str(memory_id)))


@router.patch('/preferences/{key}')
async def edit(key:PreferenceKey,body:MemoryEditRequest,request:Request,idempotency_key:UUID=Header(),user=Depends(user_context)):
    return response(request,await enabled(request).edit(user,key,body.value,body.expected_version,str(idempotency_key)))


@router.delete('/{memory_id}')
async def delete(memory_id:UUID,body:MemoryDeleteRequest,request:Request,idempotency_key:UUID=Header(),user=Depends(user_context)):
    return response(request,await enabled(request).delete(user,str(memory_id),body.expected_version,str(idempotency_key)))
