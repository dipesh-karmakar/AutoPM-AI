# @file      access.py
# @brief     Checks user identity and project role permissions.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.auth import Identity, get_identity
from app.database import get_db
from app.models import Membership, Organization, Project, User


def ensure_user(db: Session, identity: Identity) -> tuple[Organization, User]:
    user = db.query(User).filter(User.identity_subject == identity.subject).first()
    organization = db.query(Organization).filter(Organization.name == "Default Organization").first()
    if organization is None:
        organization = Organization(name="Default Organization")
        db.add(organization)
        db.flush()
    if user is None:
        user = User(
            organization_id=organization.id,
            identity_subject=identity.subject,
            display_name=identity.name,
            email=identity.email,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return organization, user


def require_project_role(
    project_id: str,
    allowed_roles: set[str],
    db: Session,
    identity: Identity,
) -> tuple[User, Membership]:
    _, user = ensure_user(db, identity)
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    membership = (
        db.query(Membership)
        .filter(Membership.project_id == project_id, Membership.user_id == user.id)
        .first()
    )
    if membership is None or membership.role not in allowed_roles:
        raise HTTPException(status_code=403, detail="Insufficient project permission")
    return user, membership
