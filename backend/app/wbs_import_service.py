"""Import spreadsheet and Microsoft Project tasks as editable WBS items."""

import math
import os
import re
import shutil
import tempfile
import threading
import uuid
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import jpype
import jpype.imports
import mpxj  # Registers MPXJ's Java classpath before starting the JVM.
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from app.schemas import WBSSave


_jvm_lock = threading.Lock()


def new_item(title, parent_id=None, description="", owner="", effort_days=None, dependencies=None):
    return {
        "id": str(uuid.uuid4()), "parent_id": parent_id, "title": title,
        "description": description, "owner": owner, "effort_days": effort_days,
        "dependencies": dependencies or [], "source_ids": [], "source_ref": None, "user_edited": False,
    }


def spreadsheet_items(file):
    try:
        workbook = load_workbook(file, read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, KeyError, ValueError, OSError, ParseError) as error:
        raise ValueError("The Excel workbook could not be read. Use a valid .xlsx file.") from error
    try:
        sheets = [sheet for sheet in workbook.worksheets if sheet.sheet_state == "visible"]
        if not sheets:
            raise ValueError("The Excel workbook has no visible worksheet.")
        rows = sheets[0].iter_rows()
        header_cells = next(rows, None)
        if header_cells is None:
            raise ValueError("The Excel worksheet is empty.")
        headers = [cell.value for cell in header_cells]
        aliases = {
            "title": {"title", "name", "task name"},
            "task_id": {"id", "task id"},
            "code": {"wbs", "wbs code", "outline number"},
            "level": {"outline level", "level"},
            "description": {"description", "notes"},
            "owner": {"owner", "resource names", "assigned to"},
            "effort": {"effort", "effort days", "effort (person-days)", "work (person-days)"},
            "dependencies": {"dependencies", "predecessors"},
        }
        columns = {}
        for index, value in enumerate(headers):
            name = re.sub(r"\s+", " ", str(value or "").strip().lower())
            for field, names in aliases.items():
                if name in names:
                    if field in columns:
                        raise ValueError(f"The Excel worksheet has multiple {field} columns.")
                    columns[field] = index
        if "title" not in columns:
            raise ValueError("The first row must contain a Title, Name, or Task Name column.")
        if "code" in columns and "level" in columns:
            raise ValueError("Use either a WBS code column or an Outline Level column, not both.")

        def cell(row, field):
            index = columns.get(field)
            return row[index].value if index is not None and index < len(row) else None

        def text(value):
            return "" if value is None else str(value).strip()

        items = []
        codes = {}
        pending_parents = []
        levels = {}
        for row_number, row in enumerate(rows, start=2):
            if any(row[index].data_type == "f" for index in columns.values() if index < len(row)):
                raise ValueError(f"Excel row {row_number} contains a formula. Replace formulas with values before import.")
            values = [cell(row, field) for field in columns]
            if all(not text(value) for value in values):
                continue
            title = cell(row, "title")
            if title is None or not str(title).strip():
                raise ValueError(f"Excel row {row_number} has data but no task name.")
            effort = cell(row, "effort")
            if effort is not None and str(effort).strip():
                try:
                    effort = float(effort)
                except (TypeError, ValueError) as error:
                    raise ValueError(f"Excel row {row_number} has an invalid person-day effort.") from error
                if not math.isfinite(effort) or effort < 0:
                    raise ValueError(f"Excel row {row_number} has an invalid person-day effort.")
            else:
                effort = None
            dependencies = [
                value.strip() for value in re.split(r"[\n,;]+", text(cell(row, "dependencies")))
                if value.strip()
            ]
            item = new_item(
                str(title).strip(), description=text(cell(row, "description")),
                owner=text(cell(row, "owner")), effort_days=effort, dependencies=dependencies,
            )
            references = [f"Task {text(cell(row, 'task_id'))}"] if text(cell(row, "task_id")) else []
            if "code" in columns:
                value = cell(row, "code")
                if isinstance(value, float) and not value.is_integer():
                    raise ValueError(f"Excel row {row_number}: format dotted WBS codes as text.")
                code = text(int(value) if isinstance(value, float) else value)
                if not re.fullmatch(r"\d+(?:\.\d+)*", code):
                    raise ValueError(f"Excel row {row_number} needs a dotted numeric WBS code.")
                if code in codes:
                    raise ValueError(f"Excel row {row_number} has duplicate WBS code {code}.")
                codes[code] = item["id"]
                references.append(f"WBS {code}")
                pending_parents.append((item, code.rpartition(".")[0], row_number))
            elif "level" in columns:
                value = cell(row, "level")
                try:
                    level = int(value)
                    if isinstance(value, bool) or float(value) != level or level < 1:
                        raise ValueError
                except (TypeError, ValueError) as error:
                    raise ValueError(f"Excel row {row_number} needs an integer outline level of at least 1.") from error
                if level > 1 and level - 1 not in levels:
                    raise ValueError(f"Excel row {row_number} has no parent at outline level {level - 1}.")
                item["parent_id"] = levels.get(level - 1)
                levels = {key: value for key, value in levels.items() if key < level}
                levels[level] = item["id"]
            item["source_ref"] = " / ".join(references) if references else f"Excel row {row_number}"
            items.append(item)
        for item, parent, row_number in pending_parents:
            if parent:
                if parent not in codes:
                    raise ValueError(f"Excel row {row_number} refers to missing parent WBS code {parent}.")
                item["parent_id"] = codes[parent]
        return items
    finally:
        workbook.close()


