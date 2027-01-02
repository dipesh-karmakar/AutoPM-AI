"""AI analysis and mitigation suggestions for current project risks."""

from app.ai.graphs.risk_analysis import run_risk_analysis_graph
from app.ai.contracts import WorkflowContext

SEVERITIES = {"high": 0, "medium": 1, "low": 2}


def collect_items(data: dict) -> list[dict]:
    """Open register risks, then ticket and schedule signals not already registered."""
    items = [{
        "ref": f"register:{risk['id']}", **{field: risk[field] or "" for field in (
            "title", "severity", "evidence", "owner", "area", "mitigation")},
        "issue_key": risk["issue_key"],
    } for risk in data["register"] if risk["status"] != "closed"]
    registered = {item["issue_key"] for item in items if item["issue_key"]}
    tickets = {}

    def ticket(key, title, owner, area):
        return tickets.setdefault(key, {
            "ref": f"ticket:{key}", "title": title, "severity": "medium", "evidence": [], "owner": owner,
            "area": area, "mitigation": "", "issue_key": key, "kinds": set(),
        })

    for signal in data["signals"]:
        key = signal["issue_key"]
        if key in registered:
            continue
        item = ticket(key, signal["title"], signal["owner"], signal["area"])
        item["kinds"].add(signal["kind"])
        item["evidence"].append(signal["evidence"])
        if signal["severity"] == "high":
            item["severity"] = "high"
    for row in data["comparisons"]:
        key = row["issue_key"]
        if row["state"] != "overdue" or key in registered:
            continue
        item = ticket(key, row["name"], "", row["area"])
        item["kinds"].add("schedule")
        item["severity"] = "high"
        item["evidence"].append(f"Schedule finish {row['finish'][:10]} has passed and the ticket is not done.")

    unassigned = [key for key, item in tickets.items() if item["kinds"] == {"unassigned"}]
    for key in unassigned:
        del tickets[key]
    if unassigned:
        shown = ", ".join(unassigned[:20]) + (", ..." if len(unassigned) > 20 else "")
        tickets["unassigned"] = {
            "ref": "unassigned", "title": f"{len(unassigned)} open tickets have no assignee", "severity": "medium",
            "evidence": [f"Unassigned: {shown}"], "owner": "", "area": "Resourcing", "mitigation": "",
            "issue_key": None, "kinds": {"unassigned"},
        }
    for item in tickets.values():
        del item["kinds"]
        item["evidence"] = " ".join(item["evidence"])
        items.append(item)
    return sorted(items, key=lambda item: SEVERITIES.get(item["severity"], 1))


def project_context(data: dict) -> dict:
    def count(rows, field):
        result = {}
        for row in rows:
            result[row[field]] = result.get(row[field], 0) + 1
        return result

    return {
        "today": data["today"],
        "jira_last_refreshed": str(data["fetched_at"] or "never"),
        "jira_snapshot_truncated": data["truncated"],
        "jira_ticket_count": len(data["issues"]),
        "ticket_signal_counts": count(data["signals"], "kind"),
        "schedule_task_states": count(data["comparisons"], "state"),
        "registered_risks_by_status": count(data["register"], "status"),
    }


def analyse(
    context: dict, items: list[dict], model: str, progress,
    workflow_context: WorkflowContext | None = None,
) -> None:
    """Delegate graph execution while keeping this module's domain-facing API."""
    run_risk_analysis_graph(context, items, model, progress, workflow_context)
