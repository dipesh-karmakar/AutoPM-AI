"""Jira Cloud tickets, using each user's own site, email and API token.

Tickets are only created after the user approves a proposal.
"""

import logging
import os
import re
from datetime import date, timedelta

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.access import require_project_role
from app.auth import Identity, get_identity
from app.config import settings
from app.database import get_db
from app.local_auth import require_local_auth, require_session
from app.models import (AgentAction, AuditEvent, JiraConnection, JiraProjectLink, ProjectSchedule, User, WBSDraft,
                        utcnow)
from app.schemas import AgentActionOut, JiraConnectionSave, JiraProjectSave, TicketDraft, TicketProposal

router = APIRouter(prefix="/api/v1/jira")
project_router = APIRouter(prefix="/api/v1/projects/{project_id}/jira")
ALL_ROLES = {"viewer", "member", "manager", "admin"}
MAX_NEW_TICKETS = 200
logger = logging.getLogger(__name__)
MAX_ISSUES = 2000
FIELDS = "summary,status,issuetype,priority,assignee,project,duedate,updated,labels"
APP_LABEL = "autopm"
# Jira rejects searches without a restriction.
JQL = 'updated >= "1970-01-01" ORDER BY updated DESC'
SITE_PATTERN = re.compile(r"https://[a-z0-9][a-z0-9-]*\.atlassian\.net")


class JiraError(Exception):
    def __init__(self, message: str, fields: dict | None = None):
        super().__init__(message)
        self.fields = fields or {}


def cipher() -> Fernet:
    """The key lives in the storage volume, so a database copy alone cannot reveal tokens."""
    path = os.path.join(os.path.dirname(settings.document_storage), "jira.key")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
                output.write(Fernet.generate_key())
        except FileExistsError:
            pass
    with open(path, "rb") as source:
        return Fernet(source.read())


def jira_request(method: str, site: str, email: str, token: str, path: str, **kwargs) -> dict:
    send = httpx.get if method == "GET" else httpx.post
    try:
        response = send(f"{site}{path}", auth=(email, token), timeout=30, trust_env=False, **kwargs)
    except httpx.HTTPError as error:
        raise JiraError("Could not reach Jira. Check the site address and your network.") from error
    if response.status_code not in (200, 201):
        reasons = {401: "Jira rejected the email or API token.", 403: "Jira denied access for this account.",
                   404: "Jira site or project not found.", 429: "Jira's rate limit was reached. Try again later."}
        try:
            fields = response.json().get("errors") or {}
        except (ValueError, AttributeError):
            fields = {}
        message = reasons.get(response.status_code, f"Jira request failed (HTTP {response.status_code}).")
        if fields:
            message += " " + "; ".join(f"{key}: {value}" for key, value in fields.items())[:300]
        raise JiraError(message, fields)
    try:
        return response.json()
    except ValueError as error:
        raise JiraError("Jira returned an invalid response.") from error


def jira_get(site: str, email: str, token: str, path: str, params: dict | None = None) -> dict:
    return jira_request("GET", site, email, token, path, params=params)


def issue_summary(site: str, issue: dict) -> dict:
    fields = issue.get("fields") or {}

    def name(field, key="name"):
        return (fields.get(field) or {}).get(key) or ""

    category = ((fields.get("status") or {}).get("statusCategory") or {}).get("key")
    return {
        "key": issue["key"], "url": f"{site}/browse/{issue['key']}", "summary": fields.get("summary") or "",
        "status": name("status"), "category": category if category in ("new", "indeterminate", "done") else None,
        "type": name("issuetype"), "priority": name("priority"), "assignee": name("assignee", "displayName"),
        "project": name("project"), "due": fields.get("duedate"), "updated": fields.get("updated"),
        "labels": fields.get("labels") or [],
    }


