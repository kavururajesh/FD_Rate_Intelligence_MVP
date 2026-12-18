from fastapi.testclient import TestClient

from src.api.routes import create_app


def test_health_and_unknown_api_paths():
    c = TestClient(create_app())
    h = c.get("/health").json()
    assert h["status"] == "ok" and "Rule-based" in h["llm"]
    assert c.get("/api/does-not-exist").status_code == 404
    assert c.get("/api/market/overview", params={"mode": "nonsense"}).status_code == 422
