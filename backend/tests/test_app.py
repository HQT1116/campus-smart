from fastapi.testclient import TestClient

from app.main import create_app
from app.core.config import Settings
from uuid import uuid4


client = TestClient(create_app(Settings(_env_file=None)))


def test_health_endpoint_reports_service_status():
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "ok"


def test_reservation_confirmation_is_idempotent():
    payload = {
        "venue_id": "gym-a",
        "date": "2026-12-10",
        "start_time": "18:00",
        "end_time": "19:00",
        "idempotency_key": "reservation-test-1",
    }
    first = client.post("/api/v1/reservations/confirm", json=payload)
    second = client.post("/api/v1/reservations/confirm", json=payload)
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["data"]["reservation_id"] == second.json()["data"]["reservation_id"]


def test_chat_requires_explicit_conversation_and_request_id():
    response = client.post("/api/v1/chat/stream", json={"message": "你好"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_venue_availability_and_preview():
    venues = client.get("/api/v1/venues")
    assert venues.status_code == 200
    venue_id = venues.json()["data"][0]["venue_id"]
    availability = client.post(
        f"/api/v1/venues/{venue_id}/availability",
        json={"date": "2026-12-10"},
    )
    assert availability.status_code == 200
    preview = client.post(
        "/api/v1/reservations/preview",
        json={
            "venue_id": venue_id,
            "date": "2026-12-10",
            "start_time": "18:00",
            "end_time": "19:00",
        },
    )
    assert preview.status_code == 200
    assert preview.json()["data"]["status"] == "pending_confirmation"


def test_bill_preview_requires_confirmation_and_is_idempotent():
    preview = client.post(
        "/api/v1/bills/preview",
        json={"bill_type": "facility_fee", "amount": 20, "due_date": "2026-12-31"},
    )
    assert preview.status_code == 200
    assert preview.json()["data"]["status"] == "pending_confirmation"
    payload = {
        "bill_type": "facility_fee",
        "amount": 20,
        "due_date": "2026-12-31",
        "idempotency_key": "bill-test-1",
    }
    first = client.post("/api/v1/bills/confirm", json=payload)
    second = client.post("/api/v1/bills/confirm", json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json()["data"]["bill_id"] == second.json()["data"]["bill_id"]


def test_validation_error_uses_stable_error_shape():
    response = client.post("/api/v1/reservations/confirm", json={})
    assert response.status_code == 400
    assert set(response.json()["error"]) >= {"code", "message", "request_id"}


def test_unconfigured_llm_is_explicit_and_never_echoes():
    response=client.post("/api/v1/chat/stream",json={"conversation_id":str(uuid4()),"client_request_id":str(uuid4()),"message":"hi"})
    assert response.status_code==503 and response.json()["error"]["code"]=="LLM_NOT_CONFIGURED"


def test_production_rejects_demo_identity():
    production=TestClient(create_app(Settings(_env_file=None,app_env="production")))
    response=production.get("/api/v1/conversations",headers={"X-Demo-User-Id":"demo-user"})
    assert response.status_code==401

def test_health_is_public_and_works_in_production():
    production = TestClient(create_app(Settings(_env_file=None, app_env="production")))
    response = production.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "ok"