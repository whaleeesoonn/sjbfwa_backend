# routers/member.py

import math
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from database import get_db
from models.models import addMember
from schemas.members import MemberCreate, MemberLogin
from auth.dependencies import get_current_admin
from auth.jwt import create_access_token
from auth.password import (
    hash_member_password,
    verify_member_password,
    is_legacy_member_hash,
)
from services.archive import (
    RETENTION_DAYS,
    archive_member,
    purge_expired_archived_members,
    remaining_days,
    restore_member,
    utcnow,
)
from services.idempotency import hash_request, run_idempotent

router = APIRouter(
    prefix="/member",
    tags=["Member"]
)

MEMBER_ID_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,19}$")
AUTO_MEMBER_ID_PATTERN = re.compile(r"^SJB-(\d+)$")


def _normalize_member_id(value: str) -> str:
    return (value or "").strip().upper()


def _like_pattern(term: str) -> str:
    escaped = (
        term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    return f"%{escaped}%"


def _member_out(member: addMember) -> dict:
    return {
        "MemberID": member.MemberID,
        "fullname": member.fullname,
        "date_joined": member.date_joined,
    }


def _generate_member_id(db: Session) -> str:
    existing_ids = {
        str(row[0]).upper()
        for row in db.query(addMember.MemberID).all()
        if row[0]
    }

    highest_number = 0
    for member_id in existing_ids:
        match = AUTO_MEMBER_ID_PATTERN.fullmatch(member_id)
        if match:
            highest_number = max(highest_number, int(match.group(1)))

    next_number = highest_number + 1
    while True:
        candidate = f"SJB-{next_number:03d}"
        if candidate not in existing_ids:
            return candidate
        next_number += 1


def _archive_payload(member: addMember) -> dict:
    savings = round(sum(float(row.amount) for row in member.savings_records), 2)
    loan_balance = round(
        max(0.0, sum(float(row.amount) for row in member.loan_records)), 2
    )
    dues_total = round(sum(float(row.amount) for row in member.dues_records), 2)
    grants_total = round(sum(float(row.amount) for row in member.grant_records), 2)
    penalties_total = round(
        sum(float(row.amount) for row in member.penalty_records), 2
    )

    return {
        "MemberID": member.MemberID,
        "fullname": member.fullname,
        "date_joined": member.date_joined,
        "archived_at": member.archived_at,
        "permanent_delete_at": member.permanent_delete_at,
        "remaining_days": remaining_days(member.permanent_delete_at),
        "savings": savings,
        "loanBalance": loan_balance,
        "dues": dues_total,
        "grants": grants_total,
        "penalties": penalties_total,
        "retentionDays": RETENTION_DAYS,
    }


@router.post("/login")
def member_login(
    payload: MemberLogin,
    db: Session = Depends(get_db)
):
    member_id = _normalize_member_id(payload.MemberID)

    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .first()
    )

    if not member or not verify_member_password(payload.password, member.password_hash):
        raise HTTPException(
            status_code=401,
            detail="Invalid member ID or password",
        )

    if member.archived_at is not None:
        raise HTTPException(
            status_code=403,
            detail="This member account has been archived and can no longer sign in.",
        )

    if is_legacy_member_hash(member.password_hash):
        member.password_hash = hash_member_password(payload.password)
        db.commit()

    token = create_access_token(
        subject=member.MemberID,
        role="user",
    )

    return {
        "success": True,
        "role": "user",
        "MemberID": member.MemberID,
        "name": member.fullname,
        "email": "",
        "access_token": token,
        "token_type": "bearer",
    }


def _create_member(db: Session, payload: MemberCreate) -> dict:
    if payload.MemberID and payload.MemberID.strip():
        member_id = _normalize_member_id(payload.MemberID)

        if not MEMBER_ID_PATTERN.fullmatch(member_id):
            raise HTTPException(
                status_code=422,
                detail="Member ID must be 3-20 characters using letters, numbers, or hyphens.",
            )

        existing = (
            db.query(addMember)
            .filter(addMember.MemberID == member_id)
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=409,
                detail="Member ID already exists",
            )
    else:
        member_id = _generate_member_id(db)

    password_hash = hash_member_password(payload.password)

    new_member = addMember(
        MemberID=member_id,
        fullname=payload.fullname.strip(),
        date_joined=payload.date_joined,
        password_hash=password_hash,
    )

    db.add(new_member)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Member ID already exists")

    db.refresh(new_member)
    joined = new_member.date_joined
    if isinstance(joined, datetime):
        joined = joined.isoformat()

    return {
        "success": True,
        "message": "Member created successfully",
        "MemberID": new_member.MemberID,
        "fullname": new_member.fullname,
        "date_joined": joined,
    }


