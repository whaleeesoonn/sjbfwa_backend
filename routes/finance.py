# routers/finance.py
# All finance records (savings, loan, dues, grants, penalties) are tied to
# a member through their MemberID (foreign key), so every entry posted here
# is recorded against that specific member.

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database import get_db
from auth.dependencies import get_current_admin, get_current_user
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
    FinanceDashboardSummary,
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


@router.get("/summary", response_model=FinanceDashboardSummary)
def get_finance_summary(
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    members = db.query(addMember).all()
    member_names = {member.MemberID: member.fullname for member in members}

    savings_rows = db.query(SavingsRecord).all()
    loan_rows = db.query(LoanRecord).all()
    dues_rows = db.query(DuesRecord).all()
    grant_rows = db.query(GrantRecord).all()
    penalty_rows = db.query(PenaltyRecord).all()

    savings_total = sum(float(row.amount) for row in savings_rows)
    dues_total = sum(float(row.amount) for row in dues_rows)
    grants_total = sum(float(row.amount) for row in grant_rows)
    penalties_total = sum(float(row.amount) for row in penalty_rows)
    penalties_pending = sum(
        float(row.amount) for row in penalty_rows if row.status == "Pending"
    )

    loan_map = {}
    for row in loan_rows:
        bucket = loan_map.setdefault(
            row.member_id,
            {
                "memberId": row.member_id,
                "member": member_names.get(row.member_id, row.member_id),
                "principal": 0.0,
                "balance": 0.0,
            },
        )
        if row.type == "New Loan":
            bucket["principal"] += float(row.amount)
        bucket["balance"] += float(row.amount)

    loans = []
    loan_total = 0.0
    active_loans = 0
    for bucket in loan_map.values():
        balance = max(0.0, bucket["balance"])
        status = "Active" if balance > 0 else "Settled"
        loan_total += balance
        if status == "Active":
            active_loans += 1

        loans.append(
            {
                "memberId": bucket["memberId"],
                "member": bucket["member"],
                "principal": round(bucket["principal"], 2),
                "balance": round(balance, 2),
                "status": status,
            }
        )

    loans.sort(key=lambda item: item["balance"], reverse=True)

    activities = []

    for row in savings_rows:
        member_name = member_names.get(row.member_id, row.member_id)
        activities.append(
            {
                "id": f"savings-{row.id}",
                "date": row.date,
                "createdAt": row.created_at,
                "memberId": row.member_id,
                "member": member_name,
                "type": "savings",
                "typeLabel": "Savings",
                "details": f"{row.type} - {member_name}",
                "note": row.type,
                "status": None,
                "amount": float(row.amount),
            }
        )

    for row in loan_rows:
        member_name = member_names.get(row.member_id, row.member_id)
        activities.append(
            {
                "id": f"loan-{row.id}",
                "date": row.date,
                "createdAt": row.created_at,
                "memberId": row.member_id,
                "member": member_name,
                "type": "loan",
                "typeLabel": "Loan",
                "details": f"{row.type} - {member_name}",
                "note": row.type,
                "status": None,
                "amount": float(row.amount),
            }
        )

    for row in dues_rows:
        member_name = member_names.get(row.member_id, row.member_id)
        activities.append(
            {
                "id": f"dues-{row.id}",
                "date": row.date,
                "createdAt": row.created_at,
                "memberId": row.member_id,
                "member": member_name,
                "type": "dues",
                "typeLabel": "Monthly Dues",
                "details": f"{row.month} dues - {member_name}",
                "note": row.month,
                "status": None,
                "amount": float(row.amount),
            }
        )

    for row in grant_rows:
        member_name = member_names.get(row.member_id, row.member_id)
        activities.append(
            {
                "id": f"grant-{row.id}",
                "date": row.date,
                "createdAt": row.created_at,
                "memberId": row.member_id,
                "member": member_name,
                "type": "social",
                "typeLabel": "Grant",
                "details": f"{row.purpose} - {member_name}",
                "note": row.purpose,
                "status": None,
                "amount": -abs(float(row.amount)),
            }
        )

    for row in penalty_rows:
        member_name = member_names.get(row.member_id, row.member_id)
        activities.append(
            {
                "id": f"penalty-{row.id}",
                "date": row.date,
                "createdAt": row.created_at,
                "memberId": row.member_id,
                "member": member_name,
                "type": "penalty",
                "typeLabel": "Penalty",
                "details": f"{row.reason} ({row.status}) - {member_name}",
                "note": row.reason,
                "status": row.status,
                "amount": -abs(float(row.amount)),
            }
        )

    activities.sort(
        key=lambda item: (
            item["date"].isoformat(),
            item["createdAt"].isoformat() if item["createdAt"] else "",
            item["id"],
        ),
        reverse=True,
    )

    return {
        "totals": {
            "members": len(members),
            "savings": round(savings_total, 2),
            "loan": round(loan_total, 2),
            "dues": round(dues_total, 2),
            "grants": round(grants_total, 2),
            "penalties": round(penalties_total, 2),
            "penaltiesPending": round(penalties_pending, 2),
            "pendingPenalties": sum(1 for row in penalty_rows if row.status == "Pending"),
            "activeLoans": active_loans,
            "duesPayments": len(dues_rows),
            "grantsCount": len(grant_rows),
        },
        "loans": loans,
        "activities": activities,
    }


@router.get("/{member_id}", response_model=MemberFinanceProfile)
def get_member_finance(
    member_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if current_user.get("role") != "admin" and current_user.get("sub") != member_id:
        raise HTTPException(status_code=403, detail="You can only view your own records")

    member = _get_member_or_404(member_id, db)
    return _build_profile(member, db)


@router.post("/{member_id}/savings", response_model=MemberFinanceProfile)
def add_savings_entry(
    member_id: str,
    payload: SavingsCreate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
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
def add_loan_entry(
    member_id: str,
    payload: LoanCreate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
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
def add_dues_entry(
    member_id: str,
    payload: DuesCreate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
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
def add_grant_entry(
    member_id: str,
    payload: GrantCreate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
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
def add_penalty_entry(
    member_id: str,
    payload: PenaltyCreate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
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
