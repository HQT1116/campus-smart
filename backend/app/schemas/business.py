"""Typed simulated business inputs; model previews cannot authorize confirmation."""
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Any
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from app.schemas.tools import StrictModel, AvailabilityArguments, Reservation, Bill


def today():
    return datetime.now(ZoneInfo('Asia/Shanghai')).date()


def future_date(value):
    if date.fromisoformat(value) < today():
        raise ValueError('日期不得早于当天')
    return value


class ReservationFields(AvailabilityArguments):
    start_time: str = Field(pattern=r'^[0-2][0-9]:[0-5][0-9]$')
    end_time: str = Field(pattern=r'^[0-2][0-9]:[0-5][0-9]$')
    _future = field_validator('date')(future_date)

    @model_validator(mode='after')
    def supported_slot(self):
        if (self.start_time, self.end_time) not in [('18:00','19:00'), ('19:00','20:00')]:
            raise ValueError('请选择一个开放时段')
        return self


class BillFields(StrictModel):
    bill_type: Literal['facility_fee', 'utilities', 'other']
    amount: float = Field(gt=0, le=100000, allow_inf_nan=False)
    due_date: str = Field(pattern=r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
    _future = field_validator('due_date')(future_date)

    @field_validator('amount')
    @classmethod
    def cents(cls, value):
        if Decimal(str(value)) != Decimal(str(value)).quantize(Decimal('0.01')):
            raise ValueError('金额最多两位小数')
        return value


class ReservationPreviewRequest(ReservationFields):
    conversation_id: str | None = Field(default=None, max_length=36)


class BillPreviewRequest(BillFields):
    conversation_id: str | None = Field(default=None, max_length=36)


class ConfirmRequest(StrictModel):
    preview_id: str = Field(min_length=36, max_length=36, pattern=r'^[0-9a-f-]+$')
    confirmed: Literal[True]
    idempotency_key: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')

    @field_validator('confirmed',mode='before')
    @classmethod
    def explicit_boolean(cls,value):
        if value is not True:
            raise ValueError('必须明确确认')
        return value


class ReservationSlots(StrictModel):
    venue_id: str | None = Field(default=None, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')
    date: str | None = Field(default=None, pattern=r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
    start_time: str | None = Field(default=None, pattern=r'^[0-2][0-9]:[0-5][0-9]$')
    end_time: str | None = Field(default=None, pattern=r'^[0-2][0-9]:[0-5][0-9]$')
    reset: bool = False


class BillSlots(StrictModel):
    bill_type: Literal['facility_fee','utilities','other'] | None = None
    amount: float | None = Field(default=None, gt=0, le=100000, allow_inf_nan=False)
    due_date: str | None = Field(default=None, pattern=r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
    reset: bool = False


class ReservationReceipt(Reservation):
    simulated: Literal[True] = True


class BillReceipt(Bill):
    simulated: Literal[True] = True


class BusinessPreviewResult(StrictModel):
    preview_id: str = Field(min_length=36,max_length=36)
    kind: Literal['reservation','bill']
    conversation_id: str | None
    status: Literal['pending_confirmation','confirmed','cancelled','expired']
    fields: dict[str, Any]
    result: dict[str, Any] | None
    simulated: Literal[True] = True
    created_at: str
    expires_at: str

    @model_validator(mode='after')
    def typed_fields(self):
        schema = ReservationFields if self.kind == 'reservation' else BillFields
        self.fields = schema.model_validate(self.fields).model_dump()
        if self.status == 'confirmed':
            receipt = ReservationReceipt if self.kind == 'reservation' else BillReceipt
            self.result = receipt.model_validate(self.result).model_dump()
        elif self.result is not None:
            raise ValueError('未确认预览不能包含结果')
        return self


class ClarificationResult(StrictModel):
    simulated: Literal[True] = True
    status: Literal['needs_clarification']
    kind: Literal['reservation','bill']
    fields: dict[str, Any]
    missing_fields: list[str]

    @model_validator(mode='after')
    def typed_partial(self):
        schema = ReservationSlots if self.kind == 'reservation' else BillSlots
        partial = schema.model_validate(self.fields).model_dump(exclude={'reset'},exclude_none=True)
        if not self.missing_fields or set(self.missing_fields) != set(schema.model_fields)-{'reset'}-set(partial):
            raise ValueError('缺失字段无效')
        self.fields = partial
        return self
