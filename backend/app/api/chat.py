import re
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.core.errors import AppError, envelope

router = APIRouter(prefix="/api/v1")


class ClosingStreamingResponse(StreamingResponse):
    async def stream_response(self, send):
        try:
            await super().stream_response(send)
        finally:
            # ASGI 2.4 send failures must close the iterator immediately as well.
            await self.body_iterator.aclose()


def user_context(request: Request, x_demo_user_id: str = Header(default="demo-user")):
    if request.app.state.settings.app_env != "development":
        raise AppError("AUTH_REQUIRED", "请配置正式身份认证后使用。", 401)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", x_demo_user_id):
        raise AppError("VALIDATION_ERROR", "演示用户编号格式无效。")
    return x_demo_user_id


class CreateConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="新对话", min_length=1, max_length=80)

    @field_validator("title")
    @classmethod
    def title_text(cls, value):
        return value.strip() or "新对话"


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: UUID
    client_request_id: UUID
    message: str = Field(min_length=1, max_length=8000)
    # The workbench always sends auto. Keep chat as the wire default for old
    # clients that omit the field during the compatibility window.
    answer_mode: Literal["chat", "knowledge", "tools", "auto"] = "chat"

    @field_validator("message")
    @classmethod
    def current_text(cls, value):
        if not value.strip():
            raise ValueError("消息不能为空")
        return value.strip()


def response(request, data):
    return envelope(data=data, request_id=request.state.request_id)


@router.post("/conversations", status_code=201)
async def create_conversation(body: CreateConversation, request: Request, user=Depends(user_context)):
    return response(request, await request.app.state.repo.create(user, body.title))


@router.get("/conversations")
async def list_conversations(request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user=Depends(user_context)):
    return response(request, await request.app.state.repo.conversations(user, page, page_size))


@router.get("/conversations/{conversation_id}/messages")
async def messages(conversation_id: UUID, request: Request, limit: int = Query(50, ge=1, le=100), before_seq: int | None = Query(None, ge=1), user=Depends(user_context)):
    return response(request, await request.app.state.repo.history(user, str(conversation_id), limit, before_seq))


@router.get("/chat/runs/{run_id}")
async def run_snapshot(run_id: UUID, request: Request, user=Depends(user_context)):
    return response(request, await request.app.state.repo.snapshot(user, str(run_id)))


@router.post("/chat/stream")
async def chat_stream(body: ChatRequest, request: Request, user=Depends(user_context)):
    service = request.app.state.chat
    ids = await service.accept(user, str(body.conversation_id), str(body.client_request_id), body.message, body.answer_mode)
    return ClosingStreamingResponse(service.events(user, ids, body.message, request.state.request_id),
        media_type="text/event-stream", headers={"Cache-Control":"no-cache", "X-Accel-Buffering":"no"})
