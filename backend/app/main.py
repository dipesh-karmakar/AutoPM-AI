# @file      main.py
# @brief     Runs the AutoPM-AI backend API and simple dashboard endpoints.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

import logging
import os
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pypdf.errors import PdfReadError
from sqlalchemy.orm import Session

from app.access import ensure_user, require_project_role
from app.auth import Identity, get_identity
from app.config import settings
from app.database import Base, engine, get_db
from app.document_service import delete_document_file, extract_document_text, save_document
from app.knowledge_service import answer_sources, find_passages, generate_answer, standalone_question
from app.models import AuditEvent, Document, DocumentSemanticIndex, Membership, Organization, Project, User
from app.ollama_service import import_model, list_models
from app.schemas import (
    AuditOut,
    MembershipCreate,
    MembershipOut,
    OrganizationCreate,
    OrganizationOut,
    DocumentOut,
    KnowledgeAnswer,
    KnowledgeQuestion,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="AutoPM AI", version="0.1.0", lifespan=lifespan)
logger = logging.getLogger(__name__)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


@app.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(__import__("sqlalchemy").text("SELECT 1"))
    return {"status": "ok", "database": "ok"}


def audit(
    db: Session,
    identity: Identity,
    request: Request,
    action: str,
    target: str,
    outcome: str,
    organization_id: str | None = None,
    project_id: str | None = None,
    details: str | None = None,
):
    db.add(
        AuditEvent(
            organization_id=organization_id,
            project_id=project_id,
            actor_subject=identity.subject,
            action=action,
            target=target,
            outcome=outcome,
            request_id=getattr(request.state, "request_id", None),
            details=details,
        )
    )
    db.commit()


