"""WBS drafts saved as Project XML can be imported as schedules."""

from datetime import date
from io import BytesIO
from xml.etree import ElementTree

from app.schedule_import_service import import_schedule
from app.wbs_export_service import project_xml


def test_export_has_one_valid_default_calendar():
    content = project_xml([{"id": "1", "parent_id": None, "title": "Task"}], date(2027, 1, 4), "Plan")
    root = ElementTree.fromstring(content)
    ns = {"p": "http://schemas.microsoft.com/project"}
    calendars = root.findall("p:Calendars/p:Calendar", ns)
    assert len(calendars) == 1
    calendar = calendars[0]
    assert calendar.findtext("p:Name", namespaces=ns) == "Standard"
    assert calendar.findtext("p:UID", namespaces=ns) == root.findtext("p:CalendarUID", namespaces=ns)
    weekdays = calendar.findall("p:WeekDays/p:WeekDay", ns)
    assert {day.findtext("p:DayType", namespaces=ns): day.findtext("p:DayWorking", namespaces=ns)
            for day in weekdays} == {
                "1": "0", "2": "1", "3": "1", "4": "1", "5": "1", "6": "1", "7": "0",
            }


def test_saved_wbs_imports_as_schedule():
    items = [
        {"id": "e", "parent_id": None, "title": "Epic"},
        {"id": "s", "parent_id": "e", "title": "Story"},
        {"id": "a", "parent_id": "s", "title": "Build", "effort_days": 2, "owner": "Asha",
         "dependencies": ["Epic / Test"]},
        {"id": "b", "parent_id": "s", "title": "Test", "dependencies": ["Epic / Build"]},
    ]
    # 2027-01-01 is a Friday. The two tasks depend on each other, so one link is ignored.
    items[2]["jira_key"] = "ABC-12"
    content = project_xml(items, date(2027, 1, 1), "Plan", "draft-1")
    tasks, _ = import_schedule(BytesIO(content.encode()), "plan.xml")
    by_name = {task["name"]: task for task in tasks}
    assert by_name["Story"]["parent_uid"] == by_name["Epic"]["uid"] and by_name["Epic"]["summary"]
    assert by_name["Test"]["start"].startswith("2027-01-01")
    assert by_name["Build"]["start"].startswith("2027-01-04")
    assert by_name["Build"]["finish"].startswith("2027-01-05")
    assert [link["uid"] for link in by_name["Build"]["predecessors"]] == [by_name["Test"]["uid"]]
    assert by_name["Build"]["assignees"] == "Asha"
    assert by_name["Build"]["wbs_draft_id"] == "draft-1"
    assert by_name["Build"]["wbs_item_id"] == "a"
