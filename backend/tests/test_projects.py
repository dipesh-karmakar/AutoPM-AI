# @file      test_projects.py
# @brief     Tests project creation, listing, health, and access isolation.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

import os
import sys
from io import BytesIO
from types import SimpleNamespace

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ["DATABASE_URL"] = "sqlite:///./test.db"
os.environ["DEV_AUTH"] = "true"
os.environ["DOCUMENT_STORAGE"] = "./test_storage"

from fastapi.testclient import TestClient
from fastapi import UploadFile

from app.config import settings
from app.database import Base, SessionLocal, engine, get_db
from app.main import app
from app.models import Document
from app.knowledge_service import find_passages, generate_answer
from app.ollama_service import import_model


Base.metadata.drop_all(bind=engine)
Base.metadata.create_all(bind=engine)

client = TestClient(app)


def dev_headers(subject="test-user"):
    return {"X-Dev-User": subject}


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"


def test_create_and_list_project():
    response = client.post(
        "/api/v1/projects",
        headers=dev_headers("project-owner"),
        json={"name": "BCM Software Project", "customer": "Example OEM"},
    )
    assert response.status_code == 200
    project = response.json()
    assert project["name"] == "BCM Software Project"

    response = client.get("/api/v1/projects", headers=dev_headers("project-owner"))
    assert response.status_code == 200
    assert len(response.json()) == 1


def test_project_isolation():
    created = client.post(
        "/api/v1/projects",
        headers=dev_headers("owner"),
        json={"name": "Private Project"},
    )
    project_id = created.json()["id"]

    response = client.get(
        f"/api/v1/projects/{project_id}",
        headers=dev_headers("other-user"),
    )
    assert response.status_code == 403


def test_upload_and_search_document():
    project = client.post(
        "/api/v1/projects",
        headers=dev_headers("document-owner"),
        json={"name": "Document Project"},
    ).json()

    upload = client.post(
        f"/api/v1/projects/{project['id']}/documents",
        headers=dev_headers("document-owner"),
        files={"file": ("scope.txt", b"BCM platform requirements and CAN interface", "text/plain")},
    )
    assert upload.status_code == 200
    assert upload.json()["status"] == "READY"

    search = client.get(
        f"/api/v1/projects/{project['id']}/documents/search",
        headers=dev_headers("document-owner"),
        params={"q": "CAN interface"},
    )
    assert search.status_code == 200
    assert len(search.json()["results"]) == 1


def test_delete_document_removes_file_and_search_result(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    owner = dev_headers("delete-owner")
    project_id = client.post(
        "/api/v1/projects", headers=owner, json={"name": "Delete Project"}
    ).json()["id"]
    upload = client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("delete.txt", b"unique delete search term", "text/plain")},
    )
    document_id = upload.json()["id"]
    with SessionLocal() as db:
        stored_name = db.get(Document, document_id).stored_name
    assert (tmp_path / stored_name).exists()

    viewer_id = client.get("/api/v1/me", headers=dev_headers("delete-viewer")).json()["user"]["id"]
    client.post(
        f"/api/v1/projects/{project_id}/memberships",
        headers=owner,
        json={"user_id": viewer_id, "role": "viewer"},
    )
    path = f"/api/v1/projects/{project_id}/documents/{document_id}"
    assert client.delete(path, headers=dev_headers("delete-viewer")).status_code == 403
    assert (tmp_path / stored_name).exists()

    assert client.delete(path, headers=owner).status_code == 204
    assert not (tmp_path / stored_name).exists()
    assert client.get(f"/api/v1/projects/{project_id}/documents", headers=owner).json() == []
    results = client.get(
        f"/api/v1/projects/{project_id}/documents/search",
        headers=owner,
        params={"q": "unique delete search term"},
    ).json()["results"]
    assert results == []
    assert client.delete(path, headers=owner).status_code == 404
    events = client.get(f"/api/v1/projects/{project_id}/audit", headers=owner).json()
    assert any(event["action"] == "document.delete" and event["target"] == document_id for event in events)


