# routers/member.py

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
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

router = APIRouter(
    prefix="/member",
    tags=["Member"]
)

MEMBER_ID_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,19}$")
AUTO_MEMBER_ID_PATTERN = re.compile(r"^SJB-(\d+)$")


def _normalize_member_id(value: str) -> str:
    return (value or "").strip().upper()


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


@router.post("/")
def create_member(
    payload: MemberCreate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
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
    db.commit()
    db.refresh(new_member)

    return {
        "success": True,
        "message": "Member created successfully",
        "MemberID": new_member.MemberID,
        "fullname": new_member.fullname,
        "date_joined": new_member.date_joined,
    }


@router.get("/")
def get_members(
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    members = (
        db.query(addMember)
        .filter(addMember.archived_at.is_(None))
        .order_by(addMember.MemberID)
        .all()
    )

    return [
        {
            "MemberID": member.MemberID,
            "fullname": member.fullname,
            "date_joined": member.date_joined,
        }
        for member in members
    ]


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
