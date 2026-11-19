"""Internal API errors must be visible in the system health page and in the alerts."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from tests.conftest import PASSWORD

T0 = datetime(2026, 11, 18, 17, 0, tzinfo=timezone.utc)


@pytest.fixture
def api(app):
    def boom():
        raise RuntimeError("secret detail")

    def upstream():
        raise HTTPException(502, "Twitch is down")

    app.add_api_route("/api/test-boom/{item}", boom)
    app.add_api_route("/api/test-upstream", upstream)
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": PASSWORD}).status_code == 200
        yield c


ID = "99b05813-4b07-4983-9203-fffaab737baa"


def test_health_is_clean_without_errors(api):
    assert api.get("/api/system/health").json()["api"]["ok"] is True
    assert "api_errors" not in [a["kind"] for a in api.get("/api/system/alerts").json()]


def test_internal_error_shows_in_health_and_alerts_without_details(api):
    assert api.get(f"/api/test-boom/{ID}?x=1").status_code == 500
    h = api.get("/api/system/health").json()["api"]
    assert h["ok"] is False and h["errors"] == 1
    assert h["last"]["method"] == "GET" and h["last"]["path"] == "/api/test-boom/{id}"
    assert h["last"]["error"] == "RuntimeError" and "secret" not in str(h)
    alert = next(a for a in api.get("/api/system/alerts").json() if a["kind"] == "api_errors")
    assert alert["level"] == "error" and alert["link"] == "/saude" and "/api/test-boom/{id}" in alert["message"]


def test_problems_of_other_services_are_not_counted_as_api_errors(api):
    assert api.get("/api/test-upstream").status_code == 502
    assert api.get("/api/system/health").json()["api"]["ok"] is True


def test_old_errors_stop_counting():
    from app.services.api_errors import ApiErrors

    errors = ApiErrors(window_seconds=900)
    errors.record("GET", "/api/clips", "ValueError", T0)
    assert errors.summary(T0 + timedelta(seconds=899))["errors"] == 1
    assert errors.summary(T0 + timedelta(seconds=901)) == {"ok": True, "errors": 0, "window_minutes": 15, "last": None}