@app.post("/api/v1/organizations", response_model=OrganizationOut)
def create_organization(
    payload: OrganizationCreate,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    if not settings.dev_auth:
        raise HTTPException(status_code=403, detail="Organization provisioning requires an administrator")
    if db.query(Organization).filter(Organization.name == payload.name).first():
        raise HTTPException(status_code=409, detail="Organization already exists")
    organization = Organization(name=payload.name)
    db.add(organization)
    db.commit()
    db.refresh(organization)
    audit(db, identity, request, "organization.create", organization.id, "success", organization_id=organization.id)
    return organization


@app.get("/api/v1/me")
def me(
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    organization, user = ensure_user(db, identity)
    memberships = db.query(Membership).filter(Membership.user_id == user.id).all()
    return {
        "organization": OrganizationOut.model_validate(organization),
        "user": {
            "id": user.id,
            "identity_subject": user.identity_subject,
            "display_name": user.display_name,
            "email": user.email,
        },
        "projects": [
            {
                "id": membership.project_id,
                "role": membership.role,
            }
            for membership in memberships
        ],
    }


@app.get("/api/v1/projects", response_model=list[ProjectOut])
def list_projects(
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    organization, user = ensure_user(db, identity)
    project_ids = [
        membership.project_id
        for membership in db.query(Membership).filter(Membership.user_id == user.id).all()
    ]
    if not project_ids:
        return []
    return (
        db.query(Project)
        .filter(Project.organization_id == organization.id, Project.id.in_(project_ids))
        .order_by(Project.updated_at.desc())
        .all()
    )


@app.post("/api/v1/projects", response_model=ProjectOut)
def create_project(
    payload: ProjectCreate,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    organization, user = ensure_user(db, identity)
    project = Project(organization_id=organization.id, **payload.model_dump())
    db.add(project)
    db.flush()
    db.add(Membership(user_id=user.id, project_id=project.id, role="admin"))
    db.commit()
    db.refresh(project)
    audit(db, identity, request, "project.create", project.id, "success", organization.id, project.id)
    return project


@app.get("/api/v1/projects/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    _, _ = require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@app.patch("/api/v1/projects/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    _, _ = require_project_role(project_id, {"manager", "admin"}, db, identity)
    project = db.get(Project, project_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, field, value)
    db.commit()
    db.refresh(project)
    audit(db, identity, request, "project.update", project.id, "success", project.organization_id, project.id)
    return project


@app.post("/api/v1/projects/{project_id}/memberships", response_model=MembershipOut)
def add_membership(
    project_id: str,
    payload: MembershipCreate,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    _, _ = require_project_role(project_id, {"admin"}, db, identity)
    project = db.get(Project, project_id)
    user = db.get(User, payload.user_id)
    if project is None or user is None:
        raise HTTPException(status_code=404, detail="Project or user not found")
    if user.organization_id != project.organization_id:
        raise HTTPException(status_code=403, detail="User belongs to another organization")
    membership = (
        db.query(Membership)
        .filter(Membership.project_id == project_id, Membership.user_id == payload.user_id)
        .first()
    )
    if membership:
        membership.role = payload.role
    else:
        membership = Membership(project_id=project_id, user_id=payload.user_id, role=payload.role)
        db.add(membership)
    db.commit()
    db.refresh(membership)
    audit(db, identity, request, "membership.update", membership.id, "success", project.organization_id, project.id)
    return membership


@app.get("/api/v1/projects/{project_id}/audit", response_model=list[AuditOut])
def project_audit(
    project_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    _, _ = require_project_role(project_id, {"manager", "admin"}, db, identity)
    return (
        db.query(AuditEvent)
        .filter(AuditEvent.project_id == project_id)
        .order_by(AuditEvent.created_at.desc())
        .limit(200)
        .all()
    )


@app.post("/api/v1/projects/{project_id}/documents", response_model=DocumentOut)
def upload_document(
    project_id: str,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    organization, _ = ensure_user(db, identity)
    require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    stored_name, mime_type, size_bytes, checksum = save_document(file)
    document = Document(
        organization_id=organization.id,
        project_id=project_id,
        original_name=os.path.basename(file.filename or "document"),
        stored_name=stored_name,
        mime_type=mime_type,
        size_bytes=size_bytes,
        checksum=checksum,
        status="EXTRACTING",
    )
    db.add(document)
    db.commit()
    db.refresh(document)

    try:
        document.extracted_text = extract_document_text(stored_name, document.original_name)
        document.status = "READY"
    except Exception as error:
        document.status = "EXTRACTION_FAILED"
        document.extracted_text = None
        db.commit()
        audit(
            db,
            identity,
            request,
            "document.upload",
            document.id,
            "failed",
            organization.id,
            project_id,
            str(error),
        )
        raise HTTPException(status_code=422, detail="Document text could not be extracted")

    db.commit()
    audit(
        db,
        identity,
        request,
        "document.upload",
        document.id,
        "success",
        organization.id,
        project_id,
        document.original_name,
    )
    db.refresh(document)
    return document


@app.get("/api/v1/projects/{project_id}/documents", response_model=list[DocumentOut])
def list_documents(
    project_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(
        project_id,
        {"viewer", "member", "manager", "admin"},
        db,
        identity,
    )
    return (
        db.query(Document)
        .filter(Document.project_id == project_id)
        .order_by(Document.created_at.desc())
        .all()
    )


@app.delete("/api/v1/projects/{project_id}/documents/{document_id}", status_code=204)
def delete_document(
    project_id: str,
    document_id: str,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    document = (
        db.query(Document)
        .filter(Document.id == document_id, Document.project_id == project_id)
        .with_for_update()
        .first()
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    try:
        delete_document_file(document.stored_name)
    except OSError as error:
        logger.exception("Could not delete document file %s", document.id)
        raise HTTPException(status_code=500, detail="Could not delete the document file") from error

    db.add(
        AuditEvent(
            organization_id=document.organization_id,
            project_id=project_id,
            actor_subject=identity.subject,
            action="document.delete",
            target=document.id,
            outcome="success",
            request_id=request.state.request_id,
            details=document.original_name,
        )
    )
    db.query(DocumentSemanticIndex).filter(DocumentSemanticIndex.document_id == document.id).delete()
    db.delete(document)
    db.commit()


@app.get("/api/v1/projects/{project_id}/documents/search")
def search_documents(
    project_id: str,
    q: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(
        project_id,
        {"viewer", "member", "manager", "admin"},
        db,
        identity,
    )
    search_text = q.strip()
    if len(search_text) < 2:
        raise HTTPException(status_code=400, detail="Search text must have at least 2 characters")

    documents = (
        db.query(Document)
        .filter(Document.project_id == project_id, Document.status == "READY")
        .all()
    )
    results = []
    search_lower = search_text.lower()
    for document in documents:
        text = document.extracted_text or ""
        text_lower = text.lower()
        position = text_lower.find(search_lower)
        if position >= 0:
            start = max(0, position - 100)
            end = min(len(text), position + len(search_text) + 200)
            results.append(
                {
                    "document_id": document.id,
                    "document_name": document.original_name,
                    "version": document.version,
                    "approval_status": document.approval_status,
                    "snippet": text[start:end],
                }
            )
    return {"query": search_text, "results": results}


@app.post("/api/v1/projects/{project_id}/knowledge/answer", response_model=KnowledgeAnswer)
def answer_project_question(
    project_id: str,
    payload: KnowledgeQuestion,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(
        project_id, {"viewer", "member", "manager", "admin"}, db, identity
    )
    documents = (
        db.query(Document)
        .filter(Document.project_id == project_id, Document.status == "READY")
        .all()
    )
    try:
        if payload.model and payload.model not in [item["name"] for item in list_models()]:
            raise HTTPException(status_code=400, detail="Choose a locally installed model")
        history = [turn.model_dump() for turn in payload.history]
        search_question = standalone_question(payload.question, history, payload.model)
        passages = find_passages(search_question, documents, db)
        if not passages:
            answer = "No relevant document passages were found. Try different terms or check the uploaded documents."
            sources, citation_status = [], "no_matches"
        else:
            result = generate_answer(search_question, passages, payload.model)
            answer, sources, citation_status = answer_sources(result, passages)
    except (OSError, PdfReadError) as error:
        logger.warning("Could not read a project document for semantic indexing: %s", type(error).__name__)
        audit(db, identity, request, "knowledge.answer", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=503, detail="Could not read a project document for semantic indexing.") from error
    except httpx.TimeoutException as error:
        logger.warning("Local AI request timed out: %s", type(error).__name__)
        audit(db, identity, request, "knowledge.answer", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(
            status_code=503,
            detail="Local AI timed out. Large models or first-time indexing can take longer; try a smaller model.",
        ) from error
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("Local AI request failed: %s", error)
        audit(db, identity, request, "knowledge.answer", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(
            status_code=503,
            detail=f"Local AI or semantic indexing is unavailable. Check Ollama and embedding model "
                   f"'{settings.ollama_embedding_model}'. {error if isinstance(error, ValueError) else ''}".strip(),
        ) from error

    audit(db, identity, request, "knowledge.answer", project_id, "success", user.organization_id, project_id)
    return {"answer": answer, "sources": sources, "citation_status": citation_status}


@app.get("/api/v1/projects/{project_id}/models")
def project_models(
    project_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    try:
        return {"models": list_models(), "default": settings.ollama_model}
    except (httpx.HTTPError, ValueError, TypeError) as error:
        logger.warning("Could not list local models: %s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Local AI is unavailable. Check the Ollama service.") from error


@app.post("/api/v1/projects/{project_id}/models/import", status_code=201)
def import_project_model(
    project_id: str,
    request: Request,
    file: UploadFile = File(...),
    template_model: str = Form(...),
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"admin"}, db, identity)
    try:
        name = import_model(file, template_model)
    except ValueError as error:
        audit(db, identity, request, "model.import", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=400, detail=str(error)) from error
    except (httpx.HTTPError, OSError) as error:
        logger.warning("Local model import failed: %s", type(error).__name__)
        audit(db, identity, request, "model.import", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=503, detail="Model import failed. Check Ollama and available disk space.") from error
    finally:
        file.file.close()
    audit(db, identity, request, "model.import", project_id, "success", user.organization_id, project_id, name)
    return {"name": name}

