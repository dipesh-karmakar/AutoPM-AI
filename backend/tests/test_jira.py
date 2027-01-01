"""Jira connection and read-only ticket refresh, with a fake Jira."""

import httpx

from test_projects import client  # noqa: F401  (also sets up the test database)
from app.config import settings
from app.database import SessionLocal
from app.models import JiraConnection

SITE = "https://demo.atlassian.net"


def sign_in(monkeypatch):
    monkeypatch.setattr(settings, "dev_auth", False)
    account = {"email": "jira@example.com", "password": "long-enough-password", "display_name": "Jira"}
    client.post("/api/v1/auth/setup", json=account)
    token = client.post("/api/v1/auth/login", json=account).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_connect_refresh_and_disconnect(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path / "documents"))
    calls = []

    def fake_get(url, params=None, auth=None, **kwargs):
        calls.append(url)
        request = httpx.Request("GET", url)
        if auth[1] != "secret-token":
            return httpx.Response(401, request=request)
        if url.endswith("/myself"):
            return httpx.Response(200, json={}, request=request)
        key = "AB-2" if "nextPageToken" in params else "AB-1"
        page = {"issues": [{"key": key, "fields": {
            "summary": "Fix lamp", "status": {"name": "Doing", "statusCategory": {"key": "indeterminate"}},
            "assignee": None,
        }}]}
        if key == "AB-1":
            page["nextPageToken"] = "next"
        return httpx.Response(200, json=page, request=request)

    monkeypatch.setattr("app.jira.httpx.get", fake_get)
    assert client.get("/api/v1/jira", headers={"X-Dev-User": "x"}).status_code == 403
    headers = sign_in(monkeypatch)
    assert client.get("/api/v1/jira", headers={"X-Dev-User": "x"}).status_code == 401

    body = {"site_url": "https://evil.example.com", "email": "me@example.com", "api_token": "secret-token"}
    assert client.put("/api/v1/jira", headers=headers, json=body).status_code == 422
    assert calls == []
    body["site_url"] = SITE
    assert client.put("/api/v1/jira", headers=headers, json={**body, "api_token": "wrong"}).status_code == 422
    saved = client.put("/api/v1/jira", headers=headers, json=body).json()
    assert saved["connected"] and "api_token" not in saved
    with SessionLocal() as db:
        assert "secret-token" not in db.query(JiraConnection).one().encrypted_token

    other_site = {"site_url": "https://other.atlassian.net", "email": "me@example.com"}
    assert client.put("/api/v1/jira", headers=headers, json=other_site).status_code == 422

    result = client.post("/api/v1/jira/refresh", headers=headers).json()
    assert [issue["key"] for issue in result["issues"]] == ["AB-1", "AB-2"]
    assert result["issues"][0]["category"] == "indeterminate"
    assert result["issues"][0]["url"] == f"{SITE}/browse/AB-1"

    assert client.delete("/api/v1/jira", headers=headers).status_code == 204
    assert client.get("/api/v1/jira", headers=headers).json()["connected"] is False