def fetch_issues(site: str, email: str, token: str) -> tuple[list[dict], bool]:
    # A wrong token can be treated as anonymous and return no issues, so check the account first.
    jira_get(site, email, token, "/rest/api/3/myself")
    issues, page_token = [], None
    while True:
        params = {"jql": JQL, "fields": FIELDS, "maxResults": 100}
        if page_token:
            params["nextPageToken"] = page_token
        page = jira_get(site, email, token, "/rest/api/3/search/jql", params)
        issues.extend(issue_summary(site, issue) for issue in page.get("issues", []))
        page_token = page.get("nextPageToken")
        if not page_token or page.get("isLast"):
            return issues[:MAX_ISSUES], len(issues) > MAX_ISSUES
        if len(issues) >= MAX_ISSUES:
            return issues[:MAX_ISSUES], True


def connection_view(connection: JiraConnection | None) -> dict:
    if connection is None:
        return {"connected": False, "issues": [], "fetched_at": None, "truncated": False}
    return {"connected": True, "site_url": connection.site_url, "email": connection.email,
            "issues": connection.issues, "fetched_at": connection.fetched_at, "truncated": connection.truncated}


def record(db: Session, user: User, action: str, outcome: str = "success"):
    db.add(AuditEvent(organization_id=user.organization_id, actor_subject=user.identity_subject,
                      action=action, target=user.id, outcome=outcome))
    db.commit()


def credentials(db: Session, user: User) -> tuple[JiraConnection, str]:
    connection = db.get(JiraConnection, user.id)
    if connection is None:
        raise HTTPException(status_code=409, detail="Connect Jira in Settings first.")
    try:
        return connection, cipher().decrypt(connection.encrypted_token.encode()).decode()
    except InvalidToken as error:
        raise HTTPException(status_code=409, detail="Enter your Jira API token again in Settings.") from error


def project_issues(db: Session, user_id: str, project_key: str) -> list[dict]:
    connection = db.get(JiraConnection, user_id)
    issues = connection.issues if connection else []
    return [issue for issue in issues if issue["key"].rsplit("-", 1)[0] == project_key]


def linked_key(db: Session, project_id: str) -> str:
    link = db.get(JiraProjectLink, project_id)
    if link is None:
        raise HTTPException(status_code=409, detail="Link a Jira project on this project's Jira tab first.")
    return link.project_key


def member(db: Session, identity: Identity, project_id: str, roles: set[str] = ALL_ROLES) -> User:
    require_local_auth()
    return require_project_role(project_id, roles, db, identity)[0]


@project_router.get("")
def read_project_jira(project_id: str, db: Session = Depends(get_db), identity: Identity = Depends(get_identity)):
    user = member(db, identity, project_id)
    link = db.get(JiraProjectLink, project_id)
    view = connection_view(db.get(JiraConnection, user.id))
    view["project_key"] = link.project_key if link else None
    view["issues"] = project_issues(db, user.id, link.project_key) if link else []
    actions = db.query(AgentAction).filter_by(
        user_id=user.id, project_id=project_id, tool="create_jira_tickets"
    ).order_by(AgentAction.created_at.desc()).all()
    def action_view(item):
        return {
            "id": item.id, "project_key": item.arguments["project_key"], "source": item.arguments.get("source"),
            "tickets": item.arguments["tickets"],
        }

    view["preview"] = next((action_view(item) for item in actions if item.status == "pending"), None)
    view["executing"] = next((action_view(item) for item in actions if item.status == "executing"), None)
    view["history_total"] = sum(item.status in ("approved", "failed") for item in actions)
    view["history"] = [{
        "id": item.id, "created_at": item.created_at, "status": item.status, "result": item.result,
        "source": item.arguments.get("source"),
    } for item in actions if item.status in ("approved", "failed")][:5]
    schedule = db.query(ProjectSchedule).filter_by(project_id=project_id).order_by(
        ProjectSchedule.created_at.desc(), ProjectSchedule.id.desc()).first()
    view["sources"] = [{"id": draft.id, "label": wbs_label(draft)} for draft in wbs_drafts(db, project_id)]
    if schedule:
        view["sources"].insert(0, {"id": "schedule", "label": f"Schedule {schedule.import_filename}"})
    return view


