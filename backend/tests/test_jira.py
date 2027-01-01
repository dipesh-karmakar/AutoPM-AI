"""Jira connection and read-only ticket refresh, with a fake Jira."""

import httpx
import pytest

from test_projects import client  # noqa: F401  (also sets up the test database)
from app.config import settings
from app.database import SessionLocal
from app.models import AgentAction, JiraConnection, ProjectSchedule, UserCredential, WBSDraft

SITE = "https://demo.atlassian.net"


@pytest.fixture(autouse=True)
def remove_account():
    """Other tests expect that no password account exists yet."""
    yield
    with SessionLocal() as db:
        db.query(UserCredential).delete()
        db.commit()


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


def test_tickets_are_created_only_after_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path / "documents"))
    created = []

    def fake_get(url, params=None, **kwargs):
        if "createmeta" in url:
            body = {"issueTypes": [{"name": "Epic"}, {"name": "Story"}, {"name": "Task"},
                                   {"name": "Sub-task", "subtask": True}]}
        elif "jql" in (params or {}) and "labels" in params["jql"]:
            body = {"issues": [{"key": f"BCM-{number}", "fields": {"summary": fields["summary"]}}
                               for number, fields in enumerate(created, 1)]}
        else:
            body = {"issues": []}
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    def fake_post(url, json=None, **kwargs):
        request = httpx.Request("POST", url)
        if "priority" in json["fields"]:
            return httpx.Response(400, json={"errors": {"priority": "not on screen"}}, request=request)
        created.append(json["fields"])
        return httpx.Response(201, json={"key": f"BCM-{len(created)}"}, request=request)

    monkeypatch.setattr("app.jira.httpx.get", fake_get)
    monkeypatch.setattr("app.jira.httpx.post", fake_post)
    headers = sign_in(monkeypatch)
    client.put("/api/v1/jira", headers=headers,
               json={"site_url": SITE, "email": "me@example.com", "api_token": "t"})
    project_id = client.post("/api/v1/projects", headers=headers, json={"name": "Ticket project"}).json()["id"]
    base = f"/api/v1/projects/{project_id}"
    with SessionLocal() as db:
        db.add(ProjectSchedule(project_id=project_id, import_filename="plan.xml", tasks=[
            {"uid": 1, "name": "Design", "summary": True},
            {"uid": 2, "parent_uid": 1, "name": "Architecture", "finish": "2027-02-01T17:00"},
        ]))
        db.commit()
    body = {"from_schedule": True}
    assert client.post(f"{base}/jira/proposals", headers=headers, json=body).status_code == 409
    assert client.put(f"{base}/jira", headers=headers, json={"project_key": 'X" OR 1'}).status_code == 422
    client.put(f"{base}/jira", headers=headers, json={"project_key": "BCM"})

    action = client.post(f"{base}/jira/proposals", headers=headers, json=body).json()
    assert created == []
    result = client.post(f"{base}/agent/actions/{action['id']}/approve", headers=headers).json()["result"]
    assert "Created 2" in result and "priority" in result
    assert [item["summary"] for item in created] == ["Design", "Architecture"]
    assert created[1]["parent"] == {"key": "BCM-1"} and created[1]["duedate"] == "2027-02-01"

    again = client.post(f"{base}/jira/proposals", headers=headers, json=body).json()
    result = client.post(f"{base}/agent/actions/{again['id']}/approve", headers=headers).json()["result"]
    assert "Skipped 2" in result and len(created) == 2

    mcp = client.post("/api/v1/auth/tokens", headers=headers, json={"name": "mcp"}).json()["token"]
    with SessionLocal() as db:
        draft = WBSDraft(project_id=project_id, model="test", documents=[], sources=[], items=[
            {"id": "a", "parent_id": None, "title": "Software"},
            {"id": "b", "parent_id": "a", "title": "Coding"},
            {"id": "c", "parent_id": "b", "title": "Review"},
            {"id": "d", "parent_id": None, "title": "Release"},
        ])
        db.add(draft)
        db.commit()
        draft_id = draft.id
    client.post(f"{base}/jira/proposals", headers=headers, json=body)
    client.post(f"{base}/jira/proposals", headers=headers, json={"wbs_draft_id": draft_id})
    view = client.get(f"{base}/jira", headers=headers).json()
    assert [(item["type"], item["summary"], item["parent"]) for item in view["preview"]["tickets"]] == [
        ("Epic", "Software", None), ("Story", "Coding", "Software"), ("Task", "Review", "Coding"),
        ("Epic", "Release", None)]
    assert "WBS test" in view["preview"]["source"]
    with SessionLocal() as db:
        assert db.query(AgentAction).filter_by(project_id=project_id, status="pending").count() == 1
    assert view["history"][0]["source"] == "Project schedule"
    mcp_headers = {"Authorization": f"Bearer {mcp}"}
    action = client.post(f"{base}/jira/proposals", headers=mcp_headers, json=body).json()
    assert len(created) == 2

    action = client.post(f"{base}/jira/proposals", headers=headers, json={"wbs_draft_id": draft_id}).json()
    client.post(f"{base}/agent/actions/{action['id']}/approve", headers=headers)
    assert [item["issuetype"]["name"] for item in created[2:]] == ["Epic", "Epic", "Story", "Sub-task"]
    assert created[-1]["parent"] == {"key": "BCM-5"}