@router.post("/")
def create_member(
    payload: MemberCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    operation = "members.create"
    return run_idempotent(
        db,
        idempotency_key=idempotency_key,
        admin_id=str(current_admin.get("sub") or "admin"),
        operation=operation,
        request_hash=hash_request(
            operation,
            {"payload": payload.model_dump(mode="json")},
        ),
        handler=lambda: _create_member(db, payload),
    )


@router.get("/")
def get_members(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1, le=100),
    search: str = Query(default="", max_length=120),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    term = (search or "").strip()
    base_query = db.query(addMember).filter(addMember.archived_at.is_(None))

    if term:
        pattern = _like_pattern(term)
        base_query = base_query.filter(
            or_(
                addMember.MemberID.ilike(pattern, escape="\\"),
                addMember.fullname.ilike(pattern, escape="\\"),
            )
        )

    # Preserve the original list response for existing callers that do not
    # request a page (for example the finance member directory).
    if page is None and limit is None and not term:
        members = base_query.order_by(addMember.MemberID.asc()).all()
        return [_member_out(member) for member in members]

    current_page = page or 1
    page_size = limit or 10

    total = int(
        base_query.with_entities(func.count(addMember.MemberID)).scalar() or 0
    )
    total_pages = max(1, math.ceil(total / page_size))

    members = (
        base_query.order_by(addMember.MemberID.asc())
        .offset((current_page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    return {
        "items": [_member_out(member) for member in members],
        "total": total,
        "page": current_page,
        "limit": page_size,
        "total_pages": total_pages,
    }


@router.get("/archived")
def get_archived_members(
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    # Purge first so the list always reflects the stored retention deadlines,
    # even when the background cleanup has not run yet.
    purge_expired_archived_members(db)

    members = (
        db.query(addMember)
        .filter(addMember.archived_at.isnot(None))
        .order_by(addMember.archived_at.desc())
        .all()
    )

    return [_archive_payload(member) for member in members]


@router.get("/archived/{member_id}")
def get_archived_member(
    member_id: str,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .first()
    )

    if not member or member.archived_at is None:
        raise HTTPException(status_code=404, detail="Archived member not found")

    return _archive_payload(member)


@router.post("/archived/{member_id}/restore")
def restore_archived_member(
    member_id: str,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .first()
    )

    if not member or member.archived_at is None:
        raise HTTPException(status_code=404, detail="Archived member not found")

    restore_member(db, member)

    return {
        "success": True,
        "message": "Member restored successfully",
        "MemberID": member.MemberID,
        "fullname": member.fullname,
    }


@router.delete("/archived/{member_id}")
def permanently_delete_archived_member(
    member_id: str,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .first()
    )

    if not member or member.archived_at is None:
        raise HTTPException(status_code=404, detail="Archived member not found")

    deadline = member.permanent_delete_at
    if deadline is not None:
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        if deadline > utcnow():
            raise HTTPException(
                status_code=409,
                detail="The 10-day retention period has not expired yet.",
            )

    db.delete(member)
    db.commit()

    return {
        "success": True,
        "message": "Archived member permanently deleted",
        "MemberID": member_id,
    }


@router.delete("/{member_id}")
def remove_member(
    member_id: str,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .first()
    )

    if not member:
        raise HTTPException(
            status_code=404,
            detail="Member not found"
        )

    if member.archived_at is not None:
        raise HTTPException(
            status_code=409,
            detail="Member is already archived",
        )

    archive_member(db, member)

    return {
        "success": True,
        "message": "Member moved to the Archive for 10 days",
        "MemberID": member_id,
        "archived_at": member.archived_at,
        "permanent_delete_at": member.permanent_delete_at,
        "remaining_days": remaining_days(member.permanent_delete_at),
    }
