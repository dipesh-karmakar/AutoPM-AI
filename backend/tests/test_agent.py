"""Agent approval flow and saved chat memory."""

import pytest
from datetime import timedelta
from io import BytesIO

from langchain_core.messages import AIMessage
from openpyxl import Workbook

from test_projects import client, dev_headers  # noqa: F401  (also sets up the test database and DEV_AUTH)
from app.config import settings
from app.database import SessionLocal
from app.local_auth import issue_token
from app.memory import ProjectChatHistory


def fake_model(monkeypatch, *calls):
    """The first model turn requests the tool calls; the second reports the tool results."""
    def call(model, tools, messages):
        if messages[-1].type == "tool":
            return AIMessage(" | ".join(m.content for m in messages if m.type == "tool"))
        return AIMessage("", tool_calls=[
            {"name": name, "args": args, "id": str(index)} for index, (name, args) in enumerate(calls)
        ])

    monkeypatch.setattr("app.agent.call_model", call)
    monkeypatch.setattr("app.main.list_models", lambda: [{"name": "local:one"}])


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    owner = dev_headers("agent-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Agent"}).json()["id"]
    viewer = dev_headers("agent-viewer")
    viewer_id = client.get("/api/v1/me", headers=viewer).json()["user"]["id"]
    client.post(f"/api/v1/projects/{project_id}/memberships", headers=owner,
                json={"user_id": viewer_id, "role": "viewer"})
    return f"/api/v1/projects/{project_id}", owner, viewer


def ask(base, headers):
    response = client.post(f"{base}/agent/messages", headers=headers,
                           json={"message": "Please do it", "model": "local:one"})
    assert response.status_code == 200, response.text
    return response.json()


def test_changes_wait_for_approval_and_run_once(project, monkeypatch):
    base, owner, viewer = project
    fake_model(monkeypatch, ("propose_project_update", {"name": "Renamed"}),
               ("propose_document", {"title": "Notes", "content": "Meeting notes"}))
    actions = ask(base, owner)["actions"]
    assert client.get(base, headers=owner).json()["name"] == "Agent"
    assert client.get(f"{base}/documents", headers=owner).json() == []

    rename = f"{base}/agent/actions/{actions[0]['id']}"
    assert client.post(f"{rename}/approve", headers=viewer).status_code == 409
    assert client.post(f"{rename}/approve", headers=owner).json()["status"] == "approved"
    assert client.get(base, headers=owner).json()["name"] == "Renamed"
    assert client.post(f"{rename}/approve", headers=owner).status_code == 409

    document = f"{base}/agent/actions/{actions[1]['id']}"
    assert client.post(f"{document}/reject", headers=owner).json()["status"] == "rejected"
    assert client.post(f"{document}/approve", headers=owner).status_code == 409
    assert client.get(f"{base}/documents", headers=owner).json() == []


def test_viewer_cannot_propose_and_memory_is_private_and_forgotten(project, monkeypatch):
    base, owner, viewer = project
    fake_model(monkeypatch, ("propose_project_update", {"name": "Hijacked"}))
    reply = ask(base, viewer)
    assert reply["actions"] == []
    assert "role does not allow" in reply["answer"]
    assert len(client.get(f"{base}/chat/agent", headers=viewer).json()) == 1
    assert client.get(f"{base}/chat/agent", headers=owner).json() == []

    ask(base, owner)
    assert client.delete(f"{base}/chat/agent", headers=owner).status_code == 204
    assert client.get(f"{base}/chat/agent", headers=owner).json() == []
    assert len(client.get(f"{base}/chat/agent", headers=viewer).json()) == 1

    document_id = client.post(f"{base}/documents", headers=owner,
                              files={"file": ("scope.txt", b"Scope", "text/plain")}).json()["id"]
    assert client.delete(f"{base}/documents/{document_id}", headers=owner).status_code == 204
    assert client.get(f"{base}/chat/agent", headers=viewer).json() == []


def test_approving_document_and_stale_wbs_change(project, monkeypatch):
    base, owner, _ = project
    workbook, content = Workbook(), BytesIO()
    for row in (["WBS", "Task Name"], ["1", "Phase"], ["1.1", "Build"]):
        workbook.active.append(row)
    workbook.save(content)
    draft = client.post(f"{base}/wbs/drafts/import", headers=owner,
                        files={"file": ("wbs.xlsx", content.getvalue())}).json()
    item_id = draft["items"][1]["id"]
    fake_model(monkeypatch, ("propose_wbs_item_update", {"draft_id": draft["id"], "item_id": item_id,
                                                         "owner": "Asha"}),
               ("propose_document", {"title": "Notes", "content": "Meeting notes"}))
    first = ask(base, owner)["actions"]
    second = ask(base, owner)["actions"]

    assert client.post(f"{base}/agent/actions/{first[0]['id']}/approve", headers=owner).status_code == 200
    saved = client.get(f"{base}/wbs/drafts/{draft['id']}", headers=owner).json()
    assert saved["items"][1]["owner"] == "Asha"
    assert client.post(f"{base}/agent/actions/{second[0]['id']}/approve", headers=owner).status_code == 409

    assert client.post(f"{base}/agent/actions/{first[1]['id']}/approve", headers=owner).status_code == 200
    assert [item["original_name"] for item in client.get(f"{base}/documents", headers=owner).json()] == ["Notes.md"]


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_api_token_cannot_decide_on_a_proposal(project, monkeypatch, decision):
    base, owner, _ = project
    fake_model(monkeypatch, ("propose_project_update", {"name": "Renamed"}))
    action = ask(base, owner)["actions"][0]
    # An API token that belongs to the same user who may approve.
    user_id = client.get("/api/v1/me", headers=owner).json()["user"]["id"]
    with SessionLocal() as db:
        token, _ = issue_token(db, user_id, "api", "mcp", timedelta(days=1))

    url = f"{base}/agent/actions/{action['id']}/{decision}"
    response = client.post(url, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403, response.text
    assert client.get(base, headers=owner).json()["name"] == "Agent"
    assert client.get(f"{base}/agent/actions", headers=owner).json()[0]["status"] == "pending"
    assert client.post(url, headers=owner).status_code == 200
