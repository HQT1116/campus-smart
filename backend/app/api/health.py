"""Public health check. No identity, no user data, safe for container probes."""
from fastapi import APIRouter

from app.core.errors import envelope, current_request_id

router = APIRouter(prefix="/api/v1")


@router.get("/health", response_model=None)
def health() -> dict:
    return envelope(data={"status": "ok", "service": "campus-platform"}, request_id=current_request_id.get())