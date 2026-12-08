from typing import Any
from contextvars import ContextVar

current_request_id = ContextVar("request_id", default="")


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details: Any = None):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details


def envelope(data=None, request_id="", error=None):
    return {"data": data, "error": error, "request_id": request_id}

