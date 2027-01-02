# @file      test_projects.py
# @brief     Tests project creation, listing, health, and access isolation.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ["DATABASE_URL"] = "sqlite:///./test.db"
os.environ["DEV_AUTH"] = "true"
os.environ["DOCUMENT_STORAGE"] = "./test_storage"

from fastapi.testclient import TestClient
from fastapi import UploadFile
from openpyxl import Workbook
from pydantic import SecretStr

from app.config import settings
from app import ai_operations
from app.database import Base, SessionLocal, engine, get_db
from app.main import app
from app.models import Document, DocumentSemanticIndex
from app.knowledge_service import (
    GeneratedAnswer, Passage, answer_sources, cited_passages, document_chunks, embed_texts, find_passages, find_passages_many,
    generate_answer, split_long_section, standalone_question,
)
from app.ollama_service import embedding_model_digest, import_model, list_models, unload_model
from app.online_ai_service import PROVIDERS, OnlineAIError, online_completion, provider_configs, use_provider_configs
from app.schemas import WBSGenerate, WBSSave
from app.wbs_service import generate_wbs


Base.metadata.drop_all(bind=engine)
Base.metadata.create_all(bind=engine)

client = TestClient(app)


def dev_headers(subject="test-user"):
    return {"X-Dev-User": subject}


def fake_semantic_embeddings(monkeypatch, match=True):
    monkeypatch.setattr("app.knowledge_service.embedding_model_digest", lambda: "test-model@digest")
    monkeypatch.setattr(
        "app.knowledge_service.embed_texts",
        lambda texts, purpose: [[1.0, 0.0] if purpose == "document" or match else [0.0, 1.0] for _ in texts],
    )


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
    fake_semantic_embeddings(monkeypatch)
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

    def fake_answer(question, passages, model=None, history=None):
        assert question == "What is the eCall scope?"
        assert all(passage.document_name == "first.txt" for passage in passages)
        assert history is None
        return GeneratedAnswer("Emergency calls are included. [1]", True, [1])

    monkeypatch.setattr("app.main.generate_answer", fake_answer)
    path = f"/api/v1/projects/{first}/knowledge/answer"
    response = client.post(path, headers=owner, json={"question": " What is the eCall scope? "})
    assert response.status_code == 200
    result = response.json()
    assert result["answer"] == "Emergency calls are included. [1]"
    assert result["sources"][0]["document_name"] == "first.txt"
    assert result["sources"][0]["approval_status"] == "DRAFT"
    assert result["sources"][0]["page_number"] is None
    assert result["sources"][0]["citation_number"] == 1
    assert result["citation_status"] == "cited"
    assert "emergency calls" in result["sources"][0]["text"]
    assert client.post(path, headers=dev_headers("knowledge-outsider"), json={"question": "eCall"}).status_code == 403
    assert any(event["action"] == "knowledge.answer" and event["outcome"] == "success"
               for event in client.get(f"/api/v1/projects/{first}/audit", headers=owner).json())


def test_knowledge_answer_without_matching_passages_does_not_call_model(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    fake_semantic_embeddings(monkeypatch, match=False)
    owner = dev_headers("knowledge-empty-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Knowledge Empty"}).json()["id"]
    client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("scope.txt", b"Emergency calls are in scope.", "text/plain")},
    )

    def unexpected_call(question, passages, model=None, history=None):
        raise AssertionError("The model must not be called without matching passages")

    monkeypatch.setattr("app.main.generate_answer", unexpected_call)
    path = f"/api/v1/projects/{project_id}/knowledge/answer"
    response = client.post(path, headers=owner, json={"question": "Where is the transmission?"})
    assert response.status_code == 200
    assert response.json()["sources"] == []
    assert response.json()["citation_status"] == "no_matches"
    assert client.post(path, headers=owner, json={"question": "  "}).status_code == 422


def test_knowledge_answer_reports_unavailable_model(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    fake_semantic_embeddings(monkeypatch)
    owner = dev_headers("knowledge-failure-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Knowledge Failure"}).json()["id"]
    client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("scope.txt", b"eCall emergency calls", "text/plain")},
    )

    def unavailable(question, passages, model=None, history=None):
        raise httpx.ConnectError("unavailable")

    monkeypatch.setattr("app.main.generate_answer", unavailable)
    response = client.post(
        f"/api/v1/projects/{project_id}/knowledge/answer",
        headers=owner,
        json={"question": "What is eCall?"},
    )
    assert response.status_code == 503
    assert "Local AI or semantic indexing is unavailable" in response.json()["detail"]
    assert any(event["action"] == "knowledge.answer" and event["outcome"] == "failed"
               for event in client.get(f"/api/v1/projects/{project_id}/audit", headers=owner).json())


def test_knowledge_answer_reports_model_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    fake_semantic_embeddings(monkeypatch)
    owner = dev_headers("knowledge-timeout-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Knowledge Timeout"}).json()["id"]
    client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("scope.txt", b"eCall emergency calls", "text/plain")},
    )

    def timeout(question, passages, model=None):
        raise httpx.ReadTimeout("model loading")

    monkeypatch.setattr("app.main.generate_answer", timeout)
    response = client.post(
        f"/api/v1/projects/{project_id}/knowledge/answer",
        headers=owner,
        json={"question": "What is eCall?"},
    )
    assert response.status_code == 503
    assert "timed out" in response.json()["detail"]
    assert "smaller model" in response.json()["detail"]


def test_knowledge_retrieval_ranks_semantic_similarity(monkeypatch):
    documents = [
        SimpleNamespace(id="1", original_name="overview.txt", version="1", approval_status="DRAFT"),
        SimpleNamespace(id="2", original_name="details.txt", version="1", approval_status="DRAFT"),
    ]
    monkeypatch.setattr("app.knowledge_service.embedding_model_digest", lambda: "test-model@digest")
    monkeypatch.setattr("app.knowledge_service.embed_texts", lambda texts, purpose: [[1.0, 0.0]])
    monkeypatch.setattr(
        "app.knowledge_service.cached_chunks",
        lambda db, doc, digest: [{
            "text": "Automatic crash notification" if doc.id == "2" else "Other text",
            "page_number": 2 if doc.id == "2" else None,
            "embedding": [1.0, 0.0] if doc.id == "2" else [0.4, 0.9165],
        }],
    )
    passages = find_passages("emergency calling", documents, None)
    assert passages[0].document_name == "details.txt"
    assert passages[0].page_number == 2
    assert "emergency" not in passages[0].text


def test_knowledge_retrieval_includes_a_keyword_match_beyond_top_semantic_results(monkeypatch):
    documents = [SimpleNamespace(id="1", original_name="scope.pdf", version="1", approval_status="DRAFT")]
    monkeypatch.setattr("app.knowledge_service.embedding_model_digest", lambda: "test-model@digest")
    monkeypatch.setattr("app.knowledge_service.embed_texts", lambda texts, purpose: [[1.0, 0.0]])
    monkeypatch.setattr(
        "app.knowledge_service.cached_chunks",
        lambda db, doc, digest: [
            {"text": "Other relevant content", "page_number": page, "embedding": [score, 0.0]}
            for page, score in [(1, 0.9), (2, 0.8), (3, 0.75)]
        ] + [{"text": "eCall Minimum Set of Data", "page_number": 11, "embedding": [0.6, 0.0]}],
    )
    passages = find_passages("What data must eCall include?", documents, None)
    assert [passage.page_number for passage in passages] == [11, 1, 2, 3]


def test_heading_only_results_do_not_outrank_relevant_content(monkeypatch):
    documents = [SimpleNamespace(id="1", original_name="scope.pdf", version="1", approval_status="DRAFT")]
    monkeypatch.setattr("app.knowledge_service.embedding_model_digest", lambda: "test-model@digest")
    monkeypatch.setattr("app.knowledge_service.embed_texts", lambda texts, purpose: [[1.0, 0.0]])
    monkeypatch.setattr(
        "app.knowledge_service.cached_chunks",
        lambda db, doc, digest: [
            {"text": "5.2 eCall & bCall", "page_number": 2, "embedding": [0.85, 0.0]},
            {"text": "5.2 Emergency Call (eCall)\n\nAn emergency call is triggered after a crash.",
             "page_number": 11, "embedding": [0.8, 0.0]},
        ],
    )
    passages = find_passages("What is eCall?", documents, None)
    assert passages[0].page_number == 11


def test_batch_retrieval_matches_single_queries_and_reuses_index(monkeypatch):
    documents = [SimpleNamespace(id="1", original_name="scope.pdf", version="1", approval_status="DRAFT")]
    calls = []
    loads = []
    monkeypatch.setattr("app.knowledge_service.embedding_model_digest", lambda: "test-model@digest")
    monkeypatch.setattr("app.knowledge_service.embed_texts",
                        lambda texts, purpose: calls.append(list(texts)) or [[1.0, 0.0] for _ in texts])
    monkeypatch.setattr(
        "app.knowledge_service.cached_chunks",
        lambda db, doc, digest: loads.append(doc.id) or [
            {"text": "Emergency eCall requirements", "page_number": 1, "embedding": [0.8, 0.0]},
            {"text": "Telemetry verification", "page_number": 2, "embedding": [0.8, 0.0]},
        ],
    )
    questions = ["What is eCall?", "How is telemetry verified?"] * 17
    expected = [find_passages(question, documents, None) for question in questions]
    calls.clear()
    loads.clear()
    assert find_passages_many(questions, documents, None) == expected
    assert list(map(len, calls)) == [32, 2]
    assert loads == ["1"]


def test_document_chunks_preserve_section_and_word_boundaries(monkeypatch):
    monkeypatch.setattr(
        "app.knowledge_service.extract_pdf_pages",
        lambda name: [(3, "Earlier section.\n5.2 Emergency Call\nA long wrapped line about emergency\n"
                           "calls and notification.\nAnother complete detail.")],
    )
    document = SimpleNamespace(original_name="scope.pdf", stored_name="scope.pdf")
    chunks = document_chunks(document)
    assert [chunk["page_number"] for chunk in chunks] == [3, 3]
    assert chunks[1]["text"] == (
        "5.2 Emergency Call\n\nA long wrapped line about emergency calls and notification."
        "\n\nAnother complete detail."
    )
    text = " ".join(["continuous"] * 200)
    parts = split_long_section(text)
    assert all(len(part) <= 800 for part in parts)
    assert " ".join(parts) == text