def test_delete_document_does_not_remove_other_project_file(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    owner = dev_headers("cross-project-owner")
    first = client.post("/api/v1/projects", headers=owner, json={"name": "First"}).json()["id"]
    second = client.post("/api/v1/projects", headers=owner, json={"name": "Second"}).json()["id"]
    document_id = client.post(
        f"/api/v1/projects/{first}/documents",
        headers=owner,
        files={"file": ("other.txt", b"other project document", "text/plain")},
    ).json()["id"]
    assert client.delete(f"/api/v1/projects/{second}/documents/{document_id}", headers=owner).status_code == 404
    assert len(client.get(f"/api/v1/projects/{first}/documents", headers=owner).json()) == 1


def test_delete_document_keeps_record_if_file_removal_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    owner = dev_headers("delete-failure-owner")
    project_id = client.post(
        "/api/v1/projects", headers=owner, json={"name": "Deletion Failure"}
    ).json()["id"]
    document_id = client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("keep.txt", b"keep this document", "text/plain")},
    ).json()["id"]

    def fail_delete(stored_name):
        raise PermissionError("Storage is read-only")

    monkeypatch.setattr("app.main.delete_document_file", fail_delete)
    response = client.delete(f"/api/v1/projects/{project_id}/documents/{document_id}", headers=owner)
    assert response.status_code == 500
    assert len(client.get(f"/api/v1/projects/{project_id}/documents", headers=owner).json()) == 1


def test_knowledge_answer_uses_only_the_selected_project(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    owner = dev_headers("knowledge-owner")
    first = client.post("/api/v1/projects", headers=owner, json={"name": "Knowledge First"}).json()["id"]
    second = client.post("/api/v1/projects", headers=owner, json={"name": "Knowledge Second"}).json()["id"]
    for project_id, name, content in [
        (first, "first.txt", b"eCall scope includes emergency calls."),
        (second, "second.txt", b"eCall scope includes private project details."),
    ]:
        assert client.post(
            f"/api/v1/projects/{project_id}/documents",
            headers=owner,
            files={"file": (name, content, "text/plain")},
        ).status_code == 200

    def fake_answer(question, passages, model=None):
        assert question == "What is the eCall scope?"
        assert all(passage.document_name == "first.txt" for passage in passages)
        return "Emergency calls are included. [1]"

    monkeypatch.setattr("app.main.generate_answer", fake_answer)
    path = f"/api/v1/projects/{first}/knowledge/answer"
    response = client.post(path, headers=owner, json={"question": " What is the eCall scope? "})
    assert response.status_code == 200
    result = response.json()
    assert result["answer"] == "Emergency calls are included. [1]"
    assert result["sources"][0]["document_name"] == "first.txt"
    assert result["sources"][0]["approval_status"] == "DRAFT"
    assert "emergency calls" in result["sources"][0]["text"]
    assert client.post(path, headers=dev_headers("knowledge-outsider"), json={"question": "eCall"}).status_code == 403
    assert any(event["action"] == "knowledge.answer" and event["outcome"] == "success"
               for event in client.get(f"/api/v1/projects/{first}/audit", headers=owner).json())


def test_knowledge_answer_without_matching_passages_does_not_call_model(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    owner = dev_headers("knowledge-empty-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Knowledge Empty"}).json()["id"]
    client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("scope.txt", b"Emergency calls are in scope.", "text/plain")},
    )

    def unexpected_call(question, passages, model=None):
        raise AssertionError("The model must not be called without matching passages")

    monkeypatch.setattr("app.main.generate_answer", unexpected_call)
    path = f"/api/v1/projects/{project_id}/knowledge/answer"
    response = client.post(path, headers=owner, json={"question": "Where is the transmission?"})
    assert response.status_code == 200
    assert response.json()["sources"] == []
    assert client.post(path, headers=owner, json={"question": "  "}).status_code == 422


def test_knowledge_answer_reports_unavailable_model(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    owner = dev_headers("knowledge-failure-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Knowledge Failure"}).json()["id"]
    client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("scope.txt", b"eCall emergency calls", "text/plain")},
    )

    def unavailable(question, passages, model=None):
        raise httpx.ConnectError("unavailable")

    monkeypatch.setattr("app.main.generate_answer", unavailable)
    response = client.post(
        f"/api/v1/projects/{project_id}/knowledge/answer",
        headers=owner,
        json={"question": "What is eCall?"},
    )
    assert response.status_code == 503
    assert "Local AI is unavailable" in response.json()["detail"]
    assert any(event["action"] == "knowledge.answer" and event["outcome"] == "failed"
               for event in client.get(f"/api/v1/projects/{project_id}/audit", headers=owner).json())


