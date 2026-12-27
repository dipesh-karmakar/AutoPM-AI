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

from app.config import settings
from app.database import Base, SessionLocal, engine, get_db
from app.main import app
from app.models import Document, DocumentSemanticIndex
from app.knowledge_service import (
    GeneratedAnswer, Passage, answer_sources, cited_passages, document_chunks, embed_texts, find_passages,
    generate_answer, split_long_section, standalone_question,
)
from app.ollama_service import embedding_model_digest, import_model, list_models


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


def test_local_model_request_does_not_use_environment_proxies(monkeypatch):
    passages = [Passage("1", "scope.pdf", "1", "DRAFT", "eCall supports emergency calls.", 3, 0.9)]

    def fake_post(url, **kwargs):
        assert url == "http://ollama:11434/api/chat"
        assert kwargs["trust_env"] is False
        assert "eCall supports emergency calls." in kwargs["json"]["messages"][1]["content"]
        assert "PDF page 3" in kwargs["json"]["messages"][1]["content"]
        assert "Internet search is not available" in kwargs["json"]["messages"][0]["content"]
        assert "conversation" not in kwargs["json"]["messages"][1]["content"]
        assert kwargs["json"]["format"]["properties"]["answerable"]["type"] == "boolean"
        assert kwargs["json"]["think"] is False
        assert kwargs["timeout"].read == 600
        assert kwargs["timeout"].connect == 10
        content = json.dumps({"answerable": True, "answer": "Emergency calls. [1]", "citations": [1]})
        return httpx.Response(200, json={"message": {"content": content}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr("app.knowledge_service.httpx.post", fake_post)
    assert generate_answer("eCall", passages) == GeneratedAnswer("Emergency calls. [1]", True, [1])


def test_followup_model_request_disables_thinking(monkeypatch):
    def fake_post(url, **kwargs):
        assert kwargs["json"]["model"] == "qwen3:8b"
        assert kwargs["json"]["think"] is False
        return httpx.Response(200, json={"message": {"content": "What triggers eCall?"}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr("app.knowledge_service.httpx.post", fake_post)
    history = [{"question": "What is eCall?", "answer": "An emergency call system."}]
    assert standalone_question("What triggers it?", history, "qwen3:8b") == "What triggers eCall?"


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