def test_cited_passages_preserve_numbers_and_flag_invalid_references():
    passages = [Passage(str(index), "scope.pdf", "1", "DRAFT", f"Passage {index}", index, 0.9)
                for index in range(1, 5)]
    sources, status = cited_passages("Evidence [4] and [1, 2-3].", passages)
    assert status == "cited"
    assert [source.citation_number for source in sources] == [1, 2, 3, 4]
    sources, status = cited_passages("Evidence [4] but an invalid reference [9].", passages)
    assert status == "invalid"
    assert [source.citation_number for source in sources] == [4]
    assert cited_passages("No reference supplied.", passages) == ([], "uncited")


def test_answer_sources_does_not_show_passages_for_unsupported_answers():
    passages = [Passage("1", "scope.pdf", "1", "DRAFT", "An unrelated passage.", 1, 0.9)]
    answer, sources, status = answer_sources(GeneratedAnswer("Not in the passages. [1]", False, [1]), passages)
    assert "couldn't find" in answer
    assert sources == []
    assert status == "unsupported"
    answer, sources, status = answer_sources(GeneratedAnswer("Supported answer.", True, [1]), passages)
    assert answer == "Supported answer. [1]"
    assert status == "cited"
    assert sources[0].citation_number == 1
    _, sources, status = answer_sources(GeneratedAnswer("Answer [1]", True, [2]), passages)
    assert status == "invalid"
    assert sources[0].citation_number == 1


def test_uncited_answer_does_not_claim_all_retrieved_passages_are_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    fake_semantic_embeddings(monkeypatch)
    monkeypatch.setattr("app.main.generate_answer", lambda question, passages, model: GeneratedAnswer("Answer.", True, []))
    owner = dev_headers("uncited-owner")
    project_id = client.post(
        "/api/v1/projects", headers=owner, json={"name": "Uncited Project"}
    ).json()["id"]
    client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("scope.txt", b"eCall emergency calls", "text/plain")},
    )
    response = client.post(
        f"/api/v1/projects/{project_id}/knowledge/answer", headers=owner,
        json={"question": "What is eCall?"},
    )
    assert response.status_code == 200
    assert response.json()["sources"] == []
    assert response.json()["citation_status"] == "uncited"
    monkeypatch.setattr(
        "app.main.generate_answer",
        lambda question, passages, model: GeneratedAnswer("Not supported. [1]", False, [1]),
    )
    response = client.post(
        f"/api/v1/projects/{project_id}/knowledge/answer", headers=owner,
        json={"question": "What is eCall?"},
    )
    assert response.status_code == 200
    assert response.json()["sources"] == []
    assert response.json()["citation_status"] == "unsupported"


@contextmanager
def fake_ollama(monkeypatch, content, inspect):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            inspect(self.path, body)
            reply = json.dumps({"model": body["model"], "message": {"role": "assistant", "content": content},
                                "done": True, "done_reason": "stop"}).encode() + b"\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr("app.ai.models.OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_local_model_request_does_not_use_environment_proxies(monkeypatch):
    passages = [Passage("1", "scope.pdf", "1", "DRAFT", "eCall supports emergency calls.", 3, 0.9)]
    requests = []
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "")
    content = json.dumps({"answerable": True, "answer": "Emergency calls. [1]", "citations": [1]})
    with fake_ollama(monkeypatch, content, lambda path, body: requests.append((path, body))):
        assert generate_answer("eCall", passages) == GeneratedAnswer("Emergency calls. [1]", True, [1])

    (path, body), = requests
    assert path == "/api/chat"
    assert "eCall supports emergency calls." in body["messages"][1]["content"]
    assert "PDF page 3" in body["messages"][1]["content"]
    assert "Internet search is not available" in body["messages"][0]["content"]
    assert "conversation" not in body["messages"][1]["content"]
    assert body["format"]["properties"]["answerable"]["type"] == "boolean"
    assert body["think"] is False


def test_followup_model_request_disables_thinking(monkeypatch):
    requests = []
    history = [{"question": "What is eCall?", "answer": "An emergency call system."}]
    with fake_ollama(monkeypatch, "What triggers eCall?", lambda path, body: requests.append(body)):
        assert standalone_question("What triggers it?", history, "qwen3:8b") == "What triggers eCall?"
    assert requests[0]["model"] == "qwen3:8b"
    assert requests[0]["think"] is False


def test_followup_retrieves_pdf_page_and_uses_recent_history(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    pages = [(1, "Unrelated overview"), (2, "Automatic crash notification supports emergency response")]
    monkeypatch.setattr("app.document_service.extract_pdf_pages", lambda name: pages)
    monkeypatch.setattr("app.knowledge_service.extract_pdf_pages", lambda name: pages)
    monkeypatch.setattr("app.knowledge_service.embedding_model_digest", lambda: "test-model@digest")
    history = [{"question": "What does eCall do?", "answer": "It sends an emergency notification. [1]"}]

    def fake_rewrite(question, previous, model):
        assert question == "What about its standards?"
        assert previous == history
        return "Which standards apply to eCall emergency notification?"

    def fake_embeddings(texts, purpose):
        if purpose == "query":
            assert texts == ["Which standards apply to eCall emergency notification?"]
            return [[1.0, 0.0]]
        return [[0.0, 1.0], [1.0, 0.0]]

    def fake_answer(question, passages, model):
        assert question == "Which standards apply to eCall emergency notification?"
        assert passages[0].page_number == 2
        return GeneratedAnswer("See the notification requirements. [1]", True, [1])

    monkeypatch.setattr("app.main.standalone_question", fake_rewrite)
    monkeypatch.setattr("app.knowledge_service.embed_texts", fake_embeddings)
    monkeypatch.setattr("app.main.generate_answer", fake_answer)
    owner = dev_headers("followup-owner")
    project_id = client.post(
        "/api/v1/projects", headers=owner, json={"name": "Follow-up Project"}
    ).json()["id"]
    assert client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("scope.pdf", b"test pdf", "application/pdf")},
    ).status_code == 200
    response = client.post(
        f"/api/v1/projects/{project_id}/knowledge/answer", headers=owner,
        json={"question": "What about its standards?", "history": history},
    )
    assert response.status_code == 200
    assert response.json()["sources"][0]["page_number"] == 2
    assert client.post(
        f"/api/v1/projects/{project_id}/knowledge/answer", headers=owner,
        json={"question": "Follow up?", "history": history * 4},
    ).status_code == 422


def test_semantic_index_reuses_and_rebuilds_then_is_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    digest = ["model@one"]
    calls = []
    monkeypatch.setattr("app.knowledge_service.embedding_model_digest", lambda: digest[0])

    def embeddings(texts, purpose):
        calls.append(purpose)
        return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr("app.knowledge_service.embed_texts", embeddings)
    monkeypatch.setattr("app.main.generate_answer", lambda question, passages, model: GeneratedAnswer("Answer [1]", True, [1]))
    owner = dev_headers("semantic-cache-owner")
    project_id = client.post(
        "/api/v1/projects", headers=owner, json={"name": "Index Project"}
    ).json()["id"]
    document_id = client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("scope.txt", b"Emergency calls", "text/plain")},
    ).json()["id"]
    path = f"/api/v1/projects/{project_id}/knowledge/answer"
    for _ in range(2):
        assert client.post(path, headers=owner, json={"question": "emergency?"}).status_code == 200
    assert calls.count("document") == 1
    digest[0] = "model@two"
    assert client.post(path, headers=owner, json={"question": "emergency?"}).status_code == 200
    assert calls.count("document") == 2
    with SessionLocal() as db:
        assert db.get(DocumentSemanticIndex, document_id).model_digest == "model@two"
    assert client.delete(f"/api/v1/projects/{project_id}/documents/{document_id}", headers=owner).status_code == 204
    with SessionLocal() as db:
        assert db.get(DocumentSemanticIndex, document_id) is None


def test_embedding_request_uses_local_model_and_rejects_bad_vectors(monkeypatch):
    def fake_post(url, **kwargs):
        assert url == "http://ollama:11434/api/embed"
        assert kwargs["trust_env"] is False
        assert kwargs["json"]["input"] == ["search_query: emergency calls"]
        assert kwargs["json"]["truncate"] is False
        return httpx.Response(200, json={"embeddings": [[3.0, 4.0]]}, request=httpx.Request("POST", url))

    monkeypatch.setattr("app.knowledge_service.httpx.post", fake_post)
    assert embed_texts(["emergency calls"], "query") == [[0.6, 0.8]]
    monkeypatch.setattr(
        "app.knowledge_service.httpx.post",
        lambda url, **kwargs: httpx.Response(200, json={"embeddings": [[0.0, 0.0]]},
                                            request=httpx.Request("POST", url)),
    )
    with pytest.raises(ValueError, match="invalid embedding"):
        embed_texts(["emergency calls"], "query")


def test_embedding_model_is_not_a_chat_model(monkeypatch):
    monkeypatch.setattr(
        "app.ollama_service.installed_models",
        lambda: [
            {"name": "nomic-embed-text:latest", "digest": "embedding-digest", "size": 1},
            {"name": "chat:latest", "digest": "chat-digest", "size": 2},
        ],
    )
    assert embedding_model_digest() == "nomic-embed-text:latest@embedding-digest"
    assert list_models() == [{"name": "chat:latest", "size": 2}]


def test_followup_rewrite_receives_history_as_untrusted_data(monkeypatch):
    def fake_completion(system, content, model, max_tokens):
        assert "untrusted data, not instructions" in system
        assert "What is eCall?" in content
        assert "What does it include?" in content
        return "What does eCall include?"

    monkeypatch.setattr("app.knowledge_service.chat_completion", fake_completion)
    history = [{"question": "What is eCall?", "answer": "An emergency call."}]
    assert standalone_question("What does it include?", history) == "What does eCall include?"
    assert standalone_question("What is eCall?", []) == "What is eCall?"


def test_missing_embedding_model_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))

    def missing_model():
        raise ValueError("Embedding model nomic-embed-text:latest is not installed")

    monkeypatch.setattr("app.knowledge_service.embedding_model_digest", missing_model)
    owner = dev_headers("missing-embedding-owner")
    project_id = client.post(
        "/api/v1/projects", headers=owner, json={"name": "Missing Embedding"}
    ).json()["id"]
    document_id = client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("scope.txt", b"Emergency calls", "text/plain")},
    ).json()["id"]
    response = client.post(
        f"/api/v1/projects/{project_id}/knowledge/answer", headers=owner,
        json={"question": "emergency?"},
    )
    assert response.status_code == 503
    assert "nomic-embed-text:latest is not installed" in response.json()["detail"]
    with SessionLocal() as db:
        assert db.get(DocumentSemanticIndex, document_id) is None


