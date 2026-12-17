from fastapi import APIRouter, Depends, Request

from app.api.chat import user_context
from app.core.errors import envelope
from app.schemas.intent import IntentRequest

router = APIRouter(prefix='/api/v1/intent')


@router.post('/route')
async def route_intent(body: IntentRequest, request: Request, user=Depends(user_context)):
    result = await request.app.state.intent.route(user, str(body.conversation_id), body.message)
    return envelope(data=result.model_dump(), request_id=request.state.request_id)