@project_router.put("")
def link_project_jira(project_id: str, payload: JiraProjectSave, db: Session = Depends(get_db),
                      identity: Identity = Depends(get_identity)):
    member(db, identity, project_id, {"manager", "admin"})
    link = db.get(JiraProjectLink, project_id)
    if link is None:
        link = JiraProjectLink(project_id=project_id)
        db.add(link)
    link.project_key = payload.project_key
    db.commit()
    return read_project_jira(project_id, db, identity)


def hierarchy_tickets(items: list[dict], details, source_ids=None) -> list[TicketDraft]:
    """Level 1 becomes Epics, level 2 Stories, and the lowest items below a Story its Tasks.

    ``items`` have id, parent_id and title; ``details(item, path)`` gives the other ticket fields.
    """
    ids = {item["id"] for item in items}
    children = {}
    for item in items:
        parent_id = item.get("parent_id")
        children.setdefault(parent_id if parent_id in ids else None, []).append(item)
    roots = children.get(None, [])

    def levels(item):
        return 1 + max((levels(child) for child in children.get(item["id"], [])), default=0)

    # A single root above three more levels is the project itself, not an Epic.
    if len(roots) == 1 and levels(roots[0]) > 3:
        roots = children[roots[0]["id"]]
    tickets, used = [], set()

    def add(item, kind, path, parent=None):
        summary = (item.get("title") or "Untitled").strip()[:255] or "Untitled"
        # Creation skips repeated summaries, so make them distinct.
        base, number = summary, 2
        if summary in used and path:
            summary = base = f"{base[:150]} ({path[-1][:90]})"
        while summary in used:
            summary, number = f"{base[:245]} {number}", number + 1
        used.add(summary)
        tickets.append(TicketDraft(summary=summary, type=kind, parent=parent, **details(item, path)))
        if source_ids is not None:
            source_ids[summary] = item["id"]
        return summary

    def add_tasks(item, path, story):
        if not children.get(item["id"]):
            add(item, "Task", path, story)
        for child in children.get(item["id"], []):
            add_tasks(child, [*path, item.get("title") or "Untitled"], story)

    for root in roots:
        epic = add(root, "Epic", [])
        path = [root.get("title") or "Untitled"]
        for child in children.get(root["id"], []):
            story = add(child, "Story", path, epic)
            for item in children.get(child["id"], []):
                add_tasks(item, [*path, child.get("title") or "Untitled"], story)
    return tickets


def schedule_tickets(schedule: ProjectSchedule, source_ids: dict) -> list[TicketDraft]:
    """Tickets from the schedule outline, so no model has to invent them."""
    names = {task.get("uid"): task["name"] for task in schedule.tasks}

    def details(task, path):
        due = (task.get("finish") or "")[:10] or None
        lines = [f"Planned: {(task.get('start') or '?')[:10]} to {due or '?'}"]
        after = [names.get(item.get("uid") if isinstance(item, dict) else item) for item in task.get("predecessors") or []]
        if any(after):
            lines.append("Depends on: " + ", ".join(filter(None, after)))
        return {
            "due": due, "description": "\n".join(lines),
            "priority": "High" if task.get("milestone") else "Medium",
            "labels": ["milestone"] if task.get("milestone") else [],
        }

    return hierarchy_tickets([
        {**task, "id": task.get("uid"), "parent_id": task.get("parent_uid"), "title": task["name"]}
        for task in schedule.tasks
    ], details, source_ids)