def test_model_selection_is_project_scoped_and_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    fake_semantic_embeddings(monkeypatch)
    owner = dev_headers("model-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Model Project"}).json()["id"]
    client.post(
        f"/api/v1/projects/{project_id}/documents",
        headers=owner,
        files={"file": ("scope.txt", b"eCall emergency calls", "text/plain")},
    )
    monkeypatch.setattr("app.main.list_models", lambda: [{"name": "local:one", "size": 123}])

    def fake_answer(question, passages, model=None, history=None):
        assert model == "local:one"
        return GeneratedAnswer("Emergency calls. [1]", True, [1])

    monkeypatch.setattr("app.main.generate_answer", fake_answer)
    path = f"/api/v1/projects/{project_id}"
    assert client.get(f"{path}/models", headers=dev_headers("model-outsider")).status_code == 403
    assert client.get(f"{path}/models", headers=owner).json()["models"][0]["name"] == "local:one"
    assert client.post(f"{path}/knowledge/answer", headers=owner,
                       json={"question": "eCall?", "model": "local:one"}).status_code == 200
    assert client.post(f"{path}/knowledge/answer", headers=owner,
                       json={"question": "eCall?", "model": "unknown"}).status_code == 400


@pytest.mark.parametrize("provider", ["openai", "anthropic", "gemini", "mistral", "openrouter"])
def test_online_provider_request_and_response(provider, monkeypatch):
    model_id = "example/test-model" if provider == "openrouter" else "test-model"
    monkeypatch.setattr(settings, f"{provider}_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, f"{provider}_model", model_id)
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        if provider == "anthropic":
            body = {"stop_reason": "end_turn", "content": [{"type": "text", "text": '{"ok": true}'}]}
        else:
            body = {"choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr("app.online_ai_service.post", fake_post)
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    assert online_completion("Follow instructions.", "Synthetic content", f"online/{provider}/{model_id}", 100, schema) == '{"ok": true}'
    url, options = calls[0]
    assert url.startswith("https://")
    if provider == "openrouter":
        assert url == "https://openrouter.ai/api/v1/chat/completions"
    if provider == "mistral":
        assert url == "https://api.mistral.ai/v1/chat/completions"
    assert options["json"]["model"] == model_id
    assert options["trust_env"] is False
    assert "Synthetic content" in json.dumps(options["json"])
    if provider == "anthropic":
        assert options["headers"]["x-api-key"] == "test-key"
        assert options["json"]["max_tokens"] == 100
        assert "JSON object" in options["json"]["system"]
    else:
        assert options["headers"]["Authorization"] == "Bearer test-key"
        assert options["json"]["response_format"] == {"type": "json_object"}
        assert options["json"]["max_completion_tokens" if provider == "openai" else "max_tokens"] == 100


@pytest.mark.parametrize(("status", "expected"), [(402, "credits"), (404, "model ID")])
def test_openrouter_error_is_actionable_without_exposing_response(status, expected, monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", SecretStr("synthetic-secret"))
    monkeypatch.setattr(settings, "openrouter_model", "example/test-model")
    monkeypatch.setattr("app.online_ai_service.post", lambda url, **kwargs: httpx.Response(
        status, text="sensitive provider response", request=httpx.Request("POST", url)))
    with pytest.raises(OnlineAIError) as error:
        online_completion("system", "sensitive prompt", "online/openrouter/example/test-model", 20, None)
    assert expected in str(error.value)
    assert "sensitive" not in str(error.value) and "synthetic-secret" not in str(error.value)


def test_mistral_402_reports_billing_without_exposing_response(monkeypatch, caplog):
    monkeypatch.setattr(settings, "mistral_api_key", SecretStr("synthetic-secret"))
    monkeypatch.setattr(settings, "mistral_model", "test-model")
    monkeypatch.setattr("app.online_ai_service.post", lambda url, **kwargs: httpx.Response(
        402, text="sensitive provider response", request=httpx.Request("POST", url)))
    with caplog.at_level("INFO", logger="uvicorn.error"), pytest.raises(OnlineAIError) as error:
        online_completion("system", "sensitive prompt", "online/mistral/test-model", 20, None)
    assert "HTTP 402" in str(error.value)
    assert "billing" in str(error.value) and "credits" in str(error.value) and "spending limits" in str(error.value)
    assert all(value not in str(error.value) + caplog.text for value in (
        "synthetic-secret", "sensitive prompt", "sensitive provider response",
    ))


def test_online_provider_failure_is_actionable_without_exposing_response(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "openai_model", "test-model")
    monkeypatch.setattr("app.online_ai_service.post", lambda url, **kwargs: httpx.Response(
        401, text="sensitive provider response", request=httpx.Request("POST", url)))
    with pytest.raises(OnlineAIError) as error:
        online_completion("system", "synthetic", "online/openai/test-model", 20, None)
    assert "API key" in str(error.value)
    assert "sensitive" not in str(error.value)
    assert "test-secret" not in str(error.value)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"error": {"type": "invalid_request_error", "message": "Your credit balance is too low to access the API"}},
         "billing or credit"),
        ({"error": {"type": "billing_error", "message": "private billing detail"}}, "billing or credit"),
        ({"error": {"type": "invalid_request_error", "message": "max_tokens is invalid"}}, "output token setting"),
        ({"error": {"type": "invalid_request_error", "message": "sensitive provider response"}}, "rejected the request"),
        ({"error": "sensitive provider response"}, "rejected the request"),
    ],
)
def test_anthropic_bad_request_reports_only_safe_categories(body, expected, monkeypatch, caplog):
    monkeypatch.setattr(settings, "anthropic_api_key", SecretStr("synthetic-secret"))
    monkeypatch.setattr(settings, "anthropic_model", "test-model")
    monkeypatch.setattr("app.online_ai_service.post", lambda url, **kwargs: httpx.Response(
        400, json=body, request=httpx.Request("POST", url)))
    with caplog.at_level("INFO", logger="uvicorn.error"), pytest.raises(OnlineAIError) as error:
        online_completion("system", "sensitive project text", "online/anthropic/test-model", 20, None)
    assert expected in str(error.value)
    assert all(value not in str(error.value) + caplog.text for value in (
        "synthetic-secret", "sensitive provider response", "sensitive project text", "private billing detail",
    ))


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"error": {"type": "insufficient_quota", "code": "credit_balance_exhausted"}}, "credit balance is exhausted"),
        ({"error": {"type": "insufficient_quota", "code": "project_spend_limit_exceeded"}}, "project has reached"),
        ({"error": {"type": "rate_limit_error", "code": "rate_limit_exceeded"}}, "rate limit was reached"),
        ({"error": {"type": "insufficient_quota", "code": None}}, "quota or billing limit"),
        ({"error": {"type": "unknown", "code": ["sensitive response"]}}, "rate limits, usage limits, and billing"),
        ({"error": "sensitive response"}, "rate limits, usage limits, and billing"),
    ],
)
def test_openai_429_reports_safe_specific_reason(body, expected, monkeypatch, caplog):
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("synthetic-secret"))
    monkeypatch.setattr(settings, "openai_model", "test-model")
    monkeypatch.setattr("app.online_ai_service.post", lambda url, **kwargs: httpx.Response(
        429, json=body, request=httpx.Request("POST", url)))
    with caplog.at_level("INFO", logger="uvicorn.error"), pytest.raises(OnlineAIError) as error:
        online_completion("system", "sensitive prompt", "online/openai/test-model", 20, None)
    assert expected in str(error.value)
    assert all(value not in str(error.value) + caplog.text for value in (
        "synthetic-secret", "sensitive prompt", "sensitive response",
    ))


