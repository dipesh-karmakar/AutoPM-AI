"""Read-only Jira Cloud tickets, using each user's own site, email and API token."""

import logging
import os
import re

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.local_auth import require_session
from app.models import AuditEvent, JiraConnection, User, utcnow
from app.schemas import JiraConnectionSave

router = APIRouter(prefix="/api/v1/jira")
logger = logging.getLogger(__name__)
MAX_ISSUES = 2000
FIELDS = "summary,status,issuetype,priority,assignee,project,duedate,updated"
# Jira rejects searches without a restriction.
JQL = 'updated >= "1970-01-01" ORDER BY updated DESC'
SITE_PATTERN = re.compile(r"https://[a-z0-9][a-z0-9-]*\.atlassian\.net")


class JiraError(Exception):
    pass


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


def jira_get(site: str, email: str, token: str, path: str, params: dict | None = None) -> dict:
    try:
        response = httpx.get(f"{site}{path}", params=params, auth=(email, token), timeout=30, trust_env=False)
    except httpx.HTTPError as error:
        raise JiraError("Could not reach Jira. Check the site address and your network.") from error
    if response.status_code != 200:
        reasons = {401: "Jira rejected the email or API token.", 403: "Jira denied access for this account.",
                   404: "Jira site not found.", 429: "Jira's rate limit was reached. Try again later."}
        raise JiraError(reasons.get(response.status_code, f"Jira request failed (HTTP {response.status_code})."))
    try:
        return response.json()
    except ValueError as error:
        raise JiraError("Jira returned an invalid response.") from error


def issue_summary(site: str, issue: dict) -> dict:
    fields = issue.get("fields") or {}

    def name(field, key="name"):
        return (fields.get(field) or {}).get(key) or ""

    category = ((fields.get("status") or {}).get("statusCategory") or {}).get("key")
    return {
        "key": issue["key"], "url": f"{site}/browse/{issue['key']}", "summary": fields.get("summary") or "",
        "status": name("status"), "category": category if category in ("new", "indeterminate", "done") else "new",
        "type": name("issuetype"), "priority": name("priority"), "assignee": name("assignee", "displayName"),
        "project": name("project"), "due": fields.get("duedate"), "updated": fields.get("updated"),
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
    connection = db.get(JiraConnection, user.id)
    if connection is None:
        raise HTTPException(status_code=409, detail="Connect Jira in Settings first.")
    try:
        token = cipher().decrypt(connection.encrypted_token.encode()).decode()
        issues, truncated = fetch_issues(connection.site_url, connection.email, token)
    except InvalidToken as error:
        raise HTTPException(status_code=409, detail="Enter your Jira API token again in Settings.") from error
    except JiraError as error:
        logger.warning("Jira refresh failed: %s", error)
        record(db, user, "jira.refresh", "failed")
        raise HTTPException(status_code=502, detail=str(error)) from error
    connection.issues, connection.truncated, connection.fetched_at = issues, truncated, utcnow()
    record(db, user, "jira.refresh")
    return connection_view(connection)
