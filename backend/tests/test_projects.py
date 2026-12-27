# @file      test_projects.py
# @brief     Tests project creation, listing, health, and access isolation.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ["DATABASE_URL"] = "sqlite:///./test.db"
os.environ["DEV_AUTH"] = "true"
os.environ["DOCUMENT_STORAGE"] = "./test_storage"

from fastapi.testclient import TestClient

from app.config import settings
from app.database import Base, SessionLocal, engine, get_db
from app.main import app
from app.models import Document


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