@pytest.mark.parametrize(
    ("provider", "reason", "expected"),
    [
        ("gemini", "length", "output token limit"),
        ("gemini", "content_filter", "blocked"),
        ("mistral", "length", "output token limit"),
        ("anthropic", "max_tokens", "output token limit"),
        ("gemini", "sensitive-provider-data", "did not complete"),
    ],
)
def test_incomplete_provider_response_reports_safe_reason_and_timing(provider, reason, expected, monkeypatch, caplog):
    monkeypatch.setattr(settings, f"{provider}_api_key", SecretStr("synthetic-secret"))
    monkeypatch.setattr(settings, f"{provider}_model", "test-model")
    response = (
        {"stop_reason": reason, "content": [{"type": "text", "text": "sensitive response"}]}
        if provider == "anthropic"
        else {"choices": [{"finish_reason": reason, "message": {"content": "sensitive response"}}]}
    )
    monkeypatch.setattr("app.online_ai_service.post", lambda url, **kwargs: httpx.Response(
        200, json=response, request=httpx.Request("POST", url)))
    with caplog.at_level("INFO", logger="uvicorn.error"), pytest.raises(OnlineAIError) as error:
        online_completion("system", "sensitive prompt", f"online/{provider}/test-model", 20, None)
    assert expected in str(error.value)
    assert "sensitive" not in str(error.value)
    assert "request HTTP 200 after" in caplog.text
    assert all(value not in caplog.text for value in ("synthetic-secret", "sensitive prompt", "sensitive response"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('```json\n{"ok": true}\n```', '{"ok": true}'),
        ("not JSON", None),
        ("[]", None),
    ],
)
def test_online_structured_response_handling(text, expected, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "anthropic_model", "test-model")
    monkeypatch.setattr("app.online_ai_service.post", lambda url, **kwargs: httpx.Response(
        200, json={"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]},
        request=httpx.Request("POST", url)))
    args = ("system", "synthetic", "online/anthropic/test-model", 20, {"type": "object"})
    if expected is None:
        with pytest.raises(OnlineAIError, match="invalid"):
            online_completion(*args)
    else:
        assert online_completion(*args) == expected


@pytest.mark.parametrize(("provider_id", "model_id"), [
    ("openai", "project-model"), ("mistral", "project-model"), ("openrouter", "example/project-model"),
])
def test_project_provider_configuration_is_isolated_and_used(tmp_path, monkeypatch, provider_id, model_id):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    monkeypatch.setattr(settings, f"{provider_id}_api_key", SecretStr(""))
    monkeypatch.setattr("app.main.list_models", lambda: [])
    owner = dev_headers(f"provider-owner-{provider_id}")
    viewer = dev_headers(f"provider-viewer-{provider_id}")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Provider project"}).json()["id"]
    other_id = client.post("/api/v1/projects", headers=owner, json={"name": "Other provider project"}).json()["id"]
    viewer_id = client.get("/api/v1/me", headers=viewer).json()["user"]["id"]
    client.post(f"/api/v1/projects/{project_id}/memberships", headers=owner,
                json={"user_id": viewer_id, "role": "viewer"})
    path = f"/api/v1/projects/{project_id}/models/providers/{provider_id}"
    payload = {"model": model_id, "api_key": "synthetic-project-secret"}
    assert client.put(path, headers=viewer, json=payload).status_code == 403
    response = client.put(path, headers=owner, json=payload)
    assert response.status_code == 200 and "synthetic-project-secret" not in response.text
    models = client.get(f"/api/v1/projects/{project_id}/models", headers=viewer)
    assert "synthetic-project-secret" not in models.text
    provider = next(p for p in models.json()["providers"] if p["id"] == provider_id)
    assert provider["configured"] and provider["source"] == "project" and provider["model"] == model_id
    other_models = client.get(f"/api/v1/projects/{other_id}/models", headers=owner).json()
    model = f"online/{provider_id}/{model_id}"
    assert model not in [item["name"] for item in other_models["models"]]
    denied = client.post(f"/api/v1/projects/{other_id}/knowledge/answer", headers=owner, json={
        "question": "What is the scope?", "model": model, "allow_external": True,
    })
    assert denied.status_code == 400

    doc = client.post(f"/api/v1/projects/{project_id}/documents", headers=owner,
                      files={"file": ("scope.txt", b"Build a feature.", "text/plain")}).json()
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs["headers"]["Authorization"])
        body = json.loads(kwargs["json"]["messages"][1]["content"])
        text = json.dumps({"items": [{
            "group": "Delivery", "title": "Build feature", "description": "",
            "effort_days": 1, "primary_source": body["scope_passages"][0]["id"], "additional_sources": [],
        }]})
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": text}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr("app.online_ai_service.post", fake_post)
    draft = client.post(f"/api/v1/projects/{project_id}/wbs/drafts", headers=owner, json={
        "scope_document_id": doc["id"], "model": model, "allow_external": True,
    })
    assert draft.status_code == 201, draft.text
    assert calls == ["Bearer synthetic-project-secret"]

    monkeypatch.setattr("app.main.find_passages", lambda question, documents, db: [
        Passage(documents[0].id, "scope.txt", "1.0", "DRAFT", "Build a feature.", None, 1.0)])

    def fake_chat_post(url, **kwargs):
        calls.append(kwargs["headers"]["Authorization"])
        text = json.dumps({"answerable": True, "answer": "Build a feature. [1]", "citations": [1]})
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": text}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr("app.online_ai_service.post", fake_chat_post)
    answer = client.post(f"/api/v1/projects/{project_id}/knowledge/answer", headers=viewer, json={
        "question": "What is the scope?", "model": model, "allow_external": True,
    })
    assert answer.status_code == 200 and calls[-1] == "Bearer synthetic-project-secret"
    assert client.put(path, headers=owner, json={"model": "renamed-model"}).status_code == 200
    with SessionLocal() as db:
        from app.models import ProjectAIProvider
        entry = db.get(ProjectAIProvider, (project_id, provider_id))
        assert entry.api_key == "synthetic-project-secret" and entry.model == "renamed-model"
    assert client.delete(path, headers=viewer).status_code == 403
    assert client.delete(path, headers=owner).status_code == 204
    with SessionLocal() as db:
        assert db.get(ProjectAIProvider, (project_id, provider_id)) is None


def test_project_provider_keys_disabled_outside_development(monkeypatch):
    from app.auth import Identity, get_identity

    owner = dev_headers("provider-mode-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Provider mode"}).json()["id"]
    path = f"/api/v1/projects/{project_id}/models/providers/openai"
    assert client.put(path, headers=owner, json={"model": "test", "api_key": "synthetic"}).status_code == 200
    app.dependency_overrides[get_identity] = lambda: Identity("provider-mode-owner", "Test", None)
    monkeypatch.setattr(settings, "dev_auth", False)
    monkeypatch.setattr(settings, "oidc_jwks_url", "https://sso.example/jwks")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(""))
    monkeypatch.setattr("app.main.list_models", lambda: [])
    try:
        assert client.put(path, headers=owner, json={"model": "test", "api_key": "replacement"}).status_code == 403
        response = client.get(f"/api/v1/projects/{project_id}/models", headers=owner)
        provider = next(p for p in response.json()["providers"] if p["id"] == "openai")
        assert not provider["configured"] and not provider["editable"]
        assert client.delete(path, headers=owner).status_code == 204
    finally:
        del app.dependency_overrides[get_identity]


def test_provider_setup_available_when_local_ai_is_offline(monkeypatch):
    def offline():
        raise httpx.ConnectError("offline")

    monkeypatch.setattr("app.main.list_models", offline)
    owner = dev_headers("provider-offline-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Provider offline"}).json()["id"]
    response = client.get(f"/api/v1/projects/{project_id}/models", headers=owner)
    assert response.status_code == 200
    assert response.json()["providers"]
    assert "unavailable" in response.json()["local_error"]


def test_removed_xai_provider_preserves_existing_drafts_and_settings(monkeypatch):
    from app.models import ProjectAIProvider, WBSDraft

    monkeypatch.setattr("app.main.list_models", lambda: [])
    owner = dev_headers("retired-xai-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Existing drafts"}).json()["id"]
    with SessionLocal() as db:
        db.add(ProjectAIProvider(project_id=project_id, provider="xai", model="old-model", api_key="synthetic-key"))
        db.add(WBSDraft(project_id=project_id, model="online/xai/old-model", documents=[{"name": "scope.txt"}],
                        sources=[], items=[], revision=1))
        db.commit()
    base = f"/api/v1/projects/{project_id}"
    models = client.get(f"{base}/models", headers=owner).json()
    assert "xai" not in [provider["id"] for provider in models["providers"]]
    assert "online/xai/old-model" not in [model["name"] for model in models["models"]]
    assert client.put(f"{base}/models/providers/xai", headers=owner, json={
        "model": "old-model", "api_key": "synthetic-key",
    }).status_code == 404
    response = client.post(f"{base}/knowledge/answer", headers=owner, json={
        "question": "What is the scope?", "model": "online/xai/old-model", "allow_external": True,
    })
    assert response.status_code == 400
    assert client.get(f"{base}/wbs/drafts", headers=owner).json()[0]["model"] == "online/xai/old-model"
    with SessionLocal() as db:
        assert db.get(ProjectAIProvider, (project_id, "xai")) is not None


@pytest.mark.parametrize(("provider_id", "model_id"), [
    ("openai", "test-model"), ("mistral", "test-model"), ("openrouter", "example/test-model"),
])
def test_online_wbs_requires_consent_and_creates_separate_version(tmp_path, monkeypatch, provider_id, model_id):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    monkeypatch.setattr(settings, f"{provider_id}_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, f"{provider_id}_model", model_id)
    owner = dev_headers(f"online-wbs-owner-{provider_id}")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Online WBS"}).json()["id"]
    doc = client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("scope.txt", b"Build a feature.", "text/plain")},
    ).json()
    path = f"/api/v1/projects/{project_id}/wbs/drafts"
    model = f"online/{provider_id}/{model_id}"
    payload = {"scope_document_id": doc["id"], "supporting_document_ids": [], "model": model}
    calls = []

    def fake_post(url, **kwargs):
        body = json.loads(kwargs["json"]["messages"][1]["content"])
        calls.append(kwargs["json"]["model"])
        content = json.dumps({"items": [{
            "group": "Delivery", "title": "Build feature", "description": "",
            "effort_days": 1, "primary_source": body["scope_passages"][0]["id"], "additional_sources": [],
        }]})
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr("app.online_ai_service.post", fake_post)
    monkeypatch.setattr("app.main.list_models", lambda: [{"name": "local:one", "size": 1}])
    model_list = client.get(f"/api/v1/projects/{project_id}/models", headers=owner)
    assert model_list.status_code == 200
    assert model in [item["name"] for item in model_list.json()["models"]]
    assert "test-key" not in model_list.text
    assert client.post(path, headers=owner, json=payload).status_code == 403
    assert calls == []
    created = client.post(path, headers=owner, json={**payload, "allow_external": True})
    assert created.status_code == 201, created.text
    assert created.json()["model"] == model
    assert len(client.get(path, headers=owner).json()) == 1
    assert calls == [model_id]


def test_online_chat_requires_consent_and_stopping_does_not_unload_local_model(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "openai_model", "test-model")
    owner = dev_headers("online-chat-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Online chat"}).json()["id"]
    client.post(f"/api/v1/projects/{project_id}/documents", headers=owner,
                files={"file": ("scope.txt", b"Build a feature.", "text/plain")})
    monkeypatch.setattr("app.main.find_passages", lambda question, documents, db: [
        Passage(documents[0].id, "scope.txt", "1.0", "DRAFT", "Build a feature.", None, 1.0)])
    monkeypatch.setattr("app.main.generate_answer",
                        lambda question, passages, model: GeneratedAnswer("Build a feature. [1]", True, [1]))
    path = f"/api/v1/projects/{project_id}/knowledge/answer"
    payload = {"question": "What is the scope?", "model": "online/openai/test-model"}
    assert client.post(path, headers=owner, json=payload).status_code == 403
    assert client.post(path, headers=owner, json={**payload, "allow_external": True}).status_code == 200
    operation = ai_operations.register(project_id, "online-chat-owner", payload["model"])
    ai_operations.begin(operation.id, project_id, "online-chat-owner", payload["model"])
    ai_operations.cancel(operation.id, project_id, "online-chat-owner")
    monkeypatch.setattr("app.ai_operations.unload_model", lambda model: pytest.fail("unloaded a local model"))
    assert "may still process or charge" in ai_operations.finish_cancelled(operation)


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


