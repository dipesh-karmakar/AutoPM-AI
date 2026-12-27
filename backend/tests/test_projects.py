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

from fastapi.testclient import TestClient

from app.database import Base, engine, get_db
from app.main import app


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

