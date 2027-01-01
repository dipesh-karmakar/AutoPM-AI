"""Project risk register and deterministic signals from schedule and Jira snapshots."""

from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.access import require_project_role
from app.ai_operations import is_active
from app.auth import Identity, get_identity
from app.database import get_db
from app.models import (
    JiraConnection, JiraProjectLink, ProjectRisk, ProjectRiskAnalysis, ProjectSchedule, WBSDraft,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/risks")
ROLES = {"viewer", "member", "manager", "admin"}
EDIT_ROLES = {"member", "manager", "admin"}


class RiskInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    severity: Literal["high", "medium", "low"] = "medium"
    evidence: str = Field(default="", max_length=5000)
    owner: str = Field(default="", max_length=255)
    mitigation: str = Field(default="", max_length=5000)
    status: Literal["open", "monitoring", "closed"] = "open"
    area: str = Field(default="", max_length=255)
    issue_key: str | None = Field(default=None, max_length=64)

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value):
        if not value.strip():
            raise ValueError("Title cannot be blank")
        return value.strip()


class ScheduleLinkInput(BaseModel):
    issue_key: str | None = Field(default=None, max_length=64)


def risk_view(risk: ProjectRisk) -> dict:
    return {field: getattr(risk, field) for field in (
        "id", "title", "severity", "evidence", "owner", "mitigation", "status", "area", "issue_key",
        "created_at", "updated_at",
    )}


def parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except (TypeError, ValueError):
        return None


def compare_schedule(db, project_id, schedule, connection, issues, today):
    if not schedule:
        return []
    drafts = {
        draft.id: {item["id"]: item for item in draft.items}
        for draft in db.query(WBSDraft).filter_by(project_id=project_id).all()
    }
    by_issue = {issue["key"]: issue for issue in issues}
    by_uid = {task["uid"]: task for task in schedule.tasks}
    rows = []
    for task in schedule.tasks:
        if task.get("summary"):
            continue
        root, seen = task, set()
        while root.get("parent_uid") in by_uid and root["uid"] not in seen:
            seen.add(root["uid"])
            root = by_uid[root["parent_uid"]]
        item = drafts.get(task.get("wbs_draft_id"), {}).get(task.get("wbs_item_id"))
        manual = task.get("jira_link")
        source = manual if manual is not None else {
            "key": item.get("jira_key"), "site": item.get("jira_site"),
        } if item else None
        issue_key = source.get("key") if source and connection and source.get("site") == connection.site_url else None
        issue = by_issue.get(issue_key)
        finish = parse_date(task.get("finish"))
        state = "unknown"
        if issue and issue.get("category") == "done":
            state = "complete"
        elif issue and issue.get("category") in {"new", "indeterminate"} and finish:
            state = "overdue" if finish < today else "due_soon" if finish <= today + timedelta(days=7) else "on_track"
        rows.append({
            "uid": task["uid"], "name": task.get("name"), "area": root.get("name") or "",
            "finish": task.get("finish"), "milestone": task.get("milestone", False),
            "issue_key": issue_key, "jira_status": issue.get("status") if issue else None, "state": state,
        })
    return rows


def signals(issues, comparisons, today):
    results = []
    areas = {row["issue_key"]: row["area"] for row in comparisons if row["issue_key"]}
    for issue in issues:
        if issue.get("category") not in {"new", "indeterminate"}:
            continue
        due = parse_date(issue.get("due"))
        key = issue["key"]
        checks = [
            ("overdue", bool(due and due < today), "high", f"Due {due} and not complete."),
            ("upcoming", bool(due and today <= due <= today + timedelta(days=7)), "medium",
             f"Due {due} within seven days."),
            ("blocked", "blocked" in {str(label).casefold() for label in issue.get("labels", [])}
             or issue.get("status", "").casefold() == "blocked", "high", "Jira status or label is blocked."),
            ("unassigned", not issue.get("assignee"), "medium", "Jira ticket has no assignee."),
        ]
        for kind, applies, severity, evidence in checks:
            if applies:
                results.append({
                    "id": f"{key}:{kind}", "kind": kind, "severity": severity, "issue_key": key,
                    "title": issue.get("summary", ""), "evidence": evidence,
                    "owner": issue.get("assignee") or "", "area": areas.get(key, "Jira"),
                })
    return results


