"""Strict model boundary and safe client-facing tool activity."""
from typing import Any, Literal, Protocol
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator


ToolName = Literal['list_venues', 'check_availability', 'list_bills', 'list_reservations',
                   'preview_reservation', 'preview_bill', 'search_papers', 'get_paper', 'unregistered']
ToolStatus = Literal['running', 'succeeded', 'failed', 'blocked', 'interrupted']


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class ToolContext(StrictModel):
    user_id: str
    conversation_id: str
    run_id: str
    task_id: str | None = Field(default=None,pattern=r'^t[1-4]$')


class RuntimeToolContext(StrictModel):
    user_id: str
    conversation_id: str
    run_id: str
    task_id: str = Field(pattern=r'^t[1-8]$')
    step_no: int = Field(ge=1,le=5)


class ToolQuota(Protocol):
    async def reserve(self) -> None: ...


class ToolRequest(StrictModel):
    id: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')
    name: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_]+$')
    arguments: dict[str, Any]


class ToolDecision(StrictModel):
    calls: list[ToolRequest] = Field(default_factory=list, max_length=8)


class EmptyArguments(StrictModel):
    pass


class AvailabilityArguments(StrictModel):
    venue_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')
    date: str = Field(pattern=r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')

    @field_validator('date')
    @classmethod
    def valid_date(cls, value):
        date.fromisoformat(value)
        return value


class Venue(StrictModel):
    venue_id: str
    name: str
    type: str


class Slot(StrictModel):
    start_time: str
    end_time: str
    available: bool


class VenueResult(StrictModel):
    simulated: Literal[True] = True
    items: list[Venue] = Field(max_length=100)


class AvailabilityResult(StrictModel):
    simulated: Literal[True] = True
    venue_id: str
    date: str
    slots: list[Slot] = Field(max_length=100)


class Bill(StrictModel):
    bill_id: str
    bill_type: str
    amount: float = Field(gt=0, allow_inf_nan=False)
    due_date: str
    status: str


class BillResult(StrictModel):
    simulated: Literal[True] = True
    items: list[Bill] = Field(max_length=100)


class Reservation(StrictModel):
    reservation_id: str
    venue_id: str
    date: str
    start_time: str
    end_time: str
    status: Literal['confirmed']


class ReservationResult(StrictModel):
    simulated: Literal[True] = True
    items: list[Reservation] = Field(max_length=100)


class ToolActivity(StrictModel):
    tool_call_id: str
    tool_name: ToolName
    status: ToolStatus
    elapsed_ms: int = Field(ge=0)
    error_code: str | None = None
    message: str
    task_id: str | None = Field(default=None,pattern=r'^t[1-4]$')


class RuntimeToolActivity(ToolActivity):
    task_id: str = Field(pattern=r'^t[1-8]$')
    step_no: int = Field(ge=1,le=5)