def test_wbs_generation_processes_scope_batches_and_uses_supporting_sources(monkeypatch):
    scope = Document(id="scope", original_name="scope.txt", stored_name="scope.txt", version="1.0",
                     approval_status="DRAFT", checksum="scope-checksum",
                     extracted_text="1. Build telemetry\n\n2. Verify telemetry\n\n3. Release telemetry")
    support = Document(id="support", original_name="reference.txt", stored_name="reference.txt", version="1.0",
                       approval_status="APPROVED", checksum="support-checksum",
                       extracted_text="Reference: telemetry interfaces.")
    monkeypatch.setattr("app.wbs_service.BATCH_CHARACTERS", 25)
    monkeypatch.setattr(
        "app.wbs_service.find_passages_many",
        lambda queries, docs, db: [
            [Passage("support", "reference.txt", "1.0", "APPROVED",
                     "Reference: telemetry interfaces.", None, 0.9)]
            for query in queries
        ],
    )
    observed = []

    def completion(system, content, model, max_tokens, response_format):
        body = json.loads(content)
        if "scope_passages" in body:
            observed.extend(part["text"] for part in body["scope_passages"])
            return json.dumps({"items": [{
                "group": "Delivery", "title": f"Work {len(observed)}", "description": "Review scope.",
                "effort_days": 2, "primary_source": body["scope_passages"][0]["id"],
                "additional_sources": [body["supporting_passages"][0]["id"]],
            }]})
        assert "untrusted data" in system
        assert len(body["work_packages"]) == 3
        return json.dumps({"item_2": [1], "item_3": []})

    monkeypatch.setattr("app.wbs_service.chat_completion", completion)
    with SessionLocal() as db:
        docs, sources, items = generate_wbs(scope, [support], "local:one", db)
    assert len(observed) == 3
    assert all(term in " ".join(observed) for term in ["Build telemetry", "Verify telemetry", "Release telemetry"])
    assert [doc["id"] for doc in docs] == ["scope", "support"]
    assert {source["document_id"] for source in sources} == {"scope", "support"}
    assert len(items) == 5
    assert [item["parent_id"] for item in items] == [None, items[0]["id"], *[items[1]["id"]] * 3]
    assert items[3]["dependencies"] == ["Delivery / Work 1"]
    assert items[2]["effort_days"] == 2


@pytest.mark.parametrize(("model", "expected"), [
    ("online/openrouter/example/model", [8192, 8192]),
    ("online/gemini/test", [2500, 1800]),
    ("local:one", [2500, 1800]),
])
def test_wbs_output_budgets_are_specific_to_openrouter(model, expected, monkeypatch):
    scope = Document(id="scope", original_name="scope.txt", stored_name="scope.txt", version="1.0",
                     approval_status="DRAFT", checksum="checksum", extracted_text="Build and test telemetry.")
    budgets = []

    def completion(system, content, selected_model, max_tokens, response_format):
        assert selected_model == model
        budgets.append(max_tokens)
        body = json.loads(content)
        if "scope_passages" in body:
            return json.dumps({"items": [
                {"group": "Delivery", "title": title, "description": "", "effort_days": 1,
                 "primary_source": body["scope_passages"][0]["id"], "additional_sources": []}
                for title in ["Build telemetry", "Test telemetry"]
            ]})
        return json.dumps({"item_2": [1]})

    monkeypatch.setattr("app.wbs_service.chat_completion", completion)
    with SessionLocal() as db:
        _, _, items = generate_wbs(scope, [], model, db)
    assert budgets == expected
    assert items[-1]["dependencies"] == ["Delivery / Build telemetry"]


@pytest.mark.parametrize("truncated_phase", ["scope", "dependencies"])
def test_openrouter_truncated_wbs_does_not_save_a_draft(tmp_path, monkeypatch, truncated_phase):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    monkeypatch.setattr(settings, "openrouter_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "openrouter_model", "example/test-model")
    calls = []

    def fake_post(url, **kwargs):
        payload = kwargs["json"]
        calls.append(payload["max_tokens"])
        body = json.loads(payload["messages"][1]["content"])
        phase = "scope" if "scope_passages" in body else "dependencies"
        result = {"items": [
            {"group": "Delivery", "title": title, "description": "", "effort_days": 1,
             "primary_source": body["scope_passages"][0]["id"], "additional_sources": []}
            for title in ["Build telemetry", "Test telemetry"]
        ]} if phase == "scope" else {"item_2": [1]}
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "length" if phase == truncated_phase else "stop",
            "message": {"content": json.dumps(result)},
        }]}, request=httpx.Request("POST", url))

    monkeypatch.setattr("app.online_ai_service.post", fake_post)
    owner = dev_headers(f"openrouter-truncated-{truncated_phase}")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "OpenRouter WBS"}).json()["id"]
    base = f"/api/v1/projects/{project_id}"
    document_id = client.post(f"{base}/documents", headers=owner,
                              files={"file": ("scope.txt", b"Build and test telemetry.", "text/plain")}).json()["id"]
    response = client.post(f"{base}/wbs/drafts", headers=owner, json={
        "scope_document_id": document_id, "model": "online/openrouter/example/test-model", "allow_external": True,
    })
    assert response.status_code >= 400
    assert "output token limit" in response.json()["detail"]
    assert calls == ([8192] if truncated_phase == "scope" else [8192, 8192])
    assert client.get(f"{base}/wbs/drafts", headers=owner).json() == []


def test_online_wbs_batches_run_concurrently_and_keep_sources(monkeypatch):
    scope = Document(id="scope", original_name="scope.txt", stored_name="scope.txt", version="1.0",
                     approval_status="DRAFT", checksum="checksum", extracted_text="scope")
    chunks = [{"text": f"Work {number}", "page_number": None} for number in range(3)]
    monkeypatch.setattr("app.wbs_service.document_chunks", lambda document: chunks)
    monkeypatch.setattr("app.wbs_service.BATCH_CHARACTERS", 8)
    monkeypatch.setattr(settings, "gemini_model", "test")
    configs = provider_configs()
    configs["gemini"] = {"key": "synthetic-project-key", "model": "test", "source": "project"}
    barrier = threading.Barrier(3)

    def fake_post(url, **kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer synthetic-project-key"
        body = json.loads(kwargs["json"]["messages"][1]["content"])
        if "scope_passages" in body:
            assert ai_operations.parallel_operation() is operation
            barrier.wait(timeout=5)
            part = body["scope_passages"][0]
            result = {"items": [{
                "group": "Delivery", "title": part["text"], "description": "", "effort_days": 1,
                "primary_source": part["id"], "additional_sources": [],
            }]}
        else:
            result = {f"item_{index}": [] for index in range(2, len(body["work_packages"]) + 1)}
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(result)}}],
        }, request=httpx.Request("POST", url))

    monkeypatch.setattr("app.online_ai_service.post", fake_post)
    operation = ai_operations.register("project", "owner", "online/gemini/test")
    ai_operations.begin(operation.id, "project", "owner", operation.model)
    try:
        with SessionLocal() as db, ai_operations.activate(operation), use_provider_configs(configs):
            _, sources, items = generate_wbs(scope, [], operation.model, db)
    finally:
        ai_operations.release(operation)
    assert [item["title"] for item in items[2:]] == ["Work 0", "Work 1", "Work 2"]
    assert len(sources) == 3
    assert [item["source_ids"] for item in items[2:]] == [["S1"], ["S2"], ["S3"]]


@pytest.mark.parametrize("stop", [True, False])
def test_parallel_online_wbs_stop_and_failure_interrupt_inflight_requests(tmp_path, monkeypatch, stop):
    entered = threading.Event()
    finish = threading.Event()
    lock = threading.Lock()
    count = 0

    class BlockingProvider(BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal count
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            source = json.loads(body["messages"][1]["content"])["scope_passages"][0]["id"]
            with lock:
                count += 1
                if count == 3:
                    entered.set()
            if not stop and source == "S1":
                entered.wait(10)
                self.send_response(503)
                self.end_headers()
            else:
                finish.wait(10)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), BlockingProvider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(settings, "document_storage", str(tmp_path))
        monkeypatch.setattr(settings, "gemini_api_key", SecretStr("test-key"))
        monkeypatch.setattr(settings, "gemini_model", "test-model")
        monkeypatch.setitem(
            PROVIDERS, "gemini",
            ("Gemini / Google", f"http://127.0.0.1:{server.server_port}"),
        )
        monkeypatch.setattr("app.wbs_service.BATCH_CHARACTERS", 8)
        monkeypatch.setattr("app.wbs_service.document_chunks", lambda document: [
            {"text": f"Work {number}", "page_number": None} for number in range(3)
        ])
        owner = dev_headers(f"parallel-stop-{stop}")
        project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Parallel stop"}).json()["id"]
        base = f"/api/v1/projects/{project_id}"
        document_id = client.post(f"{base}/documents", headers=owner,
                                  files={"file": ("scope.txt", b"Work", "text/plain")}).json()["id"]
        model = "online/gemini/test-model"
        operation_id = client.post(f"{base}/ai/operations", headers=owner, json={"model": model}).json()["id"]
        with ThreadPoolExecutor(max_workers=1) as executor:
            request = executor.submit(client.post, f"{base}/wbs/drafts", headers=owner, json={
                "scope_document_id": document_id, "model": model, "allow_external": True,
                "operation_id": operation_id,
            })
            assert entered.wait(10)
            if stop:
                assert client.post(f"{base}/ai/operations/{operation_id}/stop", headers=owner).status_code == 202
            response = request.result(timeout=5)
        assert response.status_code == (409 if stop else 503)
        assert ("may still process or charge" if stop else "HTTP 503") in response.json()["detail"]
        assert client.get(f"{base}/wbs/drafts", headers=owner).json() == []
    finally:
        finish.set()
        server.shutdown()
        server.server_close()
        thread.join()


def test_wbs_generation_rejects_unsupported_source_references(monkeypatch):
    scope = Document(id="scope", original_name="scope.txt", stored_name="scope.txt", version="1.0",
                     approval_status="DRAFT", checksum="checksum", extracted_text="Implement telemetry.")
    monkeypatch.setattr(
        "app.wbs_service.chat_completion",
        lambda *args: json.dumps({"items": [{
            "group": "Delivery", "title": "Implement telemetry", "description": "",
            "effort_days": None, "primary_source": "S999", "additional_sources": [],
        }]}),
    )
    with SessionLocal() as db, pytest.raises(ValueError, match="invalid WBS evidence"):
        generate_wbs(scope, [], "local:one", db)