def risk_test_tickets() -> list[TicketDraft]:
    """Deliberately unhealthy tickets for testing risk detection and reports."""
    def ticket(summary, days, priority, labels=(), type="Task"):
        return TicketDraft(summary=f"[TEST] {summary}", type=type, priority=priority,
                           labels=["risk-test", *labels], due=str(date.today() + timedelta(days=days)),
                           description="Sample data for testing risk and report features. Safe to delete.")

    return [
        ticket("Telematics control unit samples delayed by supplier", -10, "Highest", ["blocked"]),
        ticket("CAN database not yet signed off by customer", -5, "High", ["blocked"]),
        ticket("HIL test bench unavailable for integration", 7, "High", ["blocked"]),
        ticket("Security review of remote lock command overdue", -3, "Highest"),
        ticket("Sleep current exceeds limit on prototype", -1, "High", type="Bug"),
        ticket("No owner for ASPICE evidence collection", 14, "Medium"),
    ]


def wbs_drafts(db: Session, project_id: str) -> list[WBSDraft]:
    return db.query(WBSDraft).filter_by(project_id=project_id).order_by(WBSDraft.created_at.desc()).all()


def wbs_label(draft: WBSDraft) -> str:
    return f"WBS {draft.import_filename or draft.model} ({len(draft.items)} items, {draft.created_at:%d %b %Y %H:%M} UTC)"


def wbs_tickets(draft: WBSDraft, source_ids: dict) -> list[TicketDraft]:
    def details(item, path):
        lines = [item.get("description") or ""]
        if path:
            lines.append("WBS path: " + " > ".join(path))
        if item.get("effort_days") is not None:
            lines.append(f"Effort: {item['effort_days']} days")
        if item.get("owner"):
            lines.append(f"Owner: {item['owner']}")
        return {"labels": ["wbs"], "description": "\n".join(filter(None, lines))[:5000]}

    return hierarchy_tickets(draft.items, details, source_ids)


def create_proposal(db: Session, project_id: str, request: TicketProposal) -> dict:
    """The AgentAction fields for a set of tickets awaiting approval."""
    key = linked_key(db, project_id)
    tickets, sources, wbs_sources, wbs_start, wbs_revision = list(request.tickets), [], {}, None, None
    schedule_sources, schedule_start, schedule_id = {}, None, None
    if request.tickets:
        sources.append("AI or MCP suggestion")
    if request.from_schedule:
        schedule = db.query(ProjectSchedule).filter_by(project_id=project_id).order_by(
            ProjectSchedule.created_at.desc(), ProjectSchedule.id.desc()).first()
        if schedule is None:
            raise HTTPException(status_code=409, detail="Import a schedule for this project first.")
        schedule_id, schedule_start = schedule.id, len(tickets)
        tickets += schedule_tickets(schedule, schedule_sources)
        sources.append("Project schedule")
    if request.wbs_draft_id:
        draft = db.query(WBSDraft).filter_by(project_id=project_id, id=request.wbs_draft_id).first()
        if draft is None:
            raise HTTPException(status_code=404, detail="WBS draft not found.")
        wbs_revision = draft.revision
        wbs_start = len(tickets)
        tickets += wbs_tickets(draft, wbs_sources)
        sources.append(wbs_label(draft))
    if request.include_risk_tests:
        tickets += risk_test_tickets()
        sources.append("[TEST] risk samples")
    if not tickets:
        raise HTTPException(status_code=422, detail="Choose at least one kind of ticket to create.")
    if len(tickets) > MAX_NEW_TICKETS:
        raise HTTPException(status_code=422, detail=f"Propose at most {MAX_NEW_TICKETS} tickets at a time.")
    source = " + ".join(sources)
    lines = [f"- {item.type}: {item.summary}" + (f" (due {item.due})" if item.due else "") for item in tickets]
    serialized = [item.model_dump() for item in tickets]
    if schedule_start is not None:
        for item in serialized[schedule_start:schedule_start + len(schedule_sources)]:
            item["schedule_task_uid"] = schedule_sources[item["summary"]]
    if wbs_start is not None:
        for item in serialized[wbs_start:wbs_start + len(wbs_sources)]:
            item["wbs_item_id"] = wbs_sources[item["summary"]]
    return {
        "tool": "create_jira_tickets",
        "arguments": {"project_key": key, "source": source, "tickets": serialized,
                      "wbs_draft_id": request.wbs_draft_id, "wbs_revision": wbs_revision,
                      "schedule_id": schedule_id},
        "summary": f"Create {len(tickets)} Jira tickets in {key} from {source}:\n" + "\n".join(lines),
    }


