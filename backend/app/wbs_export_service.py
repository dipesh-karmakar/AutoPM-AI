"""Write a WBS draft as Microsoft Project XML with draft dates. No AI is involved."""

import math
import re
from datetime import date, timedelta
from io import BytesIO
from xml.etree import ElementTree

import jpype

from app.wbs_import_service import read_project_file, start_jvm

MAX_DAYS = 3650


def working_day(day: date) -> date:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def add_working_days(day: date, count: int) -> date:
    for _ in range(count):
        day = working_day(day + timedelta(days=1))
    return day


def text(value) -> str:
    return re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(value or ""))


def project_xml(items: list[dict], start: date, name: str, draft_id: str | None = None) -> str:
    """Working days are Monday to Friday; a task starts after the tasks it depends on finish."""
    children = {}
    for item in items:
        children.setdefault(item.get("parent_id"), []).append(item)
    rows, stack = [], [(item, [index]) for index, item in enumerate(children.get(None, []), 1)][::-1]
    while stack:
        item, number = stack.pop()
        rows.append((item, number))
        stack += [(child, [*number, index]) for index, child in enumerate(children.get(item["id"], []), 1)][::-1]
    uids = {item["id"]: uid for uid, (item, _) in enumerate(rows, 1)}
    titles = {item["id"]: item["title"] for item, _ in rows}

    # Dependencies are stored as text: "Epic / Task" (generated) or "Project task 3: Name (FS)" (imported).
    names = {}
    for item, _ in rows:
        root = item
        while root.get("parent_id") in titles:
            root = rows[uids[root["parent_id"]] - 1][0]
        for key in (f'{root["title"]} / {item["title"]}', item["title"]):
            names.setdefault(key.casefold(), item["id"])
    links = {}
    for item, _ in rows:
        if item["id"] in children:
            continue
        for value in item.get("dependencies") or []:
            imported = re.fullmatch(r"Project task \d+: (.*) \([^()]*\)", value)
            other = names.get((imported.group(1) if imported else value).casefold())
            if other and other != item["id"] and other not in children:
                links.setdefault(item["id"], []).append(other)

    dates, visiting, used = {}, set(), {}
    for first, _ in rows:
        pending = [first] if first["id"] not in children else []
        while pending:
            item = pending[-1]
            if item["id"] in dates:
                pending.pop()
                continue
            visiting.add(item["id"])
            before = links.get(item["id"], [])
            # A link back into the current chain is a cycle, so it is ignored.
            waiting = [other for other in before if other not in dates and other not in visiting]
            if waiting:
                pending.append(rows[uids[waiting[0]] - 1][0])
                continue
            used[item["id"]] = [other for other in before if other in dates]
            begin = working_day(start)
            for other in used[item["id"]]:
                begin = max(begin, add_working_days(dates[other][1], 1))
            days = min(max(math.ceil(item.get("effort_days") or 1), 1), MAX_DAYS)
            dates[item["id"]] = (begin, add_working_days(begin, days - 1), days)
            visiting.discard(item["id"])
            pending.pop()
    for item, _ in reversed(rows):
        if item["id"] in children:
            spans = [dates[child["id"]] for child in children[item["id"]]]
            begin, finish = min(span[0] for span in spans), max(span[1] for span in spans)
            days = sum(1 for n in range((finish - begin).days + 1) if (begin + timedelta(n)).weekday() < 5)
            dates[item["id"]] = (begin, finish, days)

    def add(parent, tag, value=None):
        element = ElementTree.SubElement(parent, tag)
        if value is not None:
            element.text = text(value)
        return element

    project = ElementTree.Element("Project", xmlns="http://schemas.microsoft.com/project")
    add(project, "Name", name)
    add(project, "StartDate", f"{working_day(start)}T08:00:00")
    tasks, resources, assignments = add(project, "Tasks"), {}, []
    for item, number in rows:
        uid = uids[item["id"]]
        begin, finish, days = dates[item["id"]]
        code = ".".join(map(str, number))
        task = add(tasks, "Task")
        for tag, value in (("UID", uid), ("ID", uid), ("Name", item["title"]), ("WBS", code),
                           ("OutlineNumber", code), ("OutlineLevel", len(number)),
                           ("Start", f"{begin}T08:00:00"), ("Finish", f"{finish}T17:00:00"),
                           ("Duration", f"PT{days * 8}H0M0S"), ("Summary", int(item["id"] in children)),
                           ("Notes", item.get("description") or "")):
            add(task, tag, value)
        for other in used.get(item["id"], []):
            link = add(task, "PredecessorLink")
            add(link, "PredecessorUID", uids[other])
            add(link, "Type", 1)
        owner = text(item.get("owner")).strip()
        if owner and item["id"] not in children:
            assignments.append((uid, resources.setdefault(owner, len(resources) + 1)))
    resource_list = add(project, "Resources")
    for owner, uid in resources.items():
        resource = add(resource_list, "Resource")
        add(resource, "UID", uid)
        add(resource, "ID", uid)
        add(resource, "Name", owner)
    assignment_list = add(project, "Assignments")
    for index, (task_uid, resource_uid) in enumerate(assignments, 1):
        assignment = add(assignment_list, "Assignment")
        add(assignment, "UID", index)
        add(assignment, "TaskUID", task_uid)
        add(assignment, "ResourceUID", resource_uid)
    provenance = {
        uids[item["id"]]: (item["id"], draft_id, item.get("jira_key"))
        for item, _ in rows
    } if draft_id else {}
    return as_ms_project(ElementTree.tostring(project, encoding="utf-8"), provenance)


def as_ms_project(content: bytes, provenance: dict) -> str:
    """Let MPXJ rewrite the outline with the calendar and defaults MS Project expects."""
    start_jvm()
    try:
        from java.io import ByteArrayOutputStream
        from org.mpxj.mspdi import MSPDIWriter

        document = read_project_file(BytesIO(content), ".xml")
        document.setDefaultCalendar(document.getDefaultCalendar())
        for task in document.getTasks():
            task.setEstimated(False)
            source = provenance.get(int(task.getUniqueID())) if task.getUniqueID() is not None else None
            if source:
                task.setText(1, source[0])
                task.setText(2, source[1])
                if source[2]:
                    task.setText(3, source[2])
        output = ByteArrayOutputStream()
        MSPDIWriter().write(document, output)
        return str(output.toString("UTF-8"))
    finally:
        jpype.java.lang.Thread.detach()