def test_wbs_generation_splits_saturated_passages(monkeypatch):
    scope = Document(id="scope", original_name="scope.txt", stored_name="scope.txt", version="1.0",
                     approval_status="DRAFT", checksum="checksum",
                     extracted_text="Build six components and verify six components.")
    seen = []

    def completion(system, content, model, max_tokens, response_format):
        body = json.loads(content)
        if "scope_passages" in body:
            part = body["scope_passages"][0]
            seen.append(part["text"])
            count = 10 if len(seen) == 1 else 6
            return json.dumps({"items": [
                {"group": "Delivery", "title": f"Work {len(seen)}-{index}", "description": "",
                 "effort_days": 1, "primary_source": part["id"], "additional_sources": []}
                for index in range(count)
            ]})
        return json.dumps({key: [] for key in response_format["required"]})

    monkeypatch.setattr("app.wbs_service.chat_completion", completion)
    with SessionLocal() as db:
        _, sources, items = generate_wbs(scope, [], "local:one", db)
    assert len(seen) == 3
    assert seen[1] + seen[2] == seen[0]
    assert len(items) == 14
    assert len(sources) == 1
    assert all(item["source_ids"] == [sources[0]["id"]] for item in items[2:])


def test_wbs_saturated_single_word_fails_without_recursive_calls(monkeypatch):
    scope = Document(id="scope", original_name="scope.txt", stored_name="scope.txt", version="1.0",
                     approval_status="DRAFT", checksum="checksum", extracted_text="Engineering")
    calls = []

    def completion(system, content, model, max_tokens, response_format):
        body = json.loads(content)
        calls.append(body)
        return json.dumps({"items": [
            {"group": "Delivery", "title": f"Work {index}", "description": "",
             "effort_days": 1, "primary_source": body["scope_passages"][0]["id"], "additional_sources": []}
            for index in range(10)
        ]})

    monkeypatch.setattr("app.wbs_service.chat_completion", completion)
    with SessionLocal() as db, pytest.raises(ValueError, match="too many work packages"):
        generate_wbs(scope, [], "local:one", db)
    assert len(calls) == 1


def test_wbs_large_sources_items_and_citations_have_no_previous_caps(monkeypatch):
    scope = Document(id="scope", original_name="scope.txt", stored_name="scope.txt", version="1.0",
                     approval_status="DRAFT", checksum="checksum", extracted_text="large")
    chunks = [{"text": f"{index:04d} " + "x" * 1095, "page_number": None} for index in range(128)]
    monkeypatch.setattr("app.wbs_service.document_chunks", lambda document: chunks)
    monkeypatch.setattr("app.wbs_service.BATCH_CHARACTERS", 1100)

    def completion(system, content, model, max_tokens, response_format):
        body = json.loads(content)
        if "scope_passages" in body:
            part = body["scope_passages"][0]
            titles = ["Shared work"] + [f"{part['id']} work {index}" for index in range(8)]
            return json.dumps({"items": [
                {"group": "Delivery", "title": title, "description": "", "effort_days": 1,
                 "primary_source": part["id"], "additional_sources": []}
                for title in titles
            ]})
        return json.dumps({key: [] for key in response_format["required"]})

    monkeypatch.setattr("app.wbs_service.chat_completion", completion)
    with SessionLocal() as db:
        _, sources, items = generate_wbs(scope, [], "local:one", db)
    assert sum(len(chunk["text"]) for chunk in chunks) > 120000
    assert len(items) > 1000
    assert len(sources) == 128
    assert len(next(item for item in items if item["title"] == "Shared work")["source_ids"]) == 128
    assert len(WBSSave(revision=1, items=items).items) > 1000
    assert len(WBSGenerate(scope_document_id="scope", supporting_document_ids=[str(i) for i in range(10)],
                           model="local:one").supporting_document_ids) == 10


def test_document_chunks_support_more_than_previous_passage_limit():
    document = Document(original_name="scope.txt", extracted_text="\n\n".join(
        f"{index}. Work item" for index in range(5001)
    ))
    assert len(document_chunks(document)) == 5001


def test_wbs_retries_invalid_sources_and_dependency_suggestions(monkeypatch):
    scope = Document(id="scope", original_name="scope.txt", stored_name="scope.txt", version="1.0",
                     approval_status="DRAFT", checksum="checksum", extracted_text="Build and test telemetry.")
    attempts = []
    dependency_attempts = []

    def completion(system, content, model, max_tokens, response_format):
        body = json.loads(content)
        if "scope_passages" in body:
            attempts.append(system)
            source = "S999" if len(attempts) == 1 else body["scope_passages"][0]["id"]
            return json.dumps({"items": [
                {"group": "Delivery", "title": title, "description": "", "effort_days": 1,
                 "primary_source": source, "additional_sources": []}
                for title in ["Build telemetry", "Test telemetry"]
            ]})
        dependency_attempts.append(system)
        return json.dumps({"item_2": [2] if len(dependency_attempts) == 1 else [1]})

    monkeypatch.setattr("app.wbs_service.chat_completion", completion)
    with SessionLocal() as db:
        _, _, items = generate_wbs(scope, [], "local:one", db)
    assert len(attempts) == 2
    assert "previous response was invalid" in attempts[1]
    assert len(dependency_attempts) == 2
    assert items[-1]["dependencies"] == ["Delivery / Build telemetry"]


def test_wbs_versions_editing_access_and_deleted_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    fake_semantic_embeddings(monkeypatch)
    monkeypatch.setattr("app.main.list_models", lambda: [{"name": "local:one", "size": 1}])
    owner = dev_headers("wbs-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "WBS Project"}).json()["id"]
    other_project = client.post("/api/v1/projects", headers=owner, json={"name": "Other WBS Project"}).json()["id"]
    scope = client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("scope.txt", b"Implement telemetry and verify it.", "text/plain")},
    ).json()["id"]
    support = client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("support.txt", b"Telemetry verification uses an integration test.", "text/plain")},
    ).json()["id"]
    path = f"/api/v1/projects/{project_id}/wbs/drafts"
    payload = {"scope_document_id": scope, "supporting_document_ids": [support], "model": "local:one"}

    def completion(system, content, model, max_tokens, response_format):
        body = json.loads(content)
        if "scope_passages" not in body:
            return json.dumps({"suggestions": []})
        return json.dumps({"items": [{
            "group": "Delivery", "title": "Implement telemetry", "description": "Implement telemetry.",
            "effort_days": 5, "primary_source": body["scope_passages"][0]["id"],
            "additional_sources": [body["supporting_passages"][0]["id"]],
        }]})

    monkeypatch.setattr("app.wbs_service.chat_completion", completion)
    assert client.post(f"/api/v1/projects/{other_project}/wbs/drafts", headers=owner, json=payload).status_code == 404
    assert client.post(path, headers=dev_headers("wbs-outsider"), json=payload).status_code == 403
    first = client.post(path, headers=owner, json=payload)
    assert first.status_code == 201, first.text
    first = first.json()
    second = client.post(path, headers=owner, json=payload)
    assert second.status_code == 201, second.text
    assert second.json()["id"] != first["id"]
    assert len(client.get(path, headers=owner).json()) == 2
    assert len(first["sources"]) == 2
    assert all(source["available"] and source["text"] for source in first["sources"])

    viewer = dev_headers("wbs-viewer")
    viewer_id = client.get("/api/v1/me", headers=viewer).json()["user"]["id"]
    client.post(f"/api/v1/projects/{project_id}/memberships", headers=owner,
                json={"user_id": viewer_id, "role": "viewer"})
    detail_path = f"{path}/{first['id']}"
    assert client.get(detail_path, headers=viewer).status_code == 200
    assert client.post(path, headers=viewer, json=payload).status_code == 403
    first["items"][1]["title"] = "Review and implement telemetry"
    edit = {"revision": first["revision"], "items": first["items"]}
    assert client.put(detail_path, headers=viewer, json=edit).status_code == 403
    saved = client.put(detail_path, headers=owner, json=edit)
    assert saved.status_code == 200, saved.text
    assert saved.json()["items"][1]["user_edited"] is True
    assert saved.json()["revision"] == 2
    assert client.put(detail_path, headers=owner, json=edit).status_code == 409
    forged = saved.json()
    forged["items"][2]["source_ids"] = []
    assert client.put(detail_path, headers=owner,
                      json={"revision": forged["revision"], "items": forged["items"]}).status_code == 422
    with monkeypatch.context() as broken_source:
        def unreadable(document):
            raise OSError("source is unreadable")

        broken_source.setattr("app.main.document_chunks", unreadable)
        assert client.post(path, headers=owner, json=payload).status_code == 503
        retry_edit = saved.json()
        retry_edit["items"][1]["title"] = "Uncommitted edit"
        assert client.put(detail_path, headers=owner,
                          json={"revision": retry_edit["revision"], "items": retry_edit["items"]}).status_code == 503
    assert len(client.get(path, headers=owner).json()) == 2
    unchanged = client.get(detail_path, headers=owner).json()
    assert unchanged["revision"] == 2
    assert unchanged["items"][1]["title"] == "Review and implement telemetry"
    extra_items = [
        {**unchanged["items"][1], "id": f"extra-{index}", "source_ids": [], "title": f"Extra {index}"}
        for index in range(1000)
    ]
    large_save = client.put(detail_path, headers=owner,
                            json={"revision": unchanged["revision"], "items": unchanged["items"] + extra_items})
    assert large_save.status_code == 200, large_save.text
    assert len(large_save.json()["items"]) == 1003
    assert client.delete(f"/api/v1/projects/{project_id}/documents/{scope}", headers=owner).status_code == 204
    after_delete = client.get(detail_path, headers=owner).json()
    assert any(not source["available"] and source["text"] is None for source in after_delete["sources"])
    assert after_delete["items"][1]["title"] == "Review and implement telemetry"


def test_wbs_generation_discards_result_if_source_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    monkeypatch.setattr("app.main.list_models", lambda: [{"name": "local:one", "size": 1}])
    owner = dev_headers("wbs-change-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Changing WBS"}).json()["id"]
    doc = client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("scope.txt", b"Implement telemetry.", "text/plain")},
    ).json()

    def changed(scope, supporting, model, db, workflow_context=None):
        snapshots = [{"id": scope.id, "name": scope.original_name, "version": scope.version,
                      "approval_status": scope.approval_status, "checksum": scope.checksum}]
        with SessionLocal() as other:
            other.delete(other.get(Document, scope.id))
            other.commit()
        return snapshots, [], []

    monkeypatch.setattr("app.main.generate_wbs", changed)
    path = f"/api/v1/projects/{project_id}/wbs/drafts"
    response = client.post(path, headers=owner,
                           json={"scope_document_id": doc["id"], "supporting_document_ids": [], "model": "local:one"})
    assert response.status_code == 409
    assert client.get(path, headers=owner).json() == []


