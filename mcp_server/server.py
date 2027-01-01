"""MCP server that calls the AutoPM-AI API as the token's owner."""

import os
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

API_URL = os.environ.get("AUTOPM_API_URL", "http://backend:8000")
server = MCPServer("AutoPM-AI")


def segment(value: str) -> str:
    if value in ("", ".", ".."):
        raise ToolError("Invalid identifier")
    return quote(value, safe="")


async def call(ctx: Context, method: str, path: str, **kwargs) -> Any:
    authorization = (ctx.headers or {}).get("authorization", "")
    if not authorization.startswith("Bearer apm_"):
        raise ToolError("Send your AutoPM-AI token as 'Authorization: Bearer apm_...'.")
    async with httpx.AsyncClient(base_url=API_URL, timeout=180, trust_env=False) as client:
        response = await client.request(
            method, f"/api/v1{path}", headers={"Authorization": authorization}, **kwargs
        )
    if response.is_error:
        raise ToolError(f"AutoPM-AI returned HTTP {response.status_code}: {response.text[:500]}")
    return response.json() if response.content else None


def project_path(project_id: str) -> str:
    return f"/projects/{segment(project_id)}"


@server.tool()
async def list_projects(ctx: Context) -> list[dict]:
    """List your projects."""
    return await call(ctx, "GET", "/projects")


@server.tool()
async def create_project(ctx: Context, name: str, customer: str | None = None) -> dict:
    """Create a project."""
    return await call(ctx, "POST", "/projects", json={"name": name, "customer": customer})


@server.tool()
async def update_project(
    ctx: Context, project_id: str, name: str | None = None, customer: str | None = None, status: str | None = None
) -> dict:
    """Change a project's name, customer or status."""
    changes = {key: value for key, value in {"name": name, "customer": customer, "status": status}.items()
               if value is not None}
    return await call(ctx, "PATCH", project_path(project_id), json=changes)


@server.tool()
async def list_documents(ctx: Context, project_id: str) -> list[dict]:
    """List a project's documents."""
    return await call(ctx, "GET", f"{project_path(project_id)}/documents")


@server.tool()
async def search_documents(ctx: Context, project_id: str, query: str) -> dict:
    """Search the text of a project's documents."""
    return await call(ctx, "GET", f"{project_path(project_id)}/documents/search", params={"q": query})


@server.tool()
async def add_text_document(ctx: Context, project_id: str, filename: str, text: str) -> dict:
    """Upload text as a new .txt project document."""
    if not filename.lower().endswith(".txt"):
        filename += ".txt"
    return await call(
        ctx, "POST", f"{project_path(project_id)}/documents",
        files={"file": (filename, text.encode(), "text/plain")},
    )


@server.tool()
async def list_wbs_drafts(ctx: Context, project_id: str) -> list[dict]:
    """List a project's WBS drafts."""
    return await call(ctx, "GET", f"{project_path(project_id)}/wbs/drafts")


@server.tool()
async def get_wbs_draft(ctx: Context, project_id: str, draft_id: str) -> dict:
    """Read a WBS draft."""
    return await call(ctx, "GET", f"{project_path(project_id)}/wbs/drafts/{segment(draft_id)}")


@server.tool()
async def save_wbs_draft(ctx: Context, project_id: str, draft_id: str, revision: int, items: list[dict]) -> dict:
    """Replace a WBS draft's items. Read the draft first and send its current revision."""
    return await call(
        ctx, "PUT", f"{project_path(project_id)}/wbs/drafts/{segment(draft_id)}",
        json={"revision": revision, "items": items},
    )


@server.tool()
async def list_schedules(ctx: Context, project_id: str) -> list[dict]:
    """List imported schedule versions, newest first."""
    return await call(ctx, "GET", f"{project_path(project_id)}/schedules")


@server.tool()
async def get_schedule(ctx: Context, project_id: str, schedule_id: str) -> dict:
    """Read an imported schedule and its tasks."""
    return await call(ctx, "GET", f"{project_path(project_id)}/schedules/{segment(schedule_id)}")


@server.tool()
async def get_jira_tickets(ctx: Context, project_id: str) -> dict:
    """Read the project's Jira tickets, as last refreshed by you."""
    return await call(ctx, "GET", f"{project_path(project_id)}/jira")


@server.tool()
async def propose_jira_tickets(
    ctx: Context, project_id: str, tickets: list[dict] | None = None, from_schedule: bool = False,
    include_risk_tests: bool = False, wbs_draft_id: str | None = None,
) -> dict:
    """Propose new Jira tickets. Nothing is created until you approve the proposal in the AutoPM-AI app.

    Each ticket has summary, and optionally type (Epic, Task, Story, Bug), description, due (YYYY-MM-DD),
    priority (Highest to Lowest), labels, and parent (summary of another ticket in the same proposal:
    an Epic for a Story, a Story for a Task).
    """
    return await call(ctx, "POST", f"{project_path(project_id)}/jira/proposals", json={
        "tickets": tickets or [], "from_schedule": from_schedule, "include_risk_tests": include_risk_tests,
        "wbs_draft_id": wbs_draft_id,
    })


if __name__ == "__main__":
    server.run(
        "streamable-http", host="0.0.0.0", port=8001, stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:8001", "localhost:8001", "mcp:8001"],
        ),
    )
