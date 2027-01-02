"""Project-scoped read and proposal tools for the assistant graph."""

import json

from fastapi import HTTPException
from langchain_core.tools import StructuredTool
from sqlalchemy.orm import Session

from app.jira import create_proposal, project_issues
from app.knowledge_service import find_passages
from app.models import Document, JiraProjectLink, Project, ProjectSchedule, WBSDraft
from app.schemas import TicketDraft, TicketProposal

MAX_TOOL_CHARS = 6000
MAX_DOCUMENT_CHARS = 20000


def as_text(value) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_TOOL_CHARS else text[:MAX_TOOL_CHARS] + " [truncated]"


def project_tools(db: Session, project_id: str, role: str, proposals: list[dict],
                  user_id: str) -> list[StructuredTool]:
    def get_project() -> str:
        """Get the project's name, customer, status and confidentiality."""
        project = db.get(Project, project_id)
        return as_text({"name": project.name, "customer": project.customer, "status": project.status,
                        "confidentiality": project.confidentiality})

    def list_documents() -> str:
        """List the project's documents."""
        documents = db.query(Document).filter_by(project_id=project_id).all()
        return as_text([{"name": item.original_name, "status": item.status,
                         "approval": item.approval_status} for item in documents])

    def search_documents(query: str) -> str:
        """Find passages in the project documents that match a question or topic."""
        documents = db.query(Document).filter_by(project_id=project_id, status="READY").all()
        return as_text([{"document": item.document_name, "page": item.page_number, "text": item.text}
                        for item in find_passages(query, documents, db)])

    def list_wbs_drafts() -> str:
        """List work breakdown structure (WBS) drafts, newest first."""
        drafts = db.query(WBSDraft).filter_by(project_id=project_id).order_by(WBSDraft.created_at.desc()).all()
        return as_text([{"draft_id": item.id, "created": item.created_at, "items": len(item.items)}
                        for item in drafts])

    def find_draft(draft_id: str) -> WBSDraft | None:
        return db.query(WBSDraft).filter_by(project_id=project_id, id=draft_id).first()

    def get_wbs_draft(draft_id: str) -> str:
        """Get the work packages of one WBS draft."""
        draft = find_draft(draft_id)
        if draft is None:
            return "WBS draft not found."
        keys = ("id", "parent_id", "title", "owner", "effort_days")
        return as_text([{key: item.get(key) for key in keys} for item in draft.items])

    def get_schedule() -> str:
        """Get the tasks of the latest imported schedule."""
        schedule = db.query(ProjectSchedule).filter_by(project_id=project_id).order_by(
            ProjectSchedule.created_at.desc()).first()
        if schedule is None:
            return "No schedule has been imported."
        tasks = [{key: value for key, value in task.items() if value not in (None, "", [])}
                 for task in schedule.tasks]
        return as_text({"file": schedule.import_filename, "task_count": len(tasks), "tasks": tasks})

    def propose(tool: str, arguments: dict, summary: str, roles: set[str]) -> str:
        if role not in roles:
            return "The user's project role does not allow this change."
        proposals.append({"tool": tool, "arguments": arguments, "summary": summary})
        return "Proposal recorded. Nothing changes until the user approves it."

    def propose_project_update(name: str | None = None, customer: str | None = None,
                               status: str | None = None) -> str:
        """Propose changing the project's name, customer or status."""
        changes = {key: value.strip() for key, value in
                   {"name": name, "customer": customer, "status": status}.items() if value and value.strip()}
        if not changes:
            return "Give at least one new value."
        if len(changes.get("name", "ok")) < 2 or len(changes.get("name", "")) > 200:
            return "The name must have 2 to 200 characters."
        if len(changes.get("customer", "")) > 200 or len(changes.get("status", "")) > 32:
            return "The customer or status is too long."
        summary = "Update project: " + ", ".join(f"{key} → {value}" for key, value in changes.items())
        return propose("update_project", changes, summary, {"manager", "admin"})

    def propose_document(title: str, content: str) -> str:
        """Propose adding a new text document, such as meeting notes or a plan, to the project."""
        title = title.strip().replace("/", "-").replace("\\", "-")[:150]
        if not title or not content.strip() or len(content) > MAX_DOCUMENT_CHARS:
            return f"Give a title and 1 to {MAX_DOCUMENT_CHARS} characters of content."
        return propose("add_document", {"title": title, "content": content},
                       f"Add document '{title}.md':\n{content}", {"member", "manager", "admin"})

    def propose_wbs_item_update(draft_id: str, item_id: str, title: str | None = None,
                                description: str | None = None, owner: str | None = None,
                                effort_days: float | None = None) -> str:
        """Propose changing the title, description, owner or effort of one WBS item."""
        draft = find_draft(draft_id)
        item = next((item for item in draft.items if item["id"] == item_id), None) if draft else None
        if item is None:
            return "WBS item not found. Use list_wbs_drafts and get_wbs_draft for the IDs."
        changes = {key: value for key, value in
                   {"title": title, "description": description, "owner": owner, "effort_days": effort_days}.items()
                   if value is not None and value != item.get(key)}
        if not changes:
            return "Nothing would change."
        if ("title" in changes and not changes["title"].strip()) or changes.get("effort_days", 0) < 0:
            return "The title cannot be blank and effort cannot be negative."
        before = {key: item.get(key) for key in changes}
        summary = f"Update WBS item '{item['title']}': " + ", ".join(
            f"{key}: {before[key]!r} → {value!r}" for key, value in changes.items())
        return propose("update_wbs_item", {"draft_id": draft_id, "item_id": item_id,
                                           "changes": changes, "before": before},
                       summary, {"member", "manager", "admin"})

    def get_jira_tickets() -> str:
        """Get the Jira tickets of this project, as last refreshed by the user."""
        link = db.get(JiraProjectLink, project_id)
        if link is None:
            return "No Jira project is linked."
        keys = ("key", "summary", "status", "priority", "assignee", "due", "labels")
        return as_text([{key: item.get(key) for key in keys} for item in project_issues(db, user_id, link.project_key)])

    def propose_jira(request: TicketProposal) -> str:
        try:
            proposal = create_proposal(db, project_id, request)
        except HTTPException as error:
            return error.detail
        return propose(proposal["tool"], proposal["arguments"], proposal["summary"], {"member", "manager", "admin"})

    def propose_jira_tickets(tickets: list[TicketDraft]) -> str:
        """Propose creating specific new Jira tickets."""
        return propose_jira(TicketProposal(tickets=tickets))

    def propose_jira_tickets_from_schedule(include_risk_tests: bool = False) -> str:
        """Propose Jira Epics, Stories and Tasks from the schedule, optionally with sample risk tickets."""
        return propose_jira(TicketProposal(from_schedule=True, include_risk_tests=include_risk_tests))

    def propose_jira_tickets_from_wbs(draft_id: str) -> str:
        """Propose Jira Epics, Stories and Tasks from one WBS draft. Use list_wbs_drafts for the ID."""
        return propose_jira(TicketProposal(wbs_draft_id=draft_id))

    return [StructuredTool.from_function(function) for function in (
        get_project, list_documents, search_documents, list_wbs_drafts, get_wbs_draft, get_schedule,
        propose_project_update, propose_document, propose_wbs_item_update,
        get_jira_tickets, propose_jira_tickets, propose_jira_tickets_from_schedule, propose_jira_tickets_from_wbs,
    )]