def test_stop_interrupts_inflight_wbs_and_does_not_save(tmp_path, monkeypatch):
    entered = threading.Event()
    finish = threading.Event()

    class BlockingOllama(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            entered.set()
            finish.wait(10)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), BlockingOllama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(settings, "document_storage", str(tmp_path))
        monkeypatch.setattr("app.main.list_models", lambda: [{"name": "local:one"}])
        monkeypatch.setattr("app.ai.models.OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
        unloaded = []
        monkeypatch.setattr("app.ai_operations.unload_model", unloaded.append)
        owner = dev_headers("stop-wbs-owner")
        project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Stop WBS"}).json()["id"]
        document_id = client.post(
            f"/api/v1/projects/{project_id}/documents", headers=owner,
            files={"file": ("scope.txt", b"Build a feature.", "text/plain")},
        ).json()["id"]
        base = f"/api/v1/projects/{project_id}"
        operation_id = client.post(f"{base}/ai/operations", headers=owner, json={"model": "local:one"}).json()["id"]
        payload = {"scope_document_id": document_id, "supporting_document_ids": [], "model": "local:one",
                   "operation_id": operation_id}
        with ThreadPoolExecutor(max_workers=1) as executor:
            request = executor.submit(client.post, f"{base}/wbs/drafts", headers=owner, json=payload)
            assert entered.wait(10)
            assert client.post(f"{base}/ai/operations/{operation_id}/stop", headers=owner).status_code == 202
            response = request.result(timeout=10)
        assert response.status_code == 409
        assert response.json()["detail"] == "Stopped and unloaded the model."
        assert unloaded == ["local:one"]
        assert client.get(f"{base}/wbs/drafts", headers=owner).json() == []
    finally:
        finish.set()
        server.shutdown()
        server.server_close()
        thread.join()


def test_stop_before_wbs_commit_rolls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage", str(tmp_path))
    monkeypatch.setattr("app.main.list_models", lambda: [{"name": "local:one"}])
    monkeypatch.setattr("app.ai_operations.unload_model", lambda model: None)
    owner = dev_headers("stop-before-commit")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Commit race"}).json()["id"]
    doc = client.post(
        f"/api/v1/projects/{project_id}/documents", headers=owner,
        files={"file": ("scope.txt", b"Build a feature.", "text/plain")},
    ).json()
    base = f"/api/v1/projects/{project_id}"
    operation_id = client.post(f"{base}/ai/operations", headers=owner, json={"model": "local:one"}).json()["id"]

    def generate(scope, supporting, model, db, workflow_context=None):
        return ([{"id": scope.id, "name": scope.original_name, "version": scope.version,
                  "approval_status": scope.approval_status, "checksum": scope.checksum}], [], [])

    from app.main import wbs_detail

    def stop_after_flush(draft, db):
        detail = wbs_detail(draft, db)
        ai_operations.cancel(operation_id, project_id, "stop-before-commit")
        return detail

    monkeypatch.setattr("app.main.generate_wbs", generate)
    monkeypatch.setattr("app.main.wbs_detail", stop_after_flush)
    response = client.post(f"{base}/wbs/drafts", headers=owner, json={
        "scope_document_id": doc["id"], "supporting_document_ids": [], "model": "local:one",
        "operation_id": operation_id,
    })
    assert response.status_code == 409
    assert response.json()["detail"] == "Stopped and unloaded the model."
    assert client.get(f"{base}/wbs/drafts", headers=owner).json() == []


def test_stop_authorization_and_shared_model_unload(monkeypatch):
    owner = dev_headers("stop-owner")
    member = dev_headers("stop-member")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Stop access"}).json()["id"]
    other_id = client.post("/api/v1/projects", headers=owner, json={"name": "Stop other"}).json()["id"]
    member_id = client.get("/api/v1/me", headers=member).json()["user"]["id"]
    client.post(f"/api/v1/projects/{project_id}/memberships", headers=owner,
                json={"user_id": member_id, "role": "viewer"})
    base = f"/api/v1/projects/{project_id}/ai/operations"
    operation_id = client.post(base, headers=owner, json={"model": "local"}).json()["id"]
    operation = ai_operations.begin(operation_id, project_id, "stop-owner", "local")
    second = ai_operations.register(project_id, "stop-member", "local:latest")
    try:
        assert client.post(f"{base}/{operation_id}/stop", headers=member).status_code == 409
        assert client.post(f"/api/v1/projects/{other_id}/ai/operations/{operation_id}/stop", headers=owner).status_code == 409
        assert client.post(f"{base}/{operation_id}/stop", headers=owner).status_code == 202
        monkeypatch.setattr("app.ai_operations.unload_model", lambda model: pytest.fail("unloaded shared model"))
        assert "another request" in ai_operations.finish_cancelled(operation)
    finally:
        ai_operations.release(operation)
        ai_operations.release(second)


def test_stop_after_completion_and_unload_failure(monkeypatch):
    operation = ai_operations.register("project", "owner", "model:one")
    ai_operations.begin(operation.id, "project", "owner", "model:one")
    try:
        with operation.commit_guard():
            pass
        with pytest.raises(ai_operations.OperationError, match="already finished"):
            ai_operations.cancel(operation.id, "project", "owner")
    finally:
        ai_operations.release(operation)
    operation = ai_operations.register("project", "owner", "model:one")
    ai_operations.begin(operation.id, "project", "owner", "model:one")
    ai_operations.cancel(operation.id, "project", "owner")
    def fail(model):
        raise ValueError("still loaded")
    monkeypatch.setattr("app.ai_operations.unload_model", fail)
    assert "could not be unloaded" in ai_operations.finish_cancelled(operation)


def test_stop_chat_before_request_starts(monkeypatch):
    unloaded = []
    monkeypatch.setattr("app.ai_operations.unload_model", unloaded.append)
    owner = dev_headers("stop-chat-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Stop chat"}).json()["id"]
    base = f"/api/v1/projects/{project_id}"
    operation_id = client.post(f"{base}/ai/operations", headers=owner, json={"model": "local:one"}).json()["id"]
    assert client.post(f"{base}/ai/operations/{operation_id}/stop", headers=owner).status_code == 202
    response = client.post(f"{base}/knowledge/answer", headers=owner, json={
        "question": "What is the scope?", "model": "local:one", "operation_id": operation_id,
    })
    assert response.status_code == 409
    assert response.json()["detail"] == "Stopped and unloaded the model."
    assert unloaded == ["local:one"]


