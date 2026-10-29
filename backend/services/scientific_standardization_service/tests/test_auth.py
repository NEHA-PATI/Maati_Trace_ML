from fastapi.testclient import TestClient
from services.scientific_standardization_service.api import app

def test_admin_api_does_not_accept_anonymous_users():
    response=TestClient(app).get("/admin/processing/runs")
    assert response.status_code in (401,403)

def test_liveness_is_not_database_readiness():
    assert TestClient(app).get("/healthz").json()=={"status":"alive"}

