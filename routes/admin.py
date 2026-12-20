from contextlib import contextmanager
import logging
import threading

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import get_db
from models.models import Admin, addMember
from schemas.admin import AdminLoginRequest, AdminSetupRequest

from auth.password import hash_password, verify_password
from auth.jwt import create_access_token
from auth.dependencies import get_current_admin
from services.archive import permanently_delete_member


logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/admin",
    tags=["Admin"]
)

ADMIN_EXISTS_MESSAGE = (
    "An administrator account already exists. Please sign in instead."
)
SETUP_LOCK_KEY = 0x5A4D494E
_SETUP_THREAD_LOCK = threading.Lock()


def _admin_exists(db: Session) -> bool:
    return db.query(Admin.id).first() is not None


@contextmanager
def _setup_guard(db: Session):
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": SETUP_LOCK_KEY},
        )
        yield
        return

    _SETUP_THREAD_LOCK.acquire()
    try:
        yield
    finally:
        _SETUP_THREAD_LOCK.release()


@router.get("/setup-status")
def admin_setup_status(
    db: Session = Depends(get_db)
):
    exists = _admin_exists(db)
    return {
        "success": True,
        "admin_exists": exists,
        "setup_required": not exists,
    }


@router.post("/setup", status_code=status.HTTP_201_CREATED)
def setup_first_admin(
    payload: AdminSetupRequest,
    db: Session = Depends(get_db)
):
    try:
        with _setup_guard(db):
            if _admin_exists(db):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=ADMIN_EXISTS_MESSAGE,
                )

            username = payload.username
            email = str(payload.email).strip().lower()

            conflict = (
                db.query(Admin)
                .filter(
                    (Admin.username == username) |
                    (Admin.email == email)
                )
                .first()
            )
            if conflict:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=ADMIN_EXISTS_MESSAGE,
                )

            password_hash, salt = hash_password(payload.password)
            admin = Admin(
                name=payload.name,
                username=username,
                email=email,
                salt=salt,
                password_hash=password_hash,
            )
            db.add(admin)
            db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=ADMIN_EXISTS_MESSAGE,
        )

    return {
        "success": True,
        "message": "Administrator account created. You can now sign in.",
    }


@router.post("/login")
def admin_login(
    payload: AdminLoginRequest,
    db: Session = Depends(get_db)
):
    username = payload.username.strip().lower()
    password = payload.password

    admin = (
        db.query(Admin)
        .filter(
            (Admin.username == username) |
            (Admin.email == username)
        )
        .first()
    )

    if admin and verify_password(
        password,
        admin.password_hash,
        admin.salt
    ):
        token = create_access_token(
            subject=admin.email,
            role="admin"
        )

        return {
            "success": True,
            "role": "admin",
            "email": admin.email,
            "name": admin.name,
            "access_token": token,
            "token_type": "bearer",
        }

    raise HTTPException(
        status_code=401,
        detail="Invalid admin username or password"
    )


@router.get("/me")
def get_me(
    current_admin: dict = Depends(get_current_admin)
):
    return {
        "success": True,
        "role": current_admin.get("role"),
        "email": current_admin.get("sub"),
        "name": "Admin Officer",
    }


@router.delete("/archive/{member_id}/permanent")
def permanently_delete_archived_member(
    member_id: str,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    normalized_id = (member_id or "").strip()
    if not normalized_id or len(normalized_id) > 20:
        raise HTTPException(status_code=422, detail="Invalid member ID")

    member = (
        db.query(addMember)
        .filter(addMember.MemberID == normalized_id)
        .first()
    )
    if member is None:
        raise HTTPException(status_code=404, detail="Archived member not found")
    if member.archived_at is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Only archived members can be permanently deleted through "
                "this endpoint."
            ),
        )

    deleted_id = member.MemberID
    deleted_name = member.fullname
    try:
        permanently_delete_member(db, member)
    except Exception:
        logger.exception(
            "Failed to permanently delete archived member %s",
            deleted_id,
        )
        raise HTTPException(
            status_code=500,
            detail="Unable to permanently delete the member. Please try again.",
        )

    return {
        "success": True,
        "message": "Member and all associated records have been permanently deleted.",
        "MemberID": deleted_id,
        "fullname": deleted_name,
    }