def start_jvm():
    if not jpype.isJVMStarted():
        with _jvm_lock:
            if not jpype.isJVMStarted():
                jpype.startJVM(convertStrings=True)


def check_project_file(file, extension):
    if extension == ".xml":
        try:
            root = ElementTree.parse(file, forbid_dtd=True, forbid_entities=True, forbid_external=True).getroot()
        except (DefusedXmlException, ParseError) as error:
            raise ValueError("The Project XML is invalid or contains prohibited XML declarations.") from error
        if root.tag != "{http://schemas.microsoft.com/project}Project":
            raise ValueError("Choose a Microsoft Project XML export.")
        file.seek(0)
    else:
        signature = file.read(8)
        file.seek(0)
        if signature != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise ValueError("The file is not a valid native Microsoft Project .mpp file.")


def project_items(file, extension):
    check_project_file(file, extension)
    start_jvm()
    try:
        return read_project_items(file, extension)
    finally:
        jpype.java.lang.Thread.detach()


def read_project_file(file, extension):
    from java.io import FileInputStream
    from org.mpxj.mpp import MPPReader
    from org.mpxj.mspdi import MSPDIReader

    with tempfile.NamedTemporaryFile(suffix=extension) as temporary:
        shutil.copyfileobj(file, temporary)
        temporary.flush()
        stream = FileInputStream(temporary.name)
        try:
            reader = MPPReader() if extension == ".mpp" else MSPDIReader()
            project = reader.read(stream)
        except jpype.JException as error:
            raise ValueError("The Project file could not be read. Check that it is valid and accessible.") from error
        finally:
            stream.close()
    if project is None:
        raise ValueError("The Project file could not be read.")
    return project


def read_project_items(file, extension):
    from org.mpxj import TimeUnit

    project = read_project_file(file, extension)

    tasks = []
    task_ids = {}
    for task in project.getTasks():
        if task is None or task.getOutlineLevel() == 0:
            continue
        title = task.getName()
        if not title or not title.strip():
            work = task.getWork()
            if (task.getChildTasks() or task.getPredecessors() or task.getResourceNames() or task.getNotes()
                    or (work is not None and float(work.getDuration()) != 0)):
                raise ValueError(f"Project task {task.getID()} has data or children but no name.")
            continue
        unique_id = task.getUniqueID()
        if unique_id is None or int(unique_id) in task_ids:
            raise ValueError("Project tasks must have unique identifiers.")
        work = task.getWork()
        effort = float(work.convertUnits(TimeUnit.DAYS, project.getProjectProperties()).getDuration()) if work is not None else None
        dependencies = []
        for relation in task.getPredecessors() or []:
            predecessor = relation.getPredecessorTask()
            if predecessor is None:
                raise ValueError(f"Project task {task.getID()} has an unavailable predecessor.")
            lag = relation.getLag()
            detail = str(relation.getType())
            if lag is not None and float(lag.getDuration()) != 0:
                detail += f", lag {lag}"
            dependencies.append(f"Project task {predecessor.getID()}: {predecessor.getName()} ({detail})")
        item = new_item(
            title.strip(), description=(task.getNotes() or "").strip(),
            owner=(task.getResourceNames() or "").strip(), effort_days=effort, dependencies=dependencies,
        )
        number = task.getID()
        code = task.getWBS()
        item["source_ref"] = f"Task {number}" if number is not None else f"Task UID {unique_id}"
        if code:
            item["source_ref"] += f" / WBS {code}"
        task_ids[int(unique_id)] = item["id"]
        tasks.append((task, item))
    for task, item in tasks:
        parent = task.getParentTask()
        if parent is not None and parent.getOutlineLevel() != 0:
            parent_id = parent.getUniqueID()
            if parent_id is None or int(parent_id) not in task_ids:
                raise ValueError(f"Project task {task.getID()} has an unavailable parent.")
            item["parent_id"] = task_ids[int(parent_id)]
    return [item for _, item in tasks]


def import_wbs(file, filename):
    extension = os.path.splitext(filename)[1].lower()
    if extension == ".xlsx":
        try:
            items = spreadsheet_items(file)
        except (BadZipFile, InvalidFileException, KeyError, OSError, ParseError, DefusedXmlException) as error:
            raise ValueError("The Excel workbook could not be read. Use a valid .xlsx file.") from error
    elif extension in {".mpp", ".xml"}:
        items = project_items(file, extension)
    else:
        raise ValueError("Choose an Excel .xlsx, Microsoft Project .mpp, or Project XML file.")
    if not items:
        raise ValueError("No named WBS tasks were found in the selected file.")
    return [item.model_dump() for item in WBSSave(revision=1, items=items).items]
