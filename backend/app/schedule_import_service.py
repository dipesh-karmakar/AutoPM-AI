"""Import Microsoft Project schedules without recalculating their values."""

import math
import os

import jpype

from app.wbs_import_service import check_project_file, read_project_file, start_jvm


def number(value, field):
    if value is None:
        return None
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"The Project file contains an invalid {field} value.")
    return result


def schedule_tasks(project):
    tasks = []
    seen = set()
    for task in project.getTasks():
        if task is None or task.getOutlineLevel() == 0:
            continue
        uid = task.getUniqueID()
        if uid is None or int(uid) in seen:
            raise ValueError("Project tasks must have unique identifiers.")
        uid = int(uid)
        seen.add(uid)
        parent = task.getParentTask()
        parent_uid = parent.getUniqueID() if parent is not None and parent.getOutlineLevel() != 0 else None
        predecessors = []
        for relation in task.getPredecessors() or []:
            predecessor = relation.getPredecessorTask()
            if predecessor is None or predecessor.getUniqueID() is None:
                raise ValueError(f"Project task {task.getID()} has an unavailable predecessor.")
            lag = relation.getLag()
            predecessors.append({
                "uid": int(predecessor.getUniqueID()),
                "task_id": int(predecessor.getID()) if predecessor.getID() is not None else None,
                "name": str(predecessor.getName()) if predecessor.getName() else None,
                "type": str(relation.getType()),
                "lag": str(lag) if lag is not None and float(lag.getDuration()) != 0 else None,
                "external": bool(predecessor.getExternalTask()),
            })
        start, finish = task.getStart(), task.getFinish()
        duration, slack, priority = task.getDuration(), task.getTotalSlack(), task.getPriority()
        assignees = task.getResourceNames()
        if not assignees:
            names = []
            for assignment in task.getResourceAssignments():
                resource = assignment.getResource()
                if resource is not None and resource.getName():
                    names.append(str(resource.getName()))
            assignees = ", ".join(dict.fromkeys(names)) or None
        tasks.append({
            "uid": uid,
            "task_id": int(task.getID()) if task.getID() is not None else None,
            "parent_uid": int(parent_uid) if parent_uid is not None else None,
            "name": str(task.getName()) if task.getName() else None,
            "wbs": str(task.getWBS()) if task.getWBS() else None,
            "start": str(start) if start is not None else None,
            "finish": str(finish) if finish is not None else None,
            "duration": str(duration) if duration is not None else None,
            "predecessors": predecessors,
            "assignees": str(assignees) if assignees else None,
            "percent_complete": number(task.getPercentageComplete(), "percent complete"),
            "milestone": bool(task.getMilestone()),
            "summary": bool(task.getSummary()),
            "total_slack": str(slack) if slack is not None else None,
            "cost": number(task.getCost(), "cost"),
            "priority": int(priority.getValue()) if priority is not None else None,
            "wbs_item_id": str(task.getText(1)) if task.getText(1) else None,
            "wbs_draft_id": str(task.getText(2)) if task.getText(2) else None,
        })
    if not tasks:
        raise ValueError("The Project file does not contain any tasks.")
    if any(task["parent_uid"] is not None and task["parent_uid"] not in seen for task in tasks):
        raise ValueError("A Project task has an unavailable parent.")
    properties = project.getProjectProperties()
    currency = properties.getCurrencyCode() or properties.getCurrencySymbol()
    return tasks, str(currency) if currency else None


def import_schedule(file, filename):
    extension = os.path.splitext(filename)[1].lower()
    if extension not in {".mpp", ".xml"}:
        raise ValueError("Choose a Microsoft Project .mpp or Project XML file.")
    check_project_file(file, extension)
    start_jvm()
    try:
        return schedule_tasks(read_project_file(file, extension))
    finally:
        jpype.java.lang.Thread.detach()
