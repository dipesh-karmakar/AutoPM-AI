# @file      main.py
# @brief     Runs the AutoPM-AI backend API and simple dashboard endpoints.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

import hashlib
import logging
import os
import uuid
from datetime import date
from contextlib import asynccontextmanager, nullcontext
from dataclasses import asdict
from io import BytesIO
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pypdf.errors import PdfReadError
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import Headers

from app import jira, local_auth, risks
from app.access import ensure_user, require_project_role
from app.agent import project_tools, run_agent
from app.ai_operations import (
    OperationCancelled, OperationError, activate, begin, cancel, finish_cancelled, register, release,
)
from app.ai.contracts import WorkflowContext
from app.ai.checkpointing import checkpointer_lifespan, configure_checkpointer
from app.auth import Identity, get_identity
from app.ai.graphs.document_qa import answer_with_graph
from app.config import settings
from app.database import Base, engine, get_db
from app.document_service import delete_document_file, extract_document_text, save_document
from app.knowledge_service import answer_sources, document_chunks, find_passages, generate_answer, standalone_question
from app.memory import ProjectChatHistory, forget_document
from app.models import AgentAction, AuditEvent, Document, DocumentSemanticIndex, Membership, Organization, Project, ProjectAIProvider, ProjectRiskAnalysis, ProjectSchedule, User, WBSDraft
from app.risk_analysis import analyse, collect_items, project_context
from app.ollama_service import import_model, list_models
from app.online_ai_service import PROVIDERS, OnlineAIError, online_models, provider_configs, provider_status, use_provider_configs
from app.schedule_import_service import import_schedule
from app.wbs_export_service import project_xml
from app.wbs_import_service import import_wbs
from app.wbs_service import generate_wbs
from app.schemas import (
    AuditOut,
    AIOperationCreate,
    AgentActionOut,
    AgentMessage,
    AgentReply,
    ChatTurnOut,
    MembershipCreate,
    MembershipOut,
    OrganizationCreate,
    OrganizationOut,
    DocumentOut,
    KnowledgeAnswer,
    KnowledgeQuestion,
    ProjectCreate,
    ProjectAIProviderUpdate,
    ProjectOut,
    ProjectScheduleOut,
    ProjectScheduleSummary,
    ProjectUpdate,
    RiskAnalysisRequest,
    WBSDraftOut,
    WBSDraftSummary,
    WBSGenerate,
    WBSSave,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    with checkpointer_lifespan(settings.database_url) as checkpointer:
        configure_checkpointer(checkpointer)
        try:
            yield
        finally:
            configure_checkpointer(None)


app = FastAPI(title="AutoPM AI", version="0.1.0", lifespan=lifespan)
app.include_router(local_auth.router)
app.include_router(jira.router)
app.include_router(jira.project_router)
app.include_router(risks.router)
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


def start_ai_operation(operation_id, project_id, identity, model):
    try:
        if operation_id is None:
            operation_id = register(project_id, identity.subject, model).id
        return begin(operation_id, project_id, identity.subject, model)
    except OperationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def validate_ai_model(model, allow_external):
    if model.startswith("online/"):
        if not allow_external:
            raise HTTPException(status_code=403, detail="Confirm sending project content to the online provider.")
        if model not in [item["name"] for item in online_models()]:
            raise HTTPException(status_code=400, detail="The selected online model is not configured.")
    elif model not in [item["name"] for item in list_models()]:
        raise HTTPException(status_code=400, detail="Choose a locally installed model")


@app.post("/api/v1/projects/{project_id}/ai/operations", status_code=201)
def create_ai_operation(
    project_id: str,
    payload: AIOperationCreate,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    try:
        operation = register(project_id, identity.subject, payload.model)
    except OperationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"id": operation.id}


@app.post("/api/v1/projects/{project_id}/ai/operations/{operation_id}/stop", status_code=202)
def stop_ai_operation(
    project_id: str,
    operation_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    try:
        cancel(operation_id, project_id, identity.subject)
    except OperationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "stopping"}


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
    forget_document(db, project_id, document.id)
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
    operation = start_ai_operation(
        payload.operation_id, project_id, identity, payload.model or settings.ollama_model
    )
    try:
        with use_provider_configs(provider_configs(db, project_id)), activate(operation) if payload.operation_id else nullcontext():
            return answer_project_question_with_operation(project_id, payload, request, db, identity, user, operation)
    except OperationCancelled as error:
        db.rollback()
        detail = finish_cancelled(operation)
        audit(db, identity, request, "knowledge.answer", project_id, "cancelled", user.organization_id, project_id)
        raise HTTPException(status_code=409, detail=detail) from error
    finally:
        release(operation)


def answer_project_question_with_operation(project_id, payload, request, db, identity, user, operation):
    documents = (
        db.query(Document)
        .filter(Document.project_id == project_id, Document.status == "READY")
        .all()
    )
    try:
        if payload.model:
            validate_ai_model(payload.model, payload.allow_external)
        history = [turn.model_dump() for turn in payload.history]
        answer, sources, citation_status = answer_with_graph(
            payload.question, history,
            rewrite=lambda question, turns: standalone_question(question, turns, payload.model),
            retrieve=lambda question: find_passages(question, documents, db),
            generate=lambda question, passages: answer_sources(
                generate_answer(question, passages, payload.model), passages
            ),
            workflow_context=WorkflowContext(
                name="document_qa", model=payload.model or settings.ollama_model,
                project_id=project_id, user_id=user.id, operation_id=operation.id,
                prompt_keys=("document_question_rewrite", "document_question_answer"),
            ),
        )
    except (OSError, PdfReadError) as error:
        operation.check()
        logger.warning("Could not read a project document for semantic indexing: %s", type(error).__name__)
        audit(db, identity, request, "knowledge.answer", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=503, detail="Could not read a project document for semantic indexing.") from error
    except httpx.TimeoutException as error:
        operation.check()
        logger.warning("Local AI request timed out: %s", type(error).__name__)
        audit(db, identity, request, "knowledge.answer", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(
            status_code=503,
            detail="Local AI timed out. Large models or first-time indexing can take longer; try a smaller model.",
        ) from error
    except OnlineAIError as error:
        operation.check()
        audit(db, identity, request, "knowledge.answer", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=503, detail=str(error)) from error
    except (httpx.HTTPError, ValueError) as error:
        operation.check()
        logger.warning("Local AI request failed: %s", error)
        audit(db, identity, request, "knowledge.answer", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(
            status_code=503,
            detail=f"Local AI or semantic indexing is unavailable. Check Ollama and embedding model "
                   f"'{settings.ollama_embedding_model}'. {error if isinstance(error, ValueError) else ''}".strip(),
        ) from error

    with operation.commit_guard():
        ProjectChatHistory(db, user.id, project_id, "documents").add_turn(
            payload.question, answer, [asdict(source) for source in sources], citation_status
        )
        audit(db, identity, request, "knowledge.answer", project_id, "success", user.organization_id, project_id)
    return {"answer": answer, "sources": sources, "citation_status": citation_status}


@app.get("/api/v1/projects/{project_id}/chat/{kind}", response_model=list[ChatTurnOut])
def read_chat_history(
    project_id: str,
    kind: Literal["documents", "agent"],
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    return ProjectChatHistory(db, user.id, project_id, kind).turns()


@app.delete("/api/v1/projects/{project_id}/chat/{kind}", status_code=204)
def clear_chat_history(
    project_id: str,
    kind: Literal["documents", "agent"],
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    ProjectChatHistory(db, user.id, project_id, kind).clear()
    db.commit()


@app.post("/api/v1/projects/{project_id}/agent/messages", response_model=AgentReply)
def ask_agent(
    project_id: str,
    payload: AgentMessage,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, membership = require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    user_id, organization_id, role = user.id, user.organization_id, membership.role
    operation = start_ai_operation(payload.operation_id, project_id, identity, payload.model)
    proposals = []
    try:
        with use_provider_configs(provider_configs(db, project_id)), activate(operation) if payload.operation_id else nullcontext():
            validate_ai_model(payload.model, payload.allow_external)
            history = ProjectChatHistory(db, user_id, project_id, "agent")
            answer = run_agent(payload.message, history.messages, payload.model,
                               project_tools(db, project_id, role, proposals, user_id),
                               workflow_context=WorkflowContext(
                                   name="project_agent", model=payload.model, project_id=project_id,
                                   user_id=user_id, operation_id=operation.id, prompt_keys=("project_agent",),
                               ))
            with operation.commit_guard():
                history.add_turn(payload.message, answer, [], "agent")
                previews = [item for item in proposals if item["tool"] == "create_jira_tickets"]
                if previews:
                    jira.replace_previews(db, user_id, project_id)
                    proposals = [item for item in proposals if item not in previews[:-1]]
                actions = [AgentAction(user_id=user_id, project_id=project_id, **proposal) for proposal in proposals]
                db.add_all(actions)
                audit(db, identity, request, "agent.message", project_id, "success", organization_id, project_id)
            return {"answer": answer, "actions": actions}
    except OperationCancelled as error:
        db.rollback()
        detail = finish_cancelled(operation)
        audit(db, identity, request, "agent.message", project_id, "cancelled", organization_id, project_id)
        raise HTTPException(status_code=409, detail=detail) from error
    except (httpx.HTTPError, OSError, PdfReadError, ValueError) as error:
        operation.check()
        db.rollback()
        logger.warning("Agent request failed: %s", type(error).__name__)
        audit(db, identity, request, "agent.message", project_id, "failed", organization_id, project_id)
        detail = str(error) if isinstance(error, ValueError) else "Local AI is unavailable or timed out. Check Ollama."
        raise HTTPException(status_code=503, detail=detail) from error
    finally:
        release(operation)


@app.get("/api/v1/projects/{project_id}/agent/actions", response_model=list[AgentActionOut])
def list_agent_actions(
    project_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    return db.query(AgentAction).filter_by(project_id=project_id, user_id=user.id).order_by(
        AgentAction.created_at.desc()
    ).limit(20).all()


def claim_agent_action(db, project_id, action_id, identity, status):
    """Moves a pending action to `status` atomically, so it cannot run twice."""
    # API tokens are for MCP and other programs; deciding on a proposal is left to a person.
    if identity.token_kind == "api":
        raise HTTPException(status_code=403, detail="Sign in to the application to approve or reject proposals.")
    user, _ = require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    claimed = db.query(AgentAction).filter_by(
        id=action_id, project_id=project_id, user_id=user.id, status="pending"
    ).update({"status": status})
    db.commit()
    if not claimed:
        raise HTTPException(status_code=409, detail="This action is no longer waiting for approval.")
    return user, db.get(AgentAction, action_id)


def execute_agent_action(action, project_id, request, db, identity):
    """Uses the normal endpoints, so their role checks, validation and audit apply."""
    arguments = action.arguments
    if action.tool == "create_jira_tickets":
        user = jira.member(db, identity, project_id, {"member", "manager", "admin"})
        return jira.create_tickets(db, user, project_id, arguments)
    if action.tool == "update_project":
        update_project(project_id, ProjectUpdate(**arguments), request, db, identity)
        return "Project updated."
    if action.tool == "add_document":
        upload = UploadFile(BytesIO(arguments["content"].encode("utf-8")), filename=f"{arguments['title']}.md",
                            headers=Headers({"content-type": "text/markdown"}))
        upload_document(project_id, request, upload, db, identity)
        return "Document added."
    draft = get_wbs_draft(db, project_id, arguments["draft_id"])
    items = [dict(item) for item in draft.items]
    item = next((item for item in items if item["id"] == arguments["item_id"]), None)
    if item is None or any(item.get(key) != value for key, value in arguments["before"].items()):
        raise HTTPException(status_code=409, detail="This WBS item changed since the proposal. Ask again.")
    item.update(arguments["changes"])
    update_wbs_draft(project_id, draft.id, WBSSave(revision=draft.revision, items=items), request, db, identity)
    return "WBS item updated."


@app.post("/api/v1/projects/{project_id}/agent/actions/{action_id}/approve", response_model=AgentActionOut)
def approve_agent_action(
    project_id: str,
    action_id: str,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, action = claim_agent_action(db, project_id, action_id, identity, "executing")
    organization_id = user.organization_id
    try:
        result = execute_agent_action(action, project_id, request, db, identity)
    except Exception as error:
        db.rollback()
        action.status = "failed"
        action.result = str(error.detail) if isinstance(error, HTTPException) else "The change could not be made."
        db.commit()
        audit(db, identity, request, "agent.action.approve", action_id, "failed", organization_id, project_id)
        if isinstance(error, HTTPException):
            raise
        logger.exception("Agent action %s failed", action_id)
        raise HTTPException(status_code=500, detail=action.result) from error
    action.status, action.result = "approved", result
    audit(db, identity, request, "agent.action.approve", action_id, "success", organization_id, project_id)
    return action


@app.post("/api/v1/projects/{project_id}/agent/actions/{action_id}/reject", response_model=AgentActionOut)
def reject_agent_action(
    project_id: str,
    action_id: str,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, action = claim_agent_action(db, project_id, action_id, identity, "rejected")
    audit(db, identity, request, "agent.action.reject", action_id, "success", user.organization_id, project_id)
    return action


def wbs_summary(draft: WBSDraft) -> dict:
    return {
        "id": draft.id, "project_id": draft.project_id, "model": draft.model,
        "import_filename": draft.import_filename,
        "revision": draft.revision, "created_at": draft.created_at, "updated_at": draft.updated_at,
        "item_count": len(draft.items),
        "scope_name": draft.import_filename if draft.import_filename is not None else draft.documents[0]["name"],
    }


def wbs_detail(draft: WBSDraft, db: Session) -> dict:
    ids = [snapshot["id"] for snapshot in draft.documents]
    documents = {
        doc.id: doc for doc in db.query(Document).filter(
            Document.project_id == draft.project_id, Document.id.in_(ids)
        ).all()
    }
    snapshots = []
    for index, snapshot in enumerate(draft.documents):
        doc = documents.get(snapshot["id"])
        snapshots.append({
            **snapshot, "role": "scope" if index == 0 else "supporting",
            "available": doc is not None and doc.checksum == snapshot["checksum"],
        })
    chunks = {}
    source_results = []
    for source in draft.sources:
        doc = documents.get(source["document_id"])
        available = doc is not None and doc.checksum == source["checksum"]
        text = None
        if available:
            if doc.id not in chunks:
                try:
                    chunks[doc.id] = document_chunks(doc)
                except (OSError, PdfReadError, ValueError) as error:
                    logger.warning("Cannot read WBS source document %s: %s", doc.id, type(error).__name__)
                    raise HTTPException(status_code=503, detail="A WBS source document could not be read.") from error
            index = source["chunk_index"]
            if index < len(chunks[doc.id]) and chunks[doc.id][index]["page_number"] == source["page_number"]:
                candidate = chunks[doc.id][index]["text"]
                if hashlib.sha256(candidate.encode("utf-8")).hexdigest() == source["text_checksum"]:
                    text = candidate
                else:
                    available = False
            else:
                available = False
        source_results.append({**source, "available": available, "text": text})
    return {**wbs_summary(draft), "documents": snapshots, "sources": source_results, "items": draft.items}


def get_wbs_draft(db: Session, project_id: str, draft_id: str, lock: bool = False) -> WBSDraft:
    query = select(WBSDraft).where(WBSDraft.id == draft_id, WBSDraft.project_id == project_id)
    if lock:
        query = query.with_for_update()
    draft = db.execute(query).scalar_one_or_none()
    if draft is None:
        raise HTTPException(status_code=404, detail="WBS draft not found")
    return draft


@app.get("/api/v1/projects/{project_id}/wbs/drafts", response_model=list[WBSDraftSummary])
def list_wbs_drafts(
    project_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    drafts = db.query(WBSDraft).filter(WBSDraft.project_id == project_id).order_by(
        WBSDraft.created_at.desc(), WBSDraft.id.desc()
    ).all()
    return [wbs_summary(draft) for draft in drafts]


@app.get("/api/v1/projects/{project_id}/wbs/drafts/{draft_id}", response_model=WBSDraftOut)
def read_wbs_draft(
    project_id: str,
    draft_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    return wbs_detail(get_wbs_draft(db, project_id, draft_id), db)


@app.get("/api/v1/projects/{project_id}/wbs/drafts/{draft_id}/project-xml")
def export_wbs_draft(
    project_id: str,
    draft_id: str,
    start: date,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    draft = get_wbs_draft(db, project_id, draft_id)
    if not 1990 <= start.year <= 2100:
        raise HTTPException(status_code=422, detail="Choose a start date between 1990 and 2100.")
    return {"filename": f"wbs-{start}.xml", "content": project_xml(draft.items, start, f"WBS {start}", draft.id)}


@app.post("/api/v1/projects/{project_id}/wbs/drafts", response_model=WBSDraftOut, status_code=201)
def create_wbs_draft(
    project_id: str,
    payload: WBSGenerate,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    operation = start_ai_operation(payload.operation_id, project_id, identity, payload.model)
    try:
        with use_provider_configs(provider_configs(db, project_id)), activate(operation) if payload.operation_id else nullcontext():
            return create_wbs_draft_with_operation(project_id, payload, request, db, identity, user, operation)
    except OperationCancelled as error:
        db.rollback()
        detail = finish_cancelled(operation)
        audit(db, identity, request, "wbs.generate", project_id, "cancelled", user.organization_id, project_id)
        raise HTTPException(status_code=409, detail=detail) from error
    finally:
        release(operation)


def create_wbs_draft_with_operation(project_id, payload, request, db, identity, user, operation):
    document_ids = [payload.scope_document_id, *payload.supporting_document_ids]
    selected = {
        doc.id: doc for doc in db.query(Document).filter(
            Document.project_id == project_id, Document.status == "READY", Document.id.in_(document_ids)
        ).all()
    }
    if len(selected) != len(document_ids):
        raise HTTPException(status_code=404, detail="A selected project document is unavailable")
    try:
        validate_ai_model(payload.model, payload.allow_external)
        snapshots, sources, items = generate_wbs(
            selected[payload.scope_document_id],
            [selected[doc_id] for doc_id in payload.supporting_document_ids],
            payload.model,
            db,
            workflow_context=WorkflowContext(
                name="wbs_generation", model=payload.model, project_id=project_id,
                user_id=user.id, operation_id=operation.id,
                prompt_keys=("wbs_scope_items", "wbs_dependencies"),
            ),
        )
    except (OSError, PdfReadError) as error:
        operation.check()
        logger.warning("Cannot read a WBS source document: %s", type(error).__name__)
        audit(db, identity, request, "wbs.generate", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=503, detail="A selected document could not be read.") from error
    except httpx.TimeoutException as error:
        operation.check()
        logger.warning("WBS generation timed out: %s", type(error).__name__)
        audit(db, identity, request, "wbs.generate", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=503, detail="WBS generation timed out. Try a smaller model.") from error
    except (httpx.HTTPError, ValueError) as error:
        operation.check()
        logger.warning("WBS generation failed: %s", error)
        audit(db, identity, request, "wbs.generate", project_id, "failed", user.organization_id, project_id)
        detail = str(error) if isinstance(error, ValueError) else "Local AI is unavailable. Check Ollama."
        raise HTTPException(status_code=503, detail=detail) from error

    db.expire_all()
    user, _ = require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    locked = {
        doc.id: doc for doc in db.execute(
            select(Document).where(
                Document.project_id == project_id, Document.id.in_(document_ids)
            ).with_for_update()
        ).scalars()
    }
    if any(
        snapshot["id"] not in locked
        or locked[snapshot["id"]].checksum != snapshot["checksum"]
        or locked[snapshot["id"]].status != "READY"
        for snapshot in snapshots
    ):
        audit(db, identity, request, "wbs.generate", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=409, detail="Source documents changed during generation; please retry.")
    draft = WBSDraft(
        project_id=project_id, model=payload.model, documents=snapshots,
        sources=sources, items=items, revision=1,
    )
    db.add(draft)
    db.flush()
    detail = WBSDraftOut.model_validate(wbs_detail(draft, db))
    with operation.commit_guard():
        audit(db, identity, request, "wbs.generate", draft.id, "success", user.organization_id, project_id)
    return detail


@app.post("/api/v1/projects/{project_id}/wbs/drafts/import", response_model=WBSDraftOut, status_code=201)
def import_wbs_draft(
    project_id: str,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    filename = os.path.basename((file.filename or "").replace("\\", "/"))
    if not filename or len(filename) > 255:
        raise HTTPException(status_code=422, detail="Choose a file with a name of at most 255 characters.")
    try:
        items = import_wbs(file.file, filename)
    except ValueError as error:
        audit(db, identity, request, "wbs.import", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=422, detail=str(error)) from error
    finally:
        file.file.close()
    db.expire_all()
    user, _ = require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    draft = WBSDraft(
        project_id=project_id, model="", import_filename=filename, documents=[], sources=[],
        items=items, revision=1,
    )
    db.add(draft)
    db.flush()
    detail = WBSDraftOut.model_validate(wbs_detail(draft, db))
    audit(db, identity, request, "wbs.import", draft.id, "success", user.organization_id, project_id)
    return detail


@app.post("/api/v1/projects/{project_id}/risks/analysis")
def create_risk_analysis(
    project_id: str,
    payload: RiskAnalysisRequest,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    user_id, organization_id = user.id, user.organization_id
    operation = start_ai_operation(payload.operation_id, project_id, identity, payload.model)
    try:
        with use_provider_configs(provider_configs(db, project_id)), activate(operation):
            record = db.get(ProjectRiskAnalysis, (project_id, user_id))
            if record and risks.analysis_view(record)["status"] == "running":
                raise HTTPException(status_code=409, detail="A risk analysis is already running.")
            validate_ai_model(payload.model, payload.allow_external)
            data = risks.read_risks(project_id, db, identity)
            items = collect_items(data)
            if not items:
                raise HTTPException(status_code=422, detail="There are no open risks or signals to analyse.")
            if record is None:
                record = ProjectRiskAnalysis(project_id=project_id, user_id=user_id)
                db.add(record)
            record.status, record.operation_id, record.model = "running", operation.id, payload.model
            record.result = {}

            def progress(result):
                record.result = {**result, "points": list(result["points"]), "items": list(result["items"])}
                db.commit()

            def finish(status, outcome, error=""):
                record.status = status
                record.result = {**record.result, "error": error}
                audit(db, identity, request, "risk.analyse", project_id, outcome, organization_id, project_id)

            try:
                analyse(
                    project_context(data), items, payload.model, progress,
                    workflow_context=WorkflowContext(
                        name="risk_analysis", model=payload.model, project_id=project_id,
                        user_id=user_id, operation_id=operation.id,
                        prompt_keys=("risk_overview", "risk_batch"),
                    ),
                )
            except OperationCancelled:
                raise
            except (httpx.HTTPError, ValueError, OnlineAIError) as error:
                operation.check()
                logger.warning("Risk analysis failed: %s", type(error).__name__)
                detail = ("Local AI is unavailable or timed out. Check Ollama." if isinstance(error, httpx.HTTPError)
                          else str(error))
                finish("failed", "failed", detail)
                raise HTTPException(status_code=503, detail=detail) from error
            except Exception:
                finish("failed", "failed", "Risk analysis failed unexpectedly.")
                raise
            finish("done", "success")
            return {"analysis": risks.analysis_view(record)}
    except OperationCancelled as error:
        db.rollback()
        detail = finish_cancelled(operation)
        record = db.get(ProjectRiskAnalysis, (project_id, user_id))
        if record and record.operation_id == operation.id:
            record.status = "stopped"
        audit(db, identity, request, "risk.analyse", project_id, "cancelled", organization_id, project_id)
        raise HTTPException(status_code=409, detail=detail) from error
    finally:
        release(operation)


def schedule_summary(schedule):
    return {
        "id": schedule.id, "project_id": schedule.project_id, "import_filename": schedule.import_filename,
        "created_at": schedule.created_at, "task_count": len(schedule.tasks),
    }


@app.get("/api/v1/projects/{project_id}/schedules", response_model=list[ProjectScheduleSummary])
def list_schedules(project_id: str, db: Session = Depends(get_db), identity: Identity = Depends(get_identity)):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    schedules = db.query(ProjectSchedule).filter_by(project_id=project_id).order_by(
        ProjectSchedule.created_at.desc(), ProjectSchedule.id.desc()
    ).all()
    return [schedule_summary(schedule) for schedule in schedules]


@app.get("/api/v1/projects/{project_id}/schedules/{schedule_id}", response_model=ProjectScheduleOut)
def read_schedule(
    project_id: str, schedule_id: str, db: Session = Depends(get_db), identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    schedule = db.query(ProjectSchedule).filter_by(project_id=project_id, id=schedule_id).first()
    if schedule is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return {**schedule_summary(schedule), "currency": schedule.currency, "tasks": schedule.tasks}


@app.post("/api/v1/projects/{project_id}/schedules/import", response_model=ProjectScheduleOut, status_code=201)
def import_project_schedule(
    project_id: str,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    filename = os.path.basename((file.filename or "").replace("\\", "/"))
    try:
        if not filename or len(filename) > 255:
            raise ValueError("Choose a file with a name of at most 255 characters.")
        file.file.seek(0, os.SEEK_END)
        size = file.file.tell()
        file.file.seek(0)
        if size > settings.max_document_size_mb * 1024 * 1024:
            raise ValueError(f"Project files must be {settings.max_document_size_mb} MB or smaller.")
        tasks, currency = import_schedule(file.file, filename)
    except ValueError as error:
        audit(db, identity, request, "schedule.import", project_id, "failed", user.organization_id, project_id)
        raise HTTPException(status_code=422, detail=str(error)) from error
    finally:
        file.file.close()
    db.expire_all()
    user, _ = require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    schedule = ProjectSchedule(project_id=project_id, import_filename=filename, currency=currency, tasks=tasks)
    db.add(schedule)
    db.flush()
    detail = ProjectScheduleOut.model_validate({
        **schedule_summary(schedule), "currency": schedule.currency, "tasks": schedule.tasks,
    })
    audit(db, identity, request, "schedule.import", schedule.id, "success", user.organization_id, project_id)
    return detail


@app.put("/api/v1/projects/{project_id}/wbs/drafts/{draft_id}", response_model=WBSDraftOut)
def update_wbs_draft(
    project_id: str,
    draft_id: str,
    payload: WBSSave,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"member", "manager", "admin"}, db, identity)
    draft = get_wbs_draft(db, project_id, draft_id, lock=True)
    if draft.revision != payload.revision:
        raise HTTPException(status_code=409, detail="This draft changed elsewhere. Reload it before saving.")
    original = {item["id"]: item for item in draft.items}
    updated = []
    for item in payload.items:
        data = item.model_dump()
        previous = original.get(item.id)
        if data["source_ids"] != (previous["source_ids"] if previous else []):
            raise HTTPException(status_code=422, detail="Original source references cannot be changed")
        if data["source_ref"] != (previous.get("source_ref") if previous else None):
            raise HTTPException(status_code=422, detail="Original import references cannot be changed")
        if any(data[field] != (previous.get(field) if previous else None) for field in ("jira_key", "jira_site")):
            raise HTTPException(status_code=422, detail="Jira links cannot be changed in the WBS editor")
        editable = ("parent_id", "title", "description", "owner", "effort_days", "dependencies")
        data["user_edited"] = previous is None or previous["user_edited"] or any(
            data[field] != previous[field] for field in editable
        )
        updated.append(data)
    draft.items = updated
    draft.revision += 1
    db.flush()
    detail = WBSDraftOut.model_validate(wbs_detail(draft, db))
    audit(db, identity, request, "wbs.update", draft.id, "success", user.organization_id, project_id)
    return detail


@app.get("/api/v1/projects/{project_id}/models")
def project_models(
    project_id: str,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    require_project_role(project_id, {"viewer", "member", "manager", "admin"}, db, identity)
    configs = provider_configs(db, project_id)
    online = online_models(configs)
    try:
        local = list_models()
        local_error = None
    except (httpx.HTTPError, ValueError, TypeError) as error:
        logger.warning("Could not list local models: %s", type(error).__name__)
        local = []
        local_error = "Local AI is unavailable. Document search requires Ollama."
    return {"models": local + online, "default": settings.ollama_model, "providers": provider_status(configs),
            "local_error": local_error}


@app.put("/api/v1/projects/{project_id}/models/providers/{provider}")
def update_project_ai_provider(
    project_id: str,
    provider: str,
    payload: ProjectAIProviderUpdate,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"admin"}, db, identity)
    if not (settings.dev_auth or settings.local_auth):
        raise HTTPException(status_code=403, detail="In-app key storage is not available with single sign-on.")
    if provider not in PROVIDERS:
        raise HTTPException(status_code=404, detail="Unknown AI provider")
    entry = db.get(ProjectAIProvider, (project_id, provider))
    key = payload.api_key.get_secret_value().strip() if payload.api_key else ""
    if len(key) > 4096:
        raise HTTPException(status_code=422, detail="API key is too long.")
    if not key and entry is None:
        raise HTTPException(status_code=422, detail="Enter an API key for this project.")
    if entry is None:
        entry = ProjectAIProvider(project_id=project_id, provider=provider, model=payload.model, api_key=key)
        db.add(entry)
    else:
        entry.model = payload.model
        if key:
            entry.api_key = key
    audit(db, identity, request, "model.provider.update", provider, "success", user.organization_id, project_id)
    return {"status": "configured"}


@app.delete("/api/v1/projects/{project_id}/models/providers/{provider}", status_code=204)
def delete_project_ai_provider(
    project_id: str,
    provider: str,
    request: Request,
    db: Session = Depends(get_db),
    identity: Identity = Depends(get_identity),
):
    user, _ = require_project_role(project_id, {"admin"}, db, identity)
    entry = db.get(ProjectAIProvider, (project_id, provider))
    if entry is None:
        raise HTTPException(status_code=404, detail="Project provider configuration not found")
    db.delete(entry)
    audit(db, identity, request, "model.provider.delete", provider, "success", user.organization_id, project_id)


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