def replace_previews(db: Session, user_id: str, project_id: str):
    """Only one set of tickets waits for approval at a time."""
    db.query(AgentAction).filter_by(
        user_id=user_id, project_id=project_id, tool="create_jira_tickets", status="pending"
    ).update({"status": "replaced"})


@project_router.post("/proposals", response_model=AgentActionOut)
def propose_tickets(project_id: str, payload: TicketProposal, db: Session = Depends(get_db),
                    identity: Identity = Depends(get_identity)):
    user = member(db, identity, project_id, {"member", "manager", "admin"})
    proposal = create_proposal(db, project_id, payload)
    replace_previews(db, user.id, project_id)
    action = AgentAction(user_id=user.id, project_id=project_id, **proposal)
    db.add(action)
    db.commit()
    return action


def issue_types(site, email, token, key) -> list[dict]:
    data = jira_get(site, email, token, f"/rest/api/3/issue/createmeta/{key}/issuetypes", {"maxResults": 100})
    return data.get("issueTypes") or data.get("values") or []


def existing_tickets(site, email, token, key) -> dict[str, str]:
    """Summary to key of tickets this app already created, so a retry does not duplicate them."""
    found, page_token = {}, None
    while True:
        params = {"jql": f'project = "{key}" AND labels = {APP_LABEL}', "fields": "summary", "maxResults": 100}
        if page_token:
            params["nextPageToken"] = page_token
        page = jira_get(site, email, token, "/rest/api/3/search/jql", params)
        found.update({item["fields"]["summary"]: item["key"] for item in page.get("issues", [])})
        page_token = page.get("nextPageToken")
        if not page_token or page.get("isLast"):
            return found


def save_wbs_ticket(db: Session, draft_id: str | None, item_id: str | None, issue_key: str, site: str):
    if not draft_id or not item_id:
        return
    draft = db.query(WBSDraft).filter_by(id=draft_id).with_for_update().first()
    if draft is None:
        raise HTTPException(status_code=409, detail=f"Created {issue_key}, but its WBS draft no longer exists.")
    if not any(item["id"] == item_id for item in draft.items):
        raise HTTPException(status_code=409, detail=f"Created {issue_key}, but its WBS item no longer exists.")
    draft.items = [
        {**item, "jira_key": issue_key, "jira_site": site} if item["id"] == item_id else item
        for item in draft.items
    ]
    draft.revision += 1
    try:
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        logger.exception("Could not save WBS link for Jira issue %s", issue_key)
        raise HTTPException(status_code=500, detail=f"Created {issue_key} in Jira, but could not save its WBS link. "
                            "Link it manually on the Risks page.") from error


def save_schedule_ticket(db: Session, project_id: str, schedule_id: str | None, task_uid: int | None,
                         issue_key: str, site: str) -> bool:
    if schedule_id is None or task_uid is None:
        return True
    schedule = db.query(ProjectSchedule).filter_by(
        id=schedule_id, project_id=project_id).with_for_update().populate_existing().first()
    if schedule is None:
        raise HTTPException(status_code=409, detail=f"Created {issue_key}, but its schedule no longer exists.")
    task = next((item for item in schedule.tasks if item["uid"] == task_uid), None)
    if task is None:
        raise HTTPException(status_code=409, detail=f"Created {issue_key}, but its schedule task no longer exists.")
    existing = task.get("jira_link") or {}
    if existing.get("key") and (existing["key"] != issue_key or existing.get("site") != site):
        return False
    schedule.tasks = [
        {**item, "jira_link": {"key": issue_key, "site": site}} if item["uid"] == task_uid else item
        for item in schedule.tasks
    ]
    try:
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        logger.exception("Could not save schedule link for Jira issue %s", issue_key)
        raise HTTPException(status_code=500, detail=f"Created {issue_key} in Jira, but could not save its schedule "
                            "link. Link it manually on the Risks page.") from error
    return True


