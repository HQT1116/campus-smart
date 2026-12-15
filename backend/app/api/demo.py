"""Thin simulated business API. All mutations enforce preview and explicit consent."""
from fastapi import APIRouter, Depends, Request, Query
from app.api.chat import user_context, response
from app.schemas.tools import AvailabilityArguments, StrictModel
from app.schemas.business import ReservationPreviewRequest, BillPreviewRequest, ConfirmRequest

router = APIRouter(prefix='/api/v1')


class AvailabilityRequest(StrictModel):
    date: str


@router.get('/venues')
async def list_venues(request: Request, user=Depends(user_context)):
    return response(request,(await request.app.state.business.list_venues())['items'])


@router.post('/venues/{venue_id}/availability')
async def availability(venue_id: str, body: AvailabilityRequest, request: Request, user=Depends(user_context)):
    from pydantic import ValidationError
    from app.core.errors import AppError
    try:
        AvailabilityArguments(venue_id=venue_id,date=body.date)
    except ValidationError:
        raise AppError('VALIDATION_ERROR','请输入有效场馆编号和日期。',400) from None
    return response(request,await request.app.state.business.check_availability(venue_id,body.date))


@router.get('/reservations')
async def reservations(request: Request, user=Depends(user_context)):
    return response(request,(await request.app.state.business.list_reservations(user))['items'])


@router.get('/bills')
async def bills(request: Request, user=Depends(user_context)):
    return response(request,(await request.app.state.business.list_bills(user))['items'])


@router.post('/reservations/preview')
async def preview_reservation(body: ReservationPreviewRequest, request: Request, user=Depends(user_context)):
    return response(request,await request.app.state.workflow.prepare(user,'reservation',
        body.model_dump(exclude={'conversation_id'}),body.conversation_id))


@router.post('/bills/preview')
async def preview_bill(body: BillPreviewRequest, request: Request, user=Depends(user_context)):
    return response(request,await request.app.state.workflow.prepare(user,'bill',
        body.model_dump(exclude={'conversation_id'}),body.conversation_id))


@router.post('/reservations/confirm')
async def confirm_reservation(body: ConfirmRequest, request: Request, user=Depends(user_context)):
    return response(request,await request.app.state.workflow.confirm(user,'reservation',body))


@router.post('/bills/confirm')
async def confirm_bill(body: ConfirmRequest, request: Request, user=Depends(user_context)):
    return response(request,await request.app.state.workflow.confirm(user,'bill',body))


@router.get('/business/previews')
async def previews(request: Request, conversation_id: str | None = Query(default=None,max_length=36), user=Depends(user_context)):
    return response(request,await request.app.state.workflow.list_previews(user,conversation_id))


@router.get('/business/previews/{preview_id}')
async def get_preview(preview_id: str, request: Request, user=Depends(user_context)):
    return response(request,await request.app.state.workflow.get(user,preview_id))


@router.post('/business/previews/{preview_id}/cancel')
async def cancel_preview(preview_id: str, request: Request, user=Depends(user_context)):
    return response(request,await request.app.state.workflow.cancel(user,preview_id))
