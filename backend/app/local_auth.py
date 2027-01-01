"""Email and password sign-in, sessions and personal API tokens."""

import hashlib
import hmac
import secrets
import time
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.access import ensure_user, require_project_role
from app.auth import TOKEN_PREFIX, Identity, get_identity, token_digest
from app.config import settings
from app.database import get_db
from app.models import AccessToken, Membership, User, UserCredential, utcnow, uuid_value
from app.schemas import AccountCreate, ApiTokenCreate, LoginRequest, SetupRequest

router = APIRouter(prefix="/api/v1/auth")
SESSION_HOURS = 12
API_TOKEN_DAYS = 90
MAX_FAILURES = 5
LOCK_SECONDS = 300
LEGACY_SUBJECT = "demo-project-manager"
_failures: dict[str, tuple[int, float]] = {}


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split("$", 1)[0])
    return hmac.compare_digest(hash_password(password, salt), stored)


# Keeps unknown and known emails equally slow.
DUMMY_HASH = hash_password(secrets.token_hex(16))


def issue_token(db: Session, user_id: str, kind: str, name: str, lifetime: timedelta) -> tuple[str, AccessToken]:
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    entry = AccessToken(
        user_id=user_id, kind=kind, name=name, token_hash=token_digest(token), expires_at=utcnow() + lifetime,
    )
    db.add(entry)
    db.commit()
    return token, entry


def require_local_auth():
    if not settings.local_auth:
        raise HTTPException(status_code=403, detail="Password sign-in is disabled")


def require_session(db: Session = Depends(get_db), identity: Identity = Depends(get_identity)) -> User:
    require_local_auth()
    if identity.token_kind != "session":
        raise HTTPException(status_code=403, detail="Sign in to the application to manage accounts and tokens")
    return ensure_user(db, identity)[1]


def add_credential(db: Session, user: User, email: str, password: str, is_admin: bool):
    db.add(UserCredential(user_id=user.id, email=email, password_hash=hash_password(password), is_admin=is_admin))


@router.get("/status")
def status(db: Session = Depends(get_db)):
    mode = "local" if settings.local_auth else "dev" if settings.dev_auth else "oidc"
    return {"mode": mode, "setup_required": mode == "local" and db.query(UserCredential).first() is None}


@router.post("/setup", status_code=201)
def setup(payload: SetupRequest, db: Session = Depends(get_db)):
    """Create the first administrator, who takes over existing development data."""
    require_local_auth()
    if db.query(UserCredential).first() is not None:
        raise HTTPException(status_code=409, detail="The administrator account already exists")
    user = db.query(User).filter_by(identity_subject=LEGACY_SUBJECT).first()
    if user is None:
        _, user = ensure_user(db, Identity(f"local:{uuid_value()}", payload.display_name, payload.email))
    user.display_name, user.email = payload.display_name, payload.email
    add_credential(db, user, payload.email, payload.password.get_secret_value(), True)
    db.commit()
    return {"status": "ok"}


@router.post("/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    require_local_auth()
    count, since = _failures.get(payload.email, (0, 0.0))
    if count >= MAX_FAILURES and time.monotonic() - since < LOCK_SECONDS:
        raise HTTPException(status_code=429, detail="Too many failed sign-ins. Try again in a few minutes.")
    credential = db.query(UserCredential).filter_by(email=payload.email).first()
    valid = password_matches(
        payload.password.get_secret_value(), credential.password_hash if credential else DUMMY_HASH
    )
    user = db.get(User, credential.user_id) if credential and valid else None
    if user is None or not user.is_active:
        if len(_failures) > 10000:
            _failures.clear()
        _failures[payload.email] = (count % MAX_FAILURES + 1, time.monotonic())
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    _failures.pop(payload.email, None)
    token, _ = issue_token(db, user.id, "session", "Web sign-in", timedelta(hours=SESSION_HOURS))
    return {"token": token}


@router.post("/logout", status_code=204)
def logout(authorization: str = Header(default=""), db: Session = Depends(get_db)):
    db.query(AccessToken).filter_by(token_hash=token_digest(authorization.removeprefix("Bearer "))).delete()
    db.commit()


@router.get("/account")
def account(db: Session = Depends(get_db), user: User = Depends(require_session)):
    credential = db.get(UserCredential, user.id)
    return {"email": credential.email, "display_name": user.display_name, "is_admin": credential.is_admin}


@router.post("/users", status_code=201)
def create_account(payload: AccountCreate, db: Session = Depends(get_db), user: User = Depends(require_session)):
    if not db.get(UserCredential, user.id).is_admin:
        raise HTTPException(status_code=403, detail="Only the administrator can add users")
    if payload.project_id:
        require_project_role(payload.project_id, {"admin"}, db, Identity(user.identity_subject, "", None))
    if db.query(UserCredential).filter_by(email=payload.email).first():
        raise HTTPException(status_code=409, detail="A user with this email already exists")
    account_user = User(
        organization_id=user.organization_id, identity_subject=f"local:{uuid_value()}",
        display_name=payload.display_name, email=payload.email,
    )
    db.add(account_user)
    try:
        db.flush()
        add_credential(db, account_user, payload.email, payload.password.get_secret_value(), False)
        if payload.project_id:
            db.add(Membership(user_id=account_user.id, project_id=payload.project_id, role=payload.role))
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="A user with this email already exists") from error
    return {"id": account_user.id}


@router.get("/tokens")
def list_tokens(db: Session = Depends(get_db), user: User = Depends(require_session)):
    entries = db.query(AccessToken).filter_by(user_id=user.id, kind="api").order_by(AccessToken.created_at.desc())
    return [{"id": item.id, "name": item.name, "expires_at": item.expires_at} for item in entries]


@router.post("/tokens", status_code=201)
def create_token(payload: ApiTokenCreate, db: Session = Depends(get_db), user: User = Depends(require_session)):
    token, entry = issue_token(db, user.id, "api", payload.name, timedelta(days=API_TOKEN_DAYS))
    return {"id": entry.id, "name": entry.name, "expires_at": entry.expires_at, "token": token}


@router.delete("/tokens/{token_id}", status_code=204)
def delete_token(token_id: str, db: Session = Depends(get_db), user: User = Depends(require_session)):
    if not db.query(AccessToken).filter_by(id=token_id, user_id=user.id, kind="api").delete():
        raise HTTPException(status_code=404, detail="Token not found")
    db.commit()