def test_knowledge_retrieval_prefers_passages_with_more_relevant_mentions():
    documents = [
        SimpleNamespace(id="1", original_name="overview.txt", version="1", approval_status="DRAFT",
                        extracted_text="The eCall scope is summarized here. Scope scope scope."),
        SimpleNamespace(id="2", original_name="details.txt", version="1", approval_status="DRAFT",
                        extracted_text="eCall standards. eCall crash trigger. eCall emergency response."),
    ]
    passages = find_passages("What is the eCall scope?", documents)
    assert passages[0].document_name == "details.txt"


def test_local_model_request_does_not_use_environment_proxies(monkeypatch):
    document = SimpleNamespace(
        id="1", original_name="scope.txt", version="1", approval_status="DRAFT",
        extracted_text="eCall supports emergency calls.",
    )
    passages = find_passages("eCall", [document])

    def fake_post(url, **kwargs):
        assert url == "http://ollama:11434/api/chat"
        assert kwargs["trust_env"] is False
        assert "eCall supports emergency calls." in kwargs["json"]["messages"][1]["content"]
        return httpx.Response(200, json={"message": {"content": "Emergency calls. [1]"}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr("app.knowledge_service.httpx.post", fake_post)
    assert generate_answer("eCall", passages) == "Emergency calls. [1]"


def test_model_selection_is_project_scoped_and_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    owner = dev_headers("model-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Model Project"}).json()["id"]
    client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("scope.txt", b"eCall emergency calls", "text/plain")},
    )
    monkeypatch.setattr("app.main.list_models", lambda: [{"name": "local:one", "size": 123}])

    def fake_answer(question, passages, model=None):
        assert model == "local:one"
        return "Emergency calls. [1]"

    monkeypatch.setattr("app.main.generate_answer", fake_answer)
    path = f"/api/v1/projects/{project_id}"
    assert client.get(f"{path}/models", headers=dev_headers("model-outsider")).status_code == 403
    assert client.get(f"{path}/models", headers=owner).json()["models"][0]["name"] == "local:one"
    assert client.post(f"{path}/knowledge/answer", headers=owner,
                       json={"question": "eCall?", "model": "local:one"}).status_code == 200
    assert client.post(f"{path}/knowledge/answer", headers=owner,
                       json={"question": "eCall?", "model": "unknown"}).status_code == 400


def test_model_import_requires_admin_and_valid_gguf():
    owner = dev_headers("model-import-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Import Project"}).json()["id"]
    viewer = dev_headers("model-import-viewer")
    viewer_id = client.get("/api/v1/me", headers=viewer).json()["user"]["id"]
    client.post(
        f"/api/v1/projects/{project_id}/memberships", headers=owner,
        json={"user_id": viewer_id, "role": "viewer"},
    )
    path = f"/api/v1/projects/{project_id}/models/import"
    files = {"file": ("model.gguf", b"not a model", "application/octet-stream")}
    assert client.post(path, headers=viewer, files=files, data={"template_model": "local:one"}).status_code == 403
    response = client.post(path, headers=owner, files=files, data={"template_model": "local:one"})
    assert response.status_code == 400
    assert "not a GGUF" in response.json()["detail"]


def test_model_import_returns_the_selectable_ollama_name(monkeypatch):
    class FakeOllama:
        def __init__(self, **kwargs):
            assert kwargs["trust_env"] is False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, url, **kwargs):
            if "/api/blobs/" in url:
                assert b"".join(kwargs["content"]) == b"GGUFtest"
                return httpx.Response(201, request=httpx.Request("POST", url))
            assert kwargs["json"]["template"] == "{{ .System }} {{ .Prompt }}"
            assert kwargs["json"]["parameters"] == {"stop": ["end"]}
            return httpx.Response(200, json={"status": "success"}, request=httpx.Request("POST", url))

    monkeypatch.setattr("app.ollama_service.httpx.Client", FakeOllama)
    monkeypatch.setattr("app.ollama_service.list_models", lambda: [{"name": "local:one"}])
    monkeypatch.setattr(
        "app.ollama_service.httpx.post",
        lambda url, **kwargs: httpx.Response(
            200, json={"template": "{{ .System }} {{ .Prompt }}", "parameters": 'stop "end"'},
            request=httpx.Request("POST", url),
        ),
    )
    model = UploadFile(file=BytesIO(b"GGUFtest"), size=8, filename="example.gguf")
    assert import_model(model, "local:one").startswith("import-example-")
    model.file.seek(0)
    assert import_model(model, "local:one").endswith(":latest")

