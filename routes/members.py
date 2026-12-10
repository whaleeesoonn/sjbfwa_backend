# routers/member.py

import re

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
    members = db.query(addMember).all()

    return [
        {
            "MemberID": member.MemberID,
            "fullname": member.fullname,
            "date_joined": member.date_joined,
        }
        for member in members
    ]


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

    db.delete(member)
    db.commit()

    return {
        "success": True,
        "message": "Member removed successfully",
        "MemberID": member_id
    }
