from fastapi.testclient import TestClient

from src.api import app


client = TestClient(app)


def test_health_paper_only():
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert "PAPER" in body["mode"]


def test_status_paper_only():
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "PAPER ONLY"
    assert body["trading_mode"] == "paper"


def test_strategies_endpoint():
    r = client.get("/api/strategies")
    assert r.status_code == 200
    assert len(r.json()["strategies"]) >= 3


def test_dashboard_mentions_paper():
    r = client.get("/")
    assert r.status_code == 200
    assert "PAPER ONLY" in r.text
