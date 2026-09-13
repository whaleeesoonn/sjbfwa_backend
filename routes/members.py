# routers/member.py

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from database import get_db
from models.models import addMember
from schemas.members import MemberCreate
from auth.password import hash_password

router = APIRouter(
    prefix="/member",
    tags=["Member"]
)


@router.post("/")
def create_member(
    payload: MemberCreate,
    db: Session = Depends(get_db)
):

    # Generate next MemberID
    last_member = (
        db.query(addMember)
        .order_by(addMember.MemberID.desc())
        .first()
    )

    if not last_member:
        next_number = 1
    else:
        last_number = int(last_member.MemberID.split("-")[1])
        next_number = last_number + 1

    member_id = f"SJB-{next_number:03d}"

    # Hash password
    password_hash = hash_password(payload.password)

    new_member = addMember(
        MemberID=member_id,
        fullname=payload.fullname,
        date_joined=payload.date_joined,
        password_hash=password_hash
    )

    db.add(new_member)
    db.commit()
    db.refresh(new_member)
    print("MEMBER SAVED:")
    print("ID:", new_member.MemberID)
    print("Name:", new_member.fullname)
    print("Date:", new_member.date_joined)

    return {
        "success": True,
        "message": "Member created successfully",
        "MemberID": new_member.MemberID,
        "fullname": new_member.fullname,
        "date_joined": new_member.date_joined
    }

@router.get("/")
def get_members(db: Session = Depends(get_db)):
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
    db: Session = Depends(get_db)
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