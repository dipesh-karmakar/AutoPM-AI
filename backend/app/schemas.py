# @file      schemas.py
# @brief     Defines simple API request and response fields.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

from datetime import datetime
from typing import Literal
from pydantic import AliasChoices, BaseModel, Field, SecretStr, field_validator, model_validator


class OrganizationOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    model_config = {"from_attributes": True}


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)


class UserOut(BaseModel):
    id: str
    identity_subject: str
    display_name: str
    email: str | None
    is_active: bool
    model_config = {"from_attributes": True}


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+$")
    password: SecretStr = Field(max_length=128)

    @field_validator("email")
    @classmethod
    def lower_email(cls, value: str) -> str:
        return value.lower()


class SetupRequest(LoginRequest):
    password: SecretStr = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=200)


class AccountCreate(SetupRequest):
    project_id: str | None = None
    role: str = Field(default="viewer", pattern="^(viewer|member|manager|admin)$")


class ApiTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    customer: str | None = Field(default=None, max_length=200)
    status: str = "ACTIVE"
    confidentiality: str = "INTERNAL"


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    customer: str | None = None
    status: str | None = None
    confidentiality: str | None = None


class ProjectOut(BaseModel):
    id: str
    organization_id: str
    name: str
    customer: str | None
    status: str
    confidentiality: str
    created_at: datetime
    updated_at: datetime
    model_config = {"from_attributes": True}


class MembershipCreate(BaseModel):
    user_id: str
    role: str = Field(pattern="^(viewer|member|manager|admin)$")


class MembershipOut(BaseModel):
    id: str
    user_id: str
    project_id: str
    role: str
    model_config = {"from_attributes": True}


class AuditOut(BaseModel):
    id: str
    organization_id: str | None
    project_id: str | None
    actor_subject: str
    action: str
    target: str
    outcome: str
    request_id: str | None
    details: str | None
    created_at: datetime
    model_config = {"from_attributes": True}


class DocumentOut(BaseModel):
    id: str
    project_id: str
    original_name: str
    mime_type: str
    size_bytes: int
    checksum: str
    version: str
    approval_status: str
    status: str
    created_at: datetime
    model_config = {"from_attributes": True}


class KnowledgeTurn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    answer: str = Field(min_length=1, max_length=1500)


class KnowledgeQuestion(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    operation_id: str | None = Field(default=None, min_length=1, max_length=36)
    allow_external: bool = False
    history: list[KnowledgeTurn] = Field(default_factory=list, max_length=3)

    @field_validator("question", mode="before")
    @classmethod
    def trim_question(cls, value):
        return value.strip() if isinstance(value, str) else value


class KnowledgeSource(BaseModel):
    document_id: str
    document_name: str
    version: str
    approval_status: str
    text: str
    page_number: int | None = None
    citation_number: int = Field(ge=1)
    model_config = {"from_attributes": True}


class KnowledgeAnswer(BaseModel):
    answer: str
    sources: list[KnowledgeSource]
    citation_status: Literal["cited", "uncited", "invalid", "no_matches", "unsupported"]


class ChatTurnOut(BaseModel):
    question: str
    answer: str
    sources: list[KnowledgeSource]
    citation_status: str
    created_at: datetime
    model_config = {"from_attributes": True}


class AgentMessage(BaseModel):
    message: str = Field(min_length=2, max_length=4000)
    model: str = Field(min_length=1, max_length=200)
    operation_id: str | None = Field(default=None, min_length=1, max_length=36)
    allow_external: bool = False


class AgentActionOut(BaseModel):
    id: str
    tool: str
    summary: str
    status: str
    result: str | None
    created_at: datetime
    model_config = {"from_attributes": True}


class AgentReply(BaseModel):
    answer: str
    actions: list[AgentActionOut]


class JiraConnectionSave(BaseModel):
    site_url: str = Field(min_length=1, max_length=255)
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+$")
    api_token: SecretStr | None = Field(default=None, max_length=1000)


class JiraProjectSave(BaseModel):
    # Used inside a Jira query, so only real project keys are allowed.
    project_key: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,49}$")


class TicketDraft(BaseModel):
    summary: str = Field(min_length=1, max_length=255)
    type: Literal["Epic", "Task", "Story", "Bug"] = "Task"
    description: str = Field(default="", max_length=5000)
    due: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    priority: Literal["Highest", "High", "Medium", "Low", "Lowest"] | None = None
    labels: list[str] = Field(default_factory=list, max_length=10)
    parent: str | None = Field(
        default=None, validation_alias=AliasChoices("parent", "epic"),
        description="Summary of the parent in the same proposal: an Epic for a Story, a Story for a Task")

    @field_validator("labels")
    @classmethod
    def labels_without_spaces(cls, values):
        return [value.strip().replace(" ", "-")[:100] for value in values if value.strip()]