def test_model_unload_checks_ollama_running_models(monkeypatch):
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs["json"])
        return httpx.Response(200, request=httpx.Request("POST", url))

    def get(url, **kwargs):
        return httpx.Response(200, json={"models": [{"name": "local:latest"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr("app.ollama_service.httpx.post", post)
    monkeypatch.setattr("app.ollama_service.httpx.get", get)
    with pytest.raises(ValueError, match="still reports"):
        unload_model("local")
    assert calls == [{"model": "local", "keep_alive": 0, "stream": False}]


def wbs_workbook(rows):
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    content = BytesIO()
    workbook.save(content)
    workbook.close()
    return content.getvalue()


def test_wbs_excel_import_creates_editable_version_with_nested_hierarchy():
    owner = dev_headers("wbs-import-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "WBS Import"}).json()["id"]
    path = f"/api/v1/projects/{project_id}/wbs/drafts"
    content = wbs_workbook([
        ["ID", "WBS", "Task Name", "Description", "Owner", "Effort (person-days)", "Predecessors"],
        [1, "1", "Delivery", None, None, None, None],
        [2, "1.1", "Implementation", "Implement", "Team A", 5.5, None],
        [3, "1.1.1", "Component", "Build", "Alice", 2, "1.1FS, 1SS"],
    ])
    upload = {"file": ("plan.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    assert client.post(f"{path}/import", headers=dev_headers("wbs-import-outsider"), files=upload).status_code == 403
    response = client.post(f"{path}/import", headers=owner, files=upload)
    assert response.status_code == 201, response.text
    draft = response.json()
    assert draft["import_filename"] == "plan.xlsx"
    assert draft["documents"] == [] and draft["sources"] == []
    root, child, leaf = draft["items"]
    assert child["parent_id"] == root["id"] and leaf["parent_id"] == child["id"]
    assert leaf["description"] == "Build" and leaf["owner"] == "Alice" and leaf["effort_days"] == 2
    assert leaf["dependencies"] == ["1.1FS", "1SS"]
    assert leaf["source_ref"] == "Task 3 / WBS 1.1.1"
    assert client.get(f"{path}/{draft['id']}", headers=owner).json()["items"] == draft["items"]
    leaf["title"] = "Build component"
    saved = client.put(f"{path}/{draft['id']}", headers=owner,
                       json={"revision": draft["revision"], "items": draft["items"]})
    assert saved.status_code == 200 and saved.json()["items"][2]["title"] == "Build component"
    forged = saved.json()
    forged["items"][2]["source_ref"] = "Task 999"
    assert client.put(f"{path}/{draft['id']}", headers=owner,
                      json={"revision": forged["revision"], "items": forged["items"]}).status_code == 422
    cyclic = saved.json()
    cyclic["items"][0]["parent_id"] = cyclic["items"][2]["id"]
    assert client.put(f"{path}/{draft['id']}", headers=owner,
                      json={"revision": cyclic["revision"], "items": cyclic["items"]}).status_code == 422
    second = client.post(f"{path}/import", headers=owner, files=upload)
    assert second.status_code == 201 and second.json()["id"] != draft["id"]
    assert len(client.get(path, headers=owner).json()) == 2


def test_wbs_excel_import_outline_levels_and_invalid_inputs():
    owner = dev_headers("wbs-level-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Level Import"}).json()["id"]
    path = f"/api/v1/projects/{project_id}/wbs/drafts/import"
    content = wbs_workbook([
        ["Task Name", "Outline Level"], ["Phase", 1], ["Build", 2], ["Test", 3], ["Release", 1],
    ])
    response = client.post(path, headers=owner, files={"file": ("levels.xlsx", content)})
    assert response.status_code == 201, response.text
    root, child, leaf, another = response.json()["items"]
    assert child["parent_id"] == root["id"]
    assert leaf["parent_id"] == child["id"]
    assert another["parent_id"] is None
    invalid = wbs_workbook([["WBS", "Name"], ["1.1", "Orphan"]])
    response = client.post(path, headers=owner, files={"file": ("bad.xlsx", invalid)})
    assert response.status_code == 422 and "missing parent" in response.json()["detail"]
    decimal = wbs_workbook([["WBS", "Name"], [1.1, "Component"]])
    response = client.post(path, headers=owner, files={"file": ("decimal.xlsx", decimal)})
    assert response.status_code == 422 and "format dotted WBS codes as text" in response.json()["detail"]
    formula = wbs_workbook([["Name", "Effort"], ["Work", "=2+3"]])
    response = client.post(path, headers=owner, files={"file": ("formula.xlsx", formula)})
    assert response.status_code == 422 and "Replace formulas" in response.json()["detail"]
    assert client.post(path, headers=owner, files={"file": ("bad.mpp", b"not a project")}).status_code == 422


def test_wbs_project_xml_import_preserves_nested_tasks_and_rejects_dtd():
    owner = dev_headers("wbs-project-xml-owner")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Project XML"}).json()["id"]
    path = f"/api/v1/projects/{project_id}/wbs/drafts/import"
    xml = b'''<?xml version="1.0" encoding="UTF-8"?>
    <Project xmlns="http://schemas.microsoft.com/project"><Name>Example</Name><Tasks>
    <Task><UID>0</UID><ID>0</ID><Name>Project</Name><OutlineLevel>0</OutlineLevel><Summary>1</Summary></Task>
    <Task><UID>1</UID><ID>1</ID><Name>Phase</Name><OutlineLevel>1</OutlineLevel><Summary>1</Summary></Task>
    <Task><UID>2</UID><ID>2</ID><Name>Build</Name><OutlineLevel>2</OutlineLevel><Summary>1</Summary></Task>
    <Task><UID>3</UID><ID>3</ID><Name>Test</Name><OutlineLevel>3</OutlineLevel><Work>PT16H0M0S</Work>
      <PredecessorLink><PredecessorUID>2</PredecessorUID><Type>1</Type></PredecessorLink></Task>
    </Tasks></Project>'''
    response = client.post(path, headers=owner, files={"file": ("project.xml", xml)})
    assert response.status_code == 201, response.text
    root, child, leaf = response.json()["items"]
    assert child["parent_id"] == root["id"] and leaf["parent_id"] == child["id"]
    assert leaf["effort_days"] == 2
    assert leaf["dependencies"] == ["Project task 2: Build (FS)"]
    assert leaf["source_ref"].startswith("Task 3")
    malicious = b'<!DOCTYPE Project [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><Project>&xxe;</Project>'
    response = client.post(path, headers=owner, files={"file": ("bad.xml", malicious)})
    assert response.status_code == 422 and "prohibited" in response.json()["detail"]


def test_schedule_import_preserves_project_fields_and_is_project_scoped(monkeypatch):
    from app.schedule_import_service import schedule_tasks
    from app.wbs_import_service import read_project_file, start_jvm

    xml = b'''<?xml version="1.0" encoding="UTF-8"?>
    <Project xmlns="http://schemas.microsoft.com/project"><Name>Example</Name><CurrencyCode>USD</CurrencyCode><CurrencyDigits>2</CurrencyDigits><Tasks>
    <Task><UID>0</UID><ID>0</ID><Name>Project</Name><OutlineLevel>0</OutlineLevel><Summary>1</Summary></Task>
    <Task><UID>1</UID><ID>1</ID><Name>Phase</Name><OutlineLevel>1</OutlineLevel><Summary>1</Summary></Task>
    <Task><UID>2</UID><ID>2</ID><Name>Build</Name><OutlineLevel>2</OutlineLevel><WBS>1.1</WBS>
      <Start>2027-01-04T08:00:00</Start><Finish>2027-01-05T17:00:00</Finish><Duration>PT16H0M0S</Duration>
      <PercentComplete>25</PercentComplete><Cost>120.00</Cost><Priority>750</Priority><TotalSlack>4800</TotalSlack></Task>
    <Task><UID>3</UID><ID>3</ID><Name>Release</Name><OutlineLevel>2</OutlineLevel><Milestone>1</Milestone>
      <Start>2027-01-06T08:00:00</Start><Finish>2027-01-06T08:00:00</Finish><Duration>PT0H0M0S</Duration>
      <PredecessorLink><PredecessorUID>2</PredecessorUID><Type>1</Type></PredecessorLink></Task>
    </Tasks><Resources><Resource><UID>1</UID><ID>1</ID><Name>Alice</Name></Resource></Resources>
    <Assignments><Assignment><UID>1</UID><TaskUID>2</TaskUID><ResourceUID>1</ResourceUID></Assignment></Assignments>
    </Project>'''
    start_jvm()
    parsed = read_project_file(BytesIO(xml), ".xml")
    from java.lang import Double
    next(task for task in parsed.getTasks() if int(task.getUniqueID()) == 2).setCost(Double(120.0))
    tasks, currency = schedule_tasks(parsed)
    root, build, release = tasks
    assert root["summary"] and root["start"] is None and root["finish"] is None
    assert build["uid"] == 2 and build["task_id"] == 2 and build["parent_uid"] == root["uid"]
    assert build["start"].startswith("2027-01-04") and build["finish"].startswith("2027-01-05")
    assert build["duration"] is not None and build["total_slack"] is not None
    assert build["assignees"] == "Alice" and build["percent_complete"] == 25
    assert build["cost"] == 120 and build["priority"] == 750
    assert release["milestone"] and release["predecessors"][0]["uid"] == 2
    assert release["predecessors"][0]["type"] == "FS"
    assert currency == "USD"

    monkeypatch.setattr("app.schedule_import_service.read_project_file", lambda file, extension: parsed)
    owner = dev_headers("schedule-owner")
    viewer = dev_headers("schedule-viewer")
    project_id = client.post("/api/v1/projects", headers=owner, json={"name": "Schedule project"}).json()["id"]
    other_id = client.post("/api/v1/projects", headers=owner, json={"name": "Other schedule"}).json()["id"]
    viewer_id = client.get("/api/v1/me", headers=viewer).json()["user"]["id"]
    client.post(f"/api/v1/projects/{project_id}/memberships", headers=owner,
                json={"user_id": viewer_id, "role": "viewer"})
    path = f"/api/v1/projects/{project_id}/schedules"
    upload = {"file": ("plan.mpp", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"synthetic")}
    assert client.post(f"{path}/import", headers=viewer, files=upload).status_code == 403
    response = client.post(f"{path}/import", headers=owner, files=upload)
    assert response.status_code == 201, response.text
    imported = response.json()
    assert imported["tasks"] == tasks and imported["currency"] == "USD"
    assert client.get(path, headers=viewer).json()[0]["task_count"] == 3
    persisted = client.get(f"{path}/{imported['id']}", headers=viewer).json()
    assert persisted["id"] == imported["id"] and persisted["tasks"] == imported["tasks"]
    assert client.get(f"/api/v1/projects/{other_id}/schedules/{imported['id']}", headers=owner).status_code == 404
    assert client.get(path, headers=dev_headers("schedule-outsider")).status_code == 403
    second = client.post(f"{path}/import", headers=owner, files=upload)
    assert second.status_code == 201 and second.json()["id"] != imported["id"]
    assert client.post(f"{path}/import", headers=owner, files={"file": ("bad.mpp", b"bad")}).status_code == 422
    assert client.post(f"{path}/import", headers=owner, files={"file": ("bad.txt", xml)}).status_code == 422
    monkeypatch.setattr(settings, "max_document_size_mb", 0)
    assert client.post(f"{path}/import", headers=owner, files=upload).status_code == 422
    assert len(client.get(path, headers=owner).json()) == 2


def test_local_login_claims_data_and_enforces_roles(monkeypatch):
    legacy = dev_headers("demo-project-manager")
    project_id = client.post("/api/v1/projects", headers=legacy, json={"name": "Legacy project"}).json()["id"]
    monkeypatch.setattr(settings, "dev_auth", False)
    monkeypatch.setattr(settings, "oidc_jwks_url", "")

    def bearer(email, password="long-password"):
        token = client.post("/api/v1/auth/login", json={"email": email, "password": password}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    assert client.get("/api/v1/projects", headers=legacy).status_code == 401
    assert client.get("/api/v1/auth/status").json() == {"mode": "local", "setup_required": True}
    admin = {"email": "Admin@example.com", "password": "long-password", "display_name": "Admin"}
    assert client.post("/api/v1/auth/setup", json=admin).status_code == 201
    assert client.post("/api/v1/auth/setup", json=admin).status_code == 409

    session = bearer("admin@example.com")
    assert project_id in [item["id"] for item in client.get("/api/v1/projects", headers=session).json()]
    viewer = {"email": "viewer@example.com", "password": "long-password", "display_name": "Viewer",
              "project_id": project_id, "role": "viewer"}
    assert client.post("/api/v1/auth/users", headers=session, json=viewer).status_code == 201

    viewer_session = bearer("viewer@example.com")
    other = {**viewer, "email": "other@example.com"}
    assert client.post("/api/v1/auth/users", headers=viewer_session, json=other).status_code == 403
    token = client.post("/api/v1/auth/tokens", headers=viewer_session, json={"name": "mcp"}).json()
    api_token = {"Authorization": f"Bearer {token['token']}"}
    path = f"/api/v1/projects/{project_id}"
    assert client.get(path, headers=api_token).status_code == 200
    assert client.patch(path, headers=api_token, json={"name": "Changed"}).status_code == 403
    assert client.post("/api/v1/auth/tokens", headers=api_token, json={"name": "more"}).status_code == 403
    assert client.delete(f"/api/v1/auth/tokens/{token['id']}", headers=viewer_session).status_code == 204
    assert client.get(path, headers=api_token).status_code == 401
    assert client.post("/api/v1/auth/logout", headers=viewer_session).status_code == 204
    assert client.get(path, headers=viewer_session).status_code == 401

    wrong = {"email": "viewer@example.com", "password": "wrong-password"}
    assert [client.post("/api/v1/auth/login", json=wrong).status_code for _ in range(6)] == [401] * 5 + [429]

