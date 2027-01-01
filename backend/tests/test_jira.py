"""Jira connection and read-only ticket refresh, with a fake Jira."""

import httpx
import pytest
from datetime import date, timedelta
from io import BytesIO

from test_projects import client  # noqa: F401  (also sets up the test database)
from app.config import settings
from app.database import SessionLocal
from app.jira import save_schedule_ticket, schedule_tickets
from app.models import AgentAction, JiraConnection, JiraProjectLink, ProjectSchedule, UserCredential, WBSDraft
from app.schedule_import_service import import_schedule
from app.wbs_export_service import project_xml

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


def test_schedule_ticket_sources_distinguish_repeated_titles():
    schedule = ProjectSchedule(tasks=[
        {"uid": 1, "name": "Phase"},
        {"uid": 2, "parent_uid": 1, "name": "Review"},
        {"uid": 3, "parent_uid": 1, "name": "Review"},
    ])
    sources = {}
    tickets = schedule_tickets(schedule, sources)
    assert len({ticket.summary for ticket in tickets}) == 3
    assert [sources[ticket.summary] for ticket in tickets] == [1, 2, 3]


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
    with SessionLocal() as db:
        entry = db.get(AgentAction, action["id"])
        arguments = entry.arguments
        assert arguments["schedule_id"]
        assert [ticket["schedule_task_uid"] for ticket in arguments["tickets"]] == [1, 2]
        entry.status = "executing"
        db.commit()
    view = client.get(f"{base}/jira", headers=headers).json()
    assert view["preview"] is None
    assert view["executing"]["id"] == action["id"]
    assert len(view["executing"]["tickets"]) == 2
    with SessionLocal() as db:
        db.get(AgentAction, action["id"]).status = "pending"
        db.commit()
    result = client.post(f"{base}/agent/actions/{action['id']}/approve", headers=headers).json()["result"]
    assert "Created 2" in result and "priority" in result
    view = client.get(f"{base}/jira", headers=headers).json()
    assert view["executing"] is None and view["history_total"] == 1
    assert [item["summary"] for item in created] == ["Design", "Architecture"]
    assert created[1]["parent"] == {"key": "BCM-1"} and created[1]["duedate"] == "2027-02-01"
    with SessionLocal() as db:
        schedule = db.get(ProjectSchedule, arguments["schedule_id"])
        assert [task["jira_link"] for task in schedule.tasks] == [
            {"key": "BCM-1", "site": SITE}, {"key": "BCM-2", "site": SITE},
        ]
        assert not save_schedule_ticket(db, project_id, schedule.id, 2, "BCM-99", SITE)
        assert db.get(ProjectSchedule, schedule.id).tasks[1]["jira_link"]["key"] == "BCM-2"
        connection = db.query(JiraConnection).filter_by(site_url=SITE).one()
        connection.issues = [{"key": "BCM-2", "summary": "Architecture", "status": "In progress",
                              "category": "indeterminate", "assignee": "Sam", "due": None, "labels": []}]
        db.commit()
    comparison = client.get(f"{base}/risks", headers=headers).json()["comparisons"][0]
    assert comparison["issue_key"] == "BCM-2" and comparison["jira_status"] == "In progress"

    again = client.post(f"{base}/jira/proposals", headers=headers, json=body).json()
    result = client.post(f"{base}/agent/actions/{again['id']}/approve", headers=headers).json()["result"]
    assert "Skipped 2" in result and len(created) == 2

    with SessionLocal() as db:
        db.add(ProjectSchedule(project_id=project_id, import_filename="other.xml", tasks=[
            {"uid": 1, "name": "Design", "summary": True},
            {"uid": 2, "parent_uid": 1, "name": "Architecture"},
        ]))
        db.commit()
    skipped = client.post(f"{base}/jira/proposals", headers=headers, json=body).json()
    result = client.post(f"{base}/agent/actions/{skipped['id']}/approve", headers=headers).json()["result"]
    assert "Skipped 2" in result
    with SessionLocal() as db:
        schedule_id = db.get(AgentAction, skipped["id"]).arguments["schedule_id"]
        assert all("jira_link" not in task for task in db.get(ProjectSchedule, schedule_id).tasks)
    legacy = client.post(f"{base}/jira/proposals", headers=headers, json=body).json()
    with SessionLocal() as db:
        entry = db.get(AgentAction, legacy["id"])
        entry.arguments = {key: value for key, value in entry.arguments.items() if key != "schedule_id"}
        db.commit()
    assert client.post(f"{base}/agent/actions/{legacy['id']}/approve", headers=headers).status_code == 409
    wrong_project = client.post(f"{base}/jira/proposals", headers=headers, json=body).json()
    with SessionLocal() as db:
        db.get(JiraProjectLink, project_id).project_key = "OTHER"
        db.commit()
    assert client.post(f"{base}/agent/actions/{wrong_project['id']}/approve", headers=headers).status_code == 409
    with SessionLocal() as db:
        db.get(JiraProjectLink, project_id).project_key = "BCM"
        db.commit()
    outdated = client.post(f"{base}/jira/proposals", headers=headers, json=body).json()
    with SessionLocal() as db:
        db.add(ProjectSchedule(project_id=project_id, import_filename="latest.xml",
                               tasks=[{"uid": 1, "name": "Latest"}]))
        db.commit()
    assert client.post(f"{base}/agent/actions/{outdated['id']}/approve", headers=headers).status_code == 409
    assert len(created) == 2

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
        exported = project_xml(draft.items, date.today() - timedelta(days=5), "Plan", draft_id)
        tasks, currency = import_schedule(BytesIO(exported.encode()), "plan.xml")
        db.add(ProjectSchedule(project_id=project_id, import_filename="wbs.xml", tasks=tasks, currency=currency))
        db.commit()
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
    with SessionLocal() as db:
        draft = db.get(WBSDraft, draft_id)
        assert [(item["jira_key"], item["jira_site"]) for item in draft.items] == [
            ("BCM-3", SITE), ("BCM-5", SITE), ("BCM-6", SITE), ("BCM-4", SITE),
        ]
        connection = db.query(JiraConnection).filter_by(site_url=SITE).one()
        connection.issues = [{"key": "BCM-6", "summary": "Review", "status": "In progress",
                              "category": "indeterminate", "assignee": "Sam", "due": None, "labels": []}]
        db.commit()
    comparisons = client.get(f"{base}/risks", headers=headers).json()["comparisons"]
    review = next(row for row in comparisons if row["name"] == "Review")
    assert review["issue_key"] == "BCM-6" and review["state"] == "overdue"
    stale = client.post(f"{base}/jira/proposals", headers=headers, json={"wbs_draft_id": draft_id}).json()
    with SessionLocal() as db:
        db.get(WBSDraft, draft_id).revision += 1
        db.commit()
    assert client.post(f"{base}/agent/actions/{stale['id']}/approve", headers=headers).status_code == 409
    assert len(created) == 6