class TicketProposal(BaseModel):
    tickets: list[TicketDraft] = Field(default_factory=list, max_length=60)
    from_schedule: bool = False
    wbs_draft_id: str | None = Field(default=None, max_length=36)
    include_risk_tests: bool = False


class AIOperationCreate(BaseModel):
    model: str = Field(min_length=1, max_length=200)


class RiskAnalysisRequest(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    operation_id: str | None = Field(default=None, min_length=1, max_length=36)
    allow_external: bool = False


class ProjectAIProviderUpdate(BaseModel):
    model: str = Field(min_length=1, max_length=180, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
    api_key: SecretStr | None = None


class WBSGenerate(BaseModel):
    scope_document_id: str = Field(min_length=1, max_length=36)
    supporting_document_ids: list[str] = Field(default_factory=list)
    model: str = Field(min_length=1, max_length=200)
    operation_id: str | None = Field(default=None, min_length=1, max_length=36)
    allow_external: bool = False

    @model_validator(mode="after")
    def unique_documents(self):
        ids = [self.scope_document_id, *self.supporting_document_ids]
        if len(set(ids)) != len(ids):
            raise ValueError("Select each document only once")
        return self


class WBSItem(BaseModel):
    id: str = Field(min_length=1, max_length=36)
    parent_id: str | None = Field(default=None, max_length=36)
    title: str = Field(min_length=1)
    description: str = ""
    owner: str = ""
    effort_days: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    dependencies: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    source_ref: str | None = None
    jira_key: str | None = None
    jira_site: str | None = None
    user_edited: bool = False

    @field_validator("title")
    @classmethod
    def nonempty_title(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Title cannot be blank")
        return value

    @field_validator("dependencies")
    @classmethod
    def valid_dependencies(cls, values):
        if any(not value.strip() for value in values):
            raise ValueError("Dependencies must be nonempty")
        return [value.strip() for value in values]


class WBSSave(BaseModel):
    revision: int = Field(ge=1)
    items: list[WBSItem] = Field(min_length=1)

    @model_validator(mode="after")
    def valid_hierarchy(self):
        by_id = {item.id: item for item in self.items}
        if len(by_id) != len(self.items):
            raise ValueError("WBS item IDs must be unique")
        visited = set()
        for item in self.items:
            path = set()
            current = item
            while current.id not in visited:
                if current.id in path:
                    raise ValueError("WBS hierarchy cannot contain cycles")
                path.add(current.id)
                if current.parent_id is None:
                    break
                current = by_id.get(current.parent_id)
                if current is None:
                    raise ValueError("Every WBS parent must exist")
            visited.update(path)
        return self


class WBSDocumentOut(BaseModel):
    id: str
    name: str
    version: str
    approval_status: str
    checksum: str
    role: Literal["scope", "supporting"]
    available: bool


class WBSSourceOut(BaseModel):
    id: str
    document_id: str
    document_name: str
    version: str
    approval_status: str
    page_number: int | None
    available: bool
    text: str | None


class WBSDraftSummary(BaseModel):
    id: str
    project_id: str
    model: str
    import_filename: str | None = None
    revision: int
    created_at: datetime
    updated_at: datetime
    item_count: int
    scope_name: str


class WBSDraftOut(WBSDraftSummary):
    documents: list[WBSDocumentOut]
    sources: list[WBSSourceOut]
    items: list[WBSItem]


class ScheduleDependency(BaseModel):
    uid: int
    task_id: int | None
    name: str | None
    type: str
    lag: str | None
    external: bool


class ScheduleTask(BaseModel):
    uid: int
    task_id: int | None
    parent_uid: int | None
    name: str | None
    wbs: str | None
    start: str | None
    finish: str | None
    duration: str | None
    predecessors: list[ScheduleDependency]
    assignees: str | None
    percent_complete: float | None
    milestone: bool
    summary: bool
    total_slack: str | None
    cost: float | None
    priority: int | None
    wbs_item_id: str | None = None
    wbs_draft_id: str | None = None


class ProjectScheduleSummary(BaseModel):
    id: str
    project_id: str
    import_filename: str
    created_at: datetime
    task_count: int


class ProjectScheduleOut(ProjectScheduleSummary):
    currency: str | None
    tasks: list[ScheduleTask]
