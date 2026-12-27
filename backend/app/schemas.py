# @file      schemas.py
# @brief     Defines simple API request and response fields.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, field_validator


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