def create_tickets(db: Session, user: User, project_id: str, arguments: dict) -> str:
    """Runs only after the user approved the proposal."""
    if linked_key(db, project_id) != arguments["project_key"]:
        raise HTTPException(status_code=409, detail="The linked Jira project changed. Create a new Jira preview.")
    schedule_id = arguments.get("schedule_id")
    if schedule_id:
        latest = db.query(ProjectSchedule).filter_by(project_id=project_id).order_by(
            ProjectSchedule.created_at.desc(), ProjectSchedule.id.desc()).first()
        if latest is None or latest.id != schedule_id:
            raise HTTPException(status_code=409, detail="The latest schedule changed. Create a new Jira preview.")
    elif "Project schedule" in (arguments.get("source") or ""):
        raise HTTPException(status_code=409, detail="This schedule preview is outdated. Create a new Jira preview.")
    if arguments.get("wbs_draft_id") and arguments.get("wbs_revision") is not None:
        draft = db.get(WBSDraft, arguments["wbs_draft_id"])
        if draft is None or draft.revision != arguments["wbs_revision"]:
            raise HTTPException(status_code=409, detail="The WBS changed since this preview. Create a new preview.")
    connection, token = credentials(db, user)
    account = (connection.site_url, connection.email, token)
    key = arguments["project_key"]
    created, skipped, preserved, dropped = 0, 0, 0, set()
    try:
        types = issue_types(*account, key)
        by_name = {item["name"].lower(): item["name"] for item in types}
        fallback = by_name.get("task") or next((item["name"] for item in types if not item.get("subtask")), "Task")
        subtask = next((item["name"] for item in types if item.get("subtask")), None)
        keys = existing_tickets(*account, key)
        kinds = {item["summary"]: item["type"] for item in arguments["tickets"]}
        # Parents first, so their children can point to them.
        for ticket in sorted(arguments["tickets"], key=lambda item: {"Epic": 0, "Story": 1}.get(item["type"], 2)):
            if ticket["summary"] in keys:
                skipped += 1
                continue
            fields = {
                "project": {"key": key}, "summary": ticket["summary"],
                "issuetype": {"name": by_name.get(ticket["type"].lower(), fallback)},
                "labels": [APP_LABEL, *ticket["labels"]],
            }
            if ticket["description"]:
                fields["description"] = {"type": "doc", "version": 1, "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": line}]}
                    for line in ticket["description"].splitlines() if line.strip()]}
            if ticket["due"]:
                fields["duedate"] = ticket["due"]
            if ticket["priority"]:
                fields["priority"] = {"name": ticket["priority"]}
            parent = ticket.get("parent") or ticket.get("epic")
            if parent in keys:
                fields["parent"] = {"key": keys[parent]}
                # Jira only allows its sub-task type below a Story.
                if subtask and ticket["type"] == "Task" and kinds.get(parent) in {"Story", "Task"}:
                    fields["issuetype"] = {"name": subtask}
            while True:
                try:
                    keys[ticket["summary"]] = jira_request(
                        "POST", *account, "/rest/api/3/issue", json={"fields": fields})["key"]
                    break
                except JiraError as error:
                    # Some Jira projects do not have every optional field on their create screen.
                    unwanted = {"duedate", "priority", "parent", "labels"} & set(error.fields) & set(fields)
                    if not unwanted:
                        raise
                    for name in unwanted:
                        del fields[name]
                    dropped |= unwanted
            created += 1
            save_wbs_ticket(db, arguments.get("wbs_draft_id"),
                            ticket.get("wbs_item_id"),
                            keys[ticket["summary"]], connection.site_url)
            if not save_schedule_ticket(db, project_id, schedule_id, ticket.get("schedule_task_uid"),
                                        keys[ticket["summary"]], connection.site_url):
                preserved += 1
    except JiraError as error:
        record(db, user, "jira.create", "failed")
        raise HTTPException(status_code=502, detail=f"Created {created} tickets, then stopped. {error}") from error
    record(db, user, "jira.create")
    try:
        connection.issues, connection.truncated = fetch_issues(*account)
        connection.fetched_at = utcnow()
        db.commit()
    except JiraError:
        logger.warning("Tickets were created but the ticket list could not be refreshed")
    result = f"Created {created} tickets in {key}."
    if skipped:
        result += f" Skipped {skipped} that already exist."
    if preserved:
        result += f" Kept {preserved} existing schedule links; review them on the Risks page."
    if dropped:
        result += f" Jira did not accept these fields: {', '.join(sorted(dropped))}."
    return result


