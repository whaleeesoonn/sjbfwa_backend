# routers/finance.py
# All finance records (savings, loan, dues, grants, penalties) are tied to
# a member through their MemberID (foreign key), so every entry posted here
# is recorded against that specific member.

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database import get_db
from models.models import (
    addMember,
    SavingsRecord,
    LoanRecord,
    DuesRecord,
    GrantRecord,
    PenaltyRecord,
)
from schemas.finance import (
    SavingsCreate,
    LoanCreate,
    DuesCreate,
    GrantCreate,
    PenaltyCreate,
    MemberFinanceProfile,
)

router = APIRouter(
    prefix="/finance",
    tags=["Finance"]
)


def _get_member_or_404(member_id: str, db: Session) -> addMember:
    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .first()
    )
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    return member


def _build_profile(member: addMember, db: Session) -> dict:
    savings_records = (
        db.query(SavingsRecord)
        .filter(SavingsRecord.member_id == member.MemberID)
        .order_by(SavingsRecord.date.desc())
        .all()
    )
    loan_records = (
        db.query(LoanRecord)
        .filter(LoanRecord.member_id == member.MemberID)
        .order_by(LoanRecord.date.desc())
        .all()
    )
    dues_records = (
        db.query(DuesRecord)
        .filter(DuesRecord.member_id == member.MemberID)
        .order_by(DuesRecord.date.desc())
        .all()
    )
    grant_records = (
        db.query(GrantRecord)
        .filter(GrantRecord.member_id == member.MemberID)
        .order_by(GrantRecord.date.desc())
        .all()
    )
    penalty_records = (
        db.query(PenaltyRecord)
        .filter(PenaltyRecord.member_id == member.MemberID)
        .order_by(PenaltyRecord.date.desc())
        .all()
    )

    savings_balance = sum(r.amount for r in savings_records)
    loan_balance = max(0.0, sum(r.amount for r in loan_records))
    grants_received = sum(r.amount for r in grant_records)
    penalties_owed = sum(r.amount for r in penalty_records if r.status == "Pending")
    has_pending_penalty = any(r.status == "Pending" for r in penalty_records)

    return {
        "id": member.MemberID,
        "name": member.fullname,
        "status": "Pending" if has_pending_penalty else "Active",
        "joined": member.date_joined,
        "savings": savings_balance,
        "loanBalance": loan_balance,
        "duesPaidCount": len(dues_records),
        "grantsReceived": grants_received,
        "penaltiesOwed": penalties_owed,
        "savingsRecords": savings_records,
        "loanRecords": loan_records,
        "duesRecords": dues_records,
        "grantRecords": grant_records,
        "penaltyRecords": penalty_records,
    }


@router.get("/{member_id}", response_model=MemberFinanceProfile)
def get_member_finance(member_id: str, db: Session = Depends(get_db)):
    member = _get_member_or_404(member_id, db)
    return _build_profile(member, db)


@router.post("/{member_id}/savings", response_model=MemberFinanceProfile)
def add_savings_entry(member_id: str, payload: SavingsCreate, db: Session = Depends(get_db)):
    member = _get_member_or_404(member_id, db)

    signed_amount = -abs(payload.amount) if payload.type == "Withdrawal" else abs(payload.amount)
    entry = SavingsRecord(
        member_id=member.MemberID,
        type=payload.type,
        amount=signed_amount,
        date=payload.date,
    )
    db.add(entry)
    db.commit()

    return _build_profile(member, db)


@router.post("/{member_id}/loan", response_model=MemberFinanceProfile)
def add_loan_entry(member_id: str, payload: LoanCreate, db: Session = Depends(get_db)):
    member = _get_member_or_404(member_id, db)

    signed_amount = abs(payload.amount) if payload.type == "New Loan" else -abs(payload.amount)
    entry = LoanRecord(
        member_id=member.MemberID,
        type=payload.type,
        amount=signed_amount,
        date=payload.date,
    )
    db.add(entry)
    db.commit()

    return _build_profile(member, db)


@router.post("/{member_id}/dues", response_model=MemberFinanceProfile)
def add_dues_entry(member_id: str, payload: DuesCreate, db: Session = Depends(get_db)):
    member = _get_member_or_404(member_id, db)

    entry = DuesRecord(
        member_id=member.MemberID,
        month=payload.month,
        amount=payload.amount,
        date=payload.date,
    )
    db.add(entry)
    db.commit()

    return _build_profile(member, db)


@router.post("/{member_id}/grants", response_model=MemberFinanceProfile)
def add_grant_entry(member_id: str, payload: GrantCreate, db: Session = Depends(get_db)):
    member = _get_member_or_404(member_id, db)

    entry = GrantRecord(
        member_id=member.MemberID,
        purpose=payload.purpose,
        amount=payload.amount,
        date=payload.date,
    )
    db.add(entry)
    db.commit()

    return _build_profile(member, db)


@router.post("/{member_id}/penalties", response_model=MemberFinanceProfile)
def add_penalty_entry(member_id: str, payload: PenaltyCreate, db: Session = Depends(get_db)):
    member = _get_member_or_404(member_id, db)

    entry = PenaltyRecord(
        member_id=member.MemberID,
        reason=payload.reason,
        amount=payload.amount,
        status=payload.status,
        date=payload.date,
    )
    db.add(entry)
    db.commit()

    return _build_profile(member, db)
