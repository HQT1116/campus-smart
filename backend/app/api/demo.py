"""Existing in-memory business demos; not invoked by the chat agent."""
from datetime import datetime
from typing import Any, Dict, Optional
from fastapi import APIRouter, Header, Depends
from pydantic import BaseModel, Field
from app.api.chat import user_context
from app.core.errors import envelope, current_request_id

router = APIRouter(dependencies=[Depends(user_context)])

def ok(data):
    return envelope(data=data, request_id=current_request_id.get())

def error(code, message):
    rid = current_request_id.get()
    return envelope(request_id=rid, error={"code":code, "message":message, "request_id":rid})

class ReservationRequest(BaseModel):
    venue_id: str
    date: str
    start_time: str
    end_time: str
    idempotency_key: str = Field(min_length=1)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    conversation_id: Optional[str] = None


class AvailabilityRequest(BaseModel):
    date: str


class ReservationPreviewRequest(BaseModel):
    venue_id: str
    date: str
    start_time: str
    end_time: str


class BillRequest(BaseModel):
    bill_type: str
    amount: float = Field(gt=0)
    due_date: str
    idempotency_key: Optional[str] = None


_reservations: Dict[str, Dict[str, Any]] = {}
_bills: Dict[str, Dict[str, Any]] = {}
_venues = [
    {"venue_id": "gym-a", "name": "东区体育馆", "type": "gym"},
    {"venue_id": "court-b", "name": "网球场 B", "type": "court"},
]




@router.get("/api/v1/venues")
def list_venues() -> Dict[str, Any]:
    return ok(_venues)


@router.post("/api/v1/venues/{venue_id}/availability")
def venue_availability(venue_id: str, request: AvailabilityRequest) -> Dict[str, Any]:
    if not any(item["venue_id"] == venue_id for item in _venues):
        return error("VENUE_NOT_FOUND", "场馆不存在")
    return ok({
        "venue_id": venue_id,
        "date": request.date,
        "slots": [
            {"start_time": "18:00", "end_time": "19:00", "available": True},
            {"start_time": "19:00", "end_time": "20:00", "available": True},
        ],
    })


@router.post("/api/v1/reservations/preview")
def preview_reservation(request: ReservationPreviewRequest) -> Dict[str, Any]:
    if not any(item["venue_id"] == request.venue_id for item in _venues):
        return error("VENUE_NOT_FOUND", "场馆不存在")
    return ok({**request.model_dump(), "status": "pending_confirmation"})


@router.post("/api/v1/reservations/confirm", response_model=None)
def confirm_reservation(
    request: ReservationRequest,
    x_demo_user_id: str = Header(default="demo-user"),
) -> Dict[str, Any]:
    existing = _reservations.get(f"{x_demo_user_id}:{request.idempotency_key}")
    if existing:
        return ok(existing)
    reservation_id = f"res-{len(_reservations) + 1:04d}"
    result = {
        "reservation_id": reservation_id,
        "user_id": x_demo_user_id,
        "status": "confirmed",
        "venue_id": request.venue_id,
        "date": request.date,
        "start_time": request.start_time,
        "end_time": request.end_time,
        "created_at": datetime.utcnow().isoformat() + "Z",
    }
    _reservations[f"{x_demo_user_id}:{request.idempotency_key}"] = result
    return ok(result)


@router.get("/api/v1/bills")
def list_bills(x_demo_user_id: str = Header(default="demo-user")) -> Dict[str, Any]:
    return ok([bill for bill in _bills.values() if bill["user_id"] == x_demo_user_id])


@router.post("/api/v1/bills/preview")
def preview_bill(request: BillRequest) -> Dict[str, Any]:
    return ok({**request.model_dump(exclude={"idempotency_key"}), "status": "pending_confirmation"})


@router.post("/api/v1/bills/confirm")
def confirm_bill(
    request: BillRequest,
    x_demo_user_id: str = Header(default="demo-user"),
) -> Dict[str, Any]:
    if not request.idempotency_key:
        return error("IDEMPOTENCY_KEY_REQUIRED", "确认创建账单必须提供幂等键")
    key = f"{x_demo_user_id}:{request.idempotency_key}"
    existing = _bills.get(key)
    if existing:
        return ok(existing)
    result = {
        "bill_id": f"bill-{len(_bills) + 1:04d}",
        "user_id": x_demo_user_id,
        "bill_type": request.bill_type,
        "amount": request.amount,
        "due_date": request.due_date,
        "status": "created",
        "created_at": datetime.utcnow().isoformat() + "Z",
    }
    _bills[key] = result
    return ok(result)