@router.get("/projects")
def list_jira_projects(db: Session = Depends(get_db), user: User = Depends(require_session)):
    connection, token = credentials(db, user)
    try:
        data = jira_get(connection.site_url, connection.email, token, "/rest/api/3/project/search", {"maxResults": 100})
    except JiraError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    return [{"key": item["key"], "name": item["name"]} for item in data.get("values", [])]


@router.get("")
def read_jira(db: Session = Depends(get_db), user: User = Depends(require_session)):
    return connection_view(db.get(JiraConnection, user.id))


@router.put("")
def save_jira(payload: JiraConnectionSave, db: Session = Depends(get_db), user: User = Depends(require_session)):
    site = payload.site_url.strip().lower().rstrip("/")
    if not SITE_PATTERN.fullmatch(site):
        raise HTTPException(status_code=422, detail="Use your Jira Cloud address, like https://yourname.atlassian.net")
    connection = db.get(JiraConnection, user.id)
    token = payload.api_token.get_secret_value().strip() if payload.api_token else ""
    same_account = connection is not None and (connection.site_url, connection.email) == (site, payload.email)
    # A stored token is only ever sent to the site and email it was saved for.
    if not token and not same_account:
        raise HTTPException(status_code=422, detail="Enter the API token for this site and email.")
    if token:
        try:
            jira_get(site, payload.email, token, "/rest/api/3/myself")
        except JiraError as error:
            record(db, user, "jira.connect", "failed")
            raise HTTPException(status_code=422, detail=str(error)) from error
        if connection is None:
            connection = JiraConnection(user_id=user.id, issues=[], truncated=False)
            db.add(connection)
        if not same_account:
            connection.issues, connection.fetched_at, connection.truncated = [], None, False
        connection.site_url, connection.email = site, payload.email
        connection.encrypted_token = cipher().encrypt(token.encode()).decode()
        record(db, user, "jira.connect")
    return connection_view(connection)


@router.delete("", status_code=204)
def delete_jira(db: Session = Depends(get_db), user: User = Depends(require_session)):
    db.query(JiraConnection).filter_by(user_id=user.id).delete()
    record(db, user, "jira.disconnect")


@router.post("/refresh")
def refresh_jira(db: Session = Depends(get_db), user: User = Depends(require_session)):
    connection, token = credentials(db, user)
    try:
        issues, truncated = fetch_issues(connection.site_url, connection.email, token)
    except JiraError as error:
        logger.warning("Jira refresh failed: %s", error)
        record(db, user, "jira.refresh", "failed")
        raise HTTPException(status_code=502, detail=str(error)) from error
    connection.issues, connection.truncated, connection.fetched_at = issues, truncated, utcnow()
    record(db, user, "jira.refresh")
    return connection_view(connection)
