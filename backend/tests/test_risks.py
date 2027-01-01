"""Risk signals, schedule linking and project-scoped register."""

from datetime import date, timedelta

from test_projects import client, dev_headers
from app.database import SessionLocal
from app.models import JiraConnection, JiraProjectLink, ProjectSchedule, WBSDraft


def test_risks_are_scoped_and_compare_only_verified_links():
    owner = dev_headers("risk-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Risk project"}).json()["id"]
    path = f"/api/v1/projects/{project_id}/risks"
    user_id = client.get("/api/v1/me", headers=owner).json()["user"]["id"]
    today = date.today()
    site = "https://risk.atlassian.net"
    issues = [
        {"key": "RS-1", "summary": "Build", "status": "Blocked", "category": "indeterminate",
         "assignee": "", "due": str(today - timedelta(days=1)), "labels": []},
        {"key": "RS-2", "summary": "Test", "status": "To Do", "category": "new",
         "assignee": "Sam", "due": str(today + timedelta(days=2)), "labels": []},
        {"key": "RS-3", "summary": "Done", "status": "Done", "category": "done",
         "assignee": "", "due": str(today - timedelta(days=2)), "labels": ["blocked"]},
        {"key": "RS-4", "summary": "Unknown", "status": "", "category": None,
         "assignee": "", "due": str(today - timedelta(days=1)), "labels": []},
    ]
    with SessionLocal() as db:
        draft = WBSDraft(project_id=project_id, model="test", documents=[], sources=[], items=[
            {"id": "a", "jira_key": "RS-1", "jira_site": site},
            {"id": "b", "jira_key": "RS-3", "jira_site": site},
            {"id": "c", "jira_key": "RS-2", "jira_site": "https://other.atlassian.net"},
        ])
        db.add(draft)
        db.flush()
        db.add(JiraProjectLink(project_id=project_id, project_key="RS"))
        db.add(JiraConnection(user_id=user_id, site_url=site, email="a@example.com", encrypted_token="unused",
                              issues=issues, truncated=False))
        db.add(ProjectSchedule(project_id=project_id, import_filename="plan.xml", tasks=[
            {"uid": 1, "name": "Area", "summary": True},
            {"uid": 2, "parent_uid": 1, "name": "Build", "finish": str(today - timedelta(days=1)),
             "wbs_draft_id": draft.id, "wbs_item_id": "a"},
            {"uid": 3, "parent_uid": 1, "name": "Finished", "finish": str(today - timedelta(days=1)),
             "wbs_draft_id": draft.id, "wbs_item_id": "b"},
            {"uid": 4, "parent_uid": 1, "name": "Unlinked", "finish": str(today - timedelta(days=1))},
            {"uid": 5, "parent_uid": 1, "name": "Other site", "finish": str(today - timedelta(days=1)),
             "wbs_draft_id": draft.id, "wbs_item_id": "c"},
        ]))
        db.commit()
    data = client.get(path, headers=owner).json()
    assert {(item["issue_key"], item["kind"]) for item in data["signals"]} == {
        ("RS-1", "overdue"), ("RS-1", "blocked"), ("RS-1", "unassigned"), ("RS-2", "upcoming"),
    }
    assert [row["state"] for row in data["comparisons"]] == ["overdue", "complete", "unknown", "unknown"]
    assert data["comparisons"][0]["area"] == "Area"
    assert data["comparisons"][-1]["issue_key"] is None
    schedule_id = data["schedule"]["id"]
    link_path = f"{path}/schedules/{schedule_id}/tasks/4/link"
    assert client.put(link_path, headers=owner, json={"issue_key": "OTHER-1"}).status_code == 422
    assert client.put(link_path, headers=owner, json={"issue_key": "RS-2"}).status_code == 200
    assert client.get(path, headers=owner).json()["comparisons"][2]["issue_key"] == "RS-2"
    assert client.put(link_path, headers=owner, json={"issue_key": None}).status_code == 200
    assert client.get(path, headers=owner).json()["comparisons"][2]["state"] == "unknown"

    viewer = dev_headers("risk-viewer")
    viewer_id = client.get("/api/v1/me", headers=viewer).json()["user"]["id"]
    client.post(f"/api/v1/projects/{project_id}/memberships", headers=owner,
                json={"user_id": viewer_id, "role": "viewer"})
    payload = {"title": "Supplier delay", "severity": "high", "evidence": "Late delivery",
               "owner": "Sam", "area": "Hardware", "mitigation": "Escalate", "status": "open"}
    assert client.post(path, headers=viewer, json=payload).status_code == 403
    created = client.post(path, headers=owner, json=payload)
    assert created.status_code == 201
    risk_id = created.json()["id"]
    assert client.put(f"{path}/{risk_id}", headers=owner, json={**payload, "status": "closed"}).status_code == 200
    assert client.get(path, headers=viewer).json()["register"][0]["status"] == "closed"
    assert client.get(path, headers=dev_headers("risk-outsider")).status_code == 403
    assert client.put(link_path, headers=viewer, json={"issue_key": "RS-1"}).status_code == 403
    with SessionLocal() as db:
        db.query(JiraConnection).filter_by(user_id=user_id).delete()
        db.commit()