@router.get("")
def read_risks(project_id: str, db: Session = Depends(get_db), identity: Identity = Depends(get_identity)):
    user, _ = require_project_role(project_id, ROLES, db, identity)
    connection = db.get(JiraConnection, user.id)
    link = db.get(JiraProjectLink, project_id)
    issues = [issue for issue in (connection.issues or [])
              if issue["key"].rsplit("-", 1)[0] == link.project_key] if connection and link else []
    schedule = db.query(ProjectSchedule).filter_by(project_id=project_id).order_by(
        ProjectSchedule.created_at.desc(), ProjectSchedule.id.desc()).first()
    today = date.today()
    comparisons = compare_schedule(db, project_id, schedule, connection, issues, today)
    records = db.query(ProjectRisk).filter_by(project_id=project_id).order_by(ProjectRisk.created_at.desc()).all()
    return {
        "today": today.isoformat(), "connected": connection is not None, "project_key": link.project_key if link else None,
        "fetched_at": connection.fetched_at if connection else None,
        "truncated": connection.truncated if connection else False,
        "schedule": {"id": schedule.id, "name": schedule.import_filename} if schedule else None,
        "signals": signals(issues, comparisons, today), "comparisons": comparisons,
        "issues": [{"key": issue["key"], "summary": issue.get("summary", "")} for issue in issues],
        "register": [risk_view(record) for record in records],
    }


def analysis_view(record: ProjectRiskAnalysis | None) -> dict | None:
    if record is None:
        return None
    status = record.status
    if status == "running" and not is_active(record.operation_id):
        status = "interrupted"
    return {
        "status": status, "operation_id": record.operation_id, "model": record.model,
        "updated_at": record.updated_at, **record.result,
    }


@router.get("/analysis")
def read_analysis(project_id: str, db: Session = Depends(get_db), identity: Identity = Depends(get_identity)):
    user, _ = require_project_role(project_id, ROLES, db, identity)
    return {"analysis": analysis_view(db.get(ProjectRiskAnalysis, (project_id, user.id)))}


@router.put("/schedules/{schedule_id}/tasks/{uid}/link")
def link_schedule_task(project_id: str, schedule_id: str, uid: int, payload: ScheduleLinkInput,
                       db: Session = Depends(get_db), identity: Identity = Depends(get_identity)):
    user, _ = require_project_role(project_id, EDIT_ROLES, db, identity)
    schedule = db.query(ProjectSchedule).filter_by(
        project_id=project_id, id=schedule_id).with_for_update().first()
    if schedule is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    if not any(task["uid"] == uid and not task.get("summary") for task in schedule.tasks):
        raise HTTPException(status_code=404, detail="Schedule task not found")
    connection = db.get(JiraConnection, user.id)
    project_link = db.get(JiraProjectLink, project_id)
    if payload.issue_key:
        if not connection or not project_link:
            raise HTTPException(status_code=409, detail="Connect and link Jira first.")
        if not any(issue["key"] == payload.issue_key and
                   issue["key"].rsplit("-", 1)[0] == project_link.project_key
                   for issue in connection.issues or []):
            raise HTTPException(status_code=422, detail="Choose a ticket from this project's Jira snapshot.")
        link = {"key": payload.issue_key, "site": connection.site_url}
    else:
        link = {"key": None, "site": connection.site_url if connection else None}
    schedule.tasks = [{**task, "jira_link": link} if task["uid"] == uid else task for task in schedule.tasks]
    db.commit()
    return {"status": "saved"}


@router.post("", status_code=201)
def create_risk(project_id: str, payload: RiskInput, db: Session = Depends(get_db),
                identity: Identity = Depends(get_identity)):
    require_project_role(project_id, EDIT_ROLES, db, identity)
    risk = ProjectRisk(project_id=project_id, **payload.model_dump())
    db.add(risk)
    db.commit()
    db.refresh(risk)
    return risk_view(risk)


@router.put("/{risk_id}")
def update_risk(project_id: str, risk_id: str, payload: RiskInput, db: Session = Depends(get_db),
                identity: Identity = Depends(get_identity)):
    require_project_role(project_id, EDIT_ROLES, db, identity)
    risk = db.query(ProjectRisk).filter_by(project_id=project_id, id=risk_id).first()
    if risk is None:
        raise HTTPException(status_code=404, detail="Risk not found")
    for field, value in payload.model_dump().items():
        setattr(risk, field, value)
    db.commit()
    db.refresh(risk)
    return risk_view(risk)
