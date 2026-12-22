# routers/finance.py
# All finance records (savings, loan, dues, grants, penalties) are tied to
# a member through their MemberID (foreign key), so every entry posted here
# is recorded against that specific member.

import math
from datetime import date, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import String, cast, func, literal, or_, select, union_all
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
    FinanceEntryUpdate,
    FinanceSearchResponse,
    FinanceTransactionPage,
)
from services.archive import remaining_days
from services.idempotency import hash_request, run_idempotent
from services.penalties import (
    PENALTY_MONTHS,
    add_months,
    apply_loan_penalties,
    completed_months,
    penalty_for,
)

router = APIRouter(
    prefix="/finance",
    tags=["Finance"]
)

INSUFFICIENT_BALANCE_MESSAGE = (
    "Insufficient Balance! Your available savings balance is not enough "
    "to complete this withdrawal."
)

SOCIAL_FUNDS_INSUFFICIENT_MESSAGE = (
    "Insufficient Balance! The member's available Social Funds balance is not "
    "enough to complete this withdrawal."
)

TRANSACTION_CATEGORIES = {
    "savings": SavingsRecord,
    "loan": LoanRecord,
    "dues": DuesRecord,
    "social": GrantRecord,
    "penalties": PenaltyRecord,
}

CATEGORY_TYPES = {
    "savings": {"Deposit", "Withdrawal"},
    "loan": {"New Loan", "Payment"},
    "social": {"Deposit", "Withdrawal"},
}


def _get_member_or_404(member_id: str, db: Session, include_archived: bool = False) -> addMember:
    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .first()
    )
    if not member or (member.archived_at is not None and not include_archived):
        raise HTTPException(status_code=404, detail="Member not found")
    return member


def _get_active_member_for_update(member_id: str, db: Session) -> addMember:
    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .with_for_update()
        .first()
    )
    if not member or member.archived_at is not None:
        raise HTTPException(status_code=404, detail="Member not found")
    return member


def _cents(value: float) -> int:
    return int(round(float(value) * 100))


def _balance(
    db: Session,
    model,
    member_id: str,
    exclude_id: int | None = None,
) -> float:
    query = db.query(func.coalesce(func.sum(model.amount), 0.0)).filter(
        model.member_id == member_id
    )
    if exclude_id is not None:
        query = query.filter(model.id != exclude_id)
    return float(query.scalar() or 0.0)


def _transaction_out(category: str, row, member_name: str) -> dict:
    if category == "savings":
        tx_type = row.type
        description = None
        month = None
        status = None
        source = None
    elif category == "loan":
        tx_type = row.type
        description = None
        month = None
        status = None
        source = None
    elif category == "dues":
        tx_type = "Monthly Dues"
        description = row.month
        month = row.month
        status = None
        source = None
    elif category == "social":
        tx_type = row.type or "Deposit"
        description = row.purpose
        month = None
        status = None
        source = None
    else:
        tx_type = "Penalty"
        description = row.reason
        month = None
        status = row.status
        source = row.source

    return {
        "key": f"{category}-{row.id}",
        "category": category,
        "recordId": row.id,
        "memberId": row.member_id,
        "member": member_name,
        "type": tx_type,
        "amount": float(row.amount),
        "date": row.date,
        "createdAt": row.created_at,
        "description": description,
        "month": month,
        "status": status,
        "source": source,
    }


def _reconcile_edited_loan(
    db: Session,
    loan: LoanRecord,
    target_member: addMember,
) -> None:
    """Keep automatic penalties aligned when their source loan is edited."""
    linked = (
        db.query(PenaltyRecord)
        .filter(
            PenaltyRecord.loan_record_id == loan.id,
            PenaltyRecord.source == "Automatic",
        )
        .all()
    )

    for penalty in linked:
        penalty.member_id = target_member.MemberID

    if loan.type != "New Loan":
        for penalty in linked:
            if penalty.status == "Pending":
                db.delete(penalty)
        return

    completed_periods = completed_months(loan.date, date.today()) // PENALTY_MONTHS
    updated_amount = penalty_for(abs(float(loan.amount)))

    for penalty in linked:
        period = penalty.penalty_period or 0
        if penalty.status == "Pending" and period > completed_periods:
            db.delete(penalty)
            continue

        if penalty.status != "Pending":
            continue

        penalty.amount = updated_amount
        penalty.date = add_months(loan.date, period * PENALTY_MONTHS)
        penalty.reason = (
            f"Automatic 5% penalty on loan #{loan.id} "
            f"for 3-month period {period}"
        )


def _build_profile(member: addMember, db: Session) -> dict:
    savings_records = (
        db.query(SavingsRecord)
        .filter(SavingsRecord.member_id == member.MemberID)
        .order_by(SavingsRecord.date.desc(), SavingsRecord.id.desc())
        .all()
    )
    loan_records = (
        db.query(LoanRecord)
        .filter(LoanRecord.member_id == member.MemberID)
        .order_by(LoanRecord.date.desc(), LoanRecord.id.desc())
        .all()
    )
    dues_records = (
        db.query(DuesRecord)
        .filter(DuesRecord.member_id == member.MemberID)
        .order_by(DuesRecord.date.desc(), DuesRecord.id.desc())
        .all()
    )
    grant_records = (
        db.query(GrantRecord)
        .filter(GrantRecord.member_id == member.MemberID)
        .order_by(GrantRecord.date.desc(), GrantRecord.id.desc())
        .all()
    )
    penalty_records = (
        db.query(PenaltyRecord)
        .filter(PenaltyRecord.member_id == member.MemberID)
        .order_by(PenaltyRecord.date.desc(), PenaltyRecord.id.desc())
        .all()
    )

    savings_balance = sum(r.amount for r in savings_records)
    loan_balance = max(0.0, sum(r.amount for r in loan_records))
    grants_received = sum(
        float(r.amount) for r in grant_records if float(r.amount) > 0
    )
    social_funds_balance = sum(float(r.amount) for r in grant_records)
    penalties_owed = sum(r.amount for r in penalty_records if r.status == "Pending")
    has_pending_penalty = any(r.status == "Pending" for r in penalty_records)

    loan_penalties = [
        {
            "id": r.id,
            "loanId": r.loan_record_id,
            "period": r.penalty_period,
            "date": r.date,
            "amount": float(r.amount),
            "status": r.status,
            "reason": r.reason,
            "source": r.source,
        }
        for r in penalty_records
        if r.loan_record_id is not None
    ]
    loan_penalty_total = sum(item["amount"] for item in loan_penalties)

    joined = member.date_joined
    if isinstance(joined, datetime):
        joined = joined.date()

    return {
        "id": member.MemberID,
        "name": member.fullname,
        "status": "Pending" if has_pending_penalty else "Active",
        "joined": joined,
        "savings": savings_balance,
        "loanBalance": loan_balance,
        "duesPaidCount": len(dues_records),
        "grantsReceived": round(grants_received, 2),
        "socialFundsBalance": round(social_funds_balance, 2),
        "penaltiesOwed": penalties_owed,
        "loanPenaltyTotal": round(loan_penalty_total, 2),
        "loanPenalties": loan_penalties,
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
    # Idempotent: only creates penalties for completed 3-month periods that
    # have not been charged before.
    apply_loan_penalties(db)

    members = (
        db.query(addMember)
        .filter(addMember.archived_at.is_(None))
        .all()
    )
    member_names = {member.MemberID: member.fullname for member in members}
    active_ids = set(member_names)

    savings_rows = [
        row for row in db.query(SavingsRecord).all() if row.member_id in active_ids
    ]
    loan_rows = [
        row for row in db.query(LoanRecord).all() if row.member_id in active_ids
    ]
    dues_rows = [
        row for row in db.query(DuesRecord).all() if row.member_id in active_ids
    ]
    grant_rows = [
        row for row in db.query(GrantRecord).all() if row.member_id in active_ids
    ]
    penalty_rows = [
        row for row in db.query(PenaltyRecord).all() if row.member_id in active_ids
    ]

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
                "typeLabel": "Social Funds",
                "details": f"{row.type or 'Deposit'} - {row.purpose} - {member_name}",
                "note": f"{row.type or 'Deposit'}: {row.purpose}",
                "status": None,
                "amount": float(row.amount),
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


@router.get("/archive/{member_id}")
def get_archived_member_finance(
    member_id: str,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    member = _get_member_or_404(member_id, db, include_archived=True)

    if member.archived_at is None:
        raise HTTPException(status_code=404, detail="Archived member not found")

    profile = _build_profile(member, db)
    profile.update(
        {
            "archived_at": member.archived_at,
            "permanent_delete_at": member.permanent_delete_at,
            "remaining_days": remaining_days(member.permanent_delete_at),
        }
    )
    return profile


def _like_pattern(term: str) -> str:
    escaped = (
        term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    return f"%{escaped}%"


def _null_text():
    return cast(literal(None), String(255))


def _transaction_branch(
    category: str,
    model,
    *,
    type_expr,
    description_expr,
    month_expr,
    status_expr,
    source_expr,
    pattern: str = "",
):
    statement = (
        select(
            literal(category, String(20)).label("category"),
            model.id.label("record_id"),
            model.member_id.label("member_id"),
            addMember.fullname.label("member_name"),
            type_expr.label("tx_type"),
            model.amount.label("amount"),
            model.date.label("tx_date"),
            model.created_at.label("tx_created_at"),
            description_expr.label("description"),
            month_expr.label("month"),
            status_expr.label("status"),
            source_expr.label("source"),
        )
        .select_from(model)
        .join(addMember, addMember.MemberID == model.member_id)
        .where(addMember.archived_at.is_(None))
    )

    if pattern:
        statement = statement.where(
            or_(
                addMember.fullname.ilike(pattern, escape="\\"),
                addMember.MemberID.ilike(pattern, escape="\\"),
            )
        )

    return statement


def _transaction_branches(pattern: str, category: str | None):
    categories = [category] if category else list(TRANSACTION_CATEGORIES)
    branches = []

    for name in categories:
        if name == "savings":
            branches.append(
                _transaction_branch(
                    name,
                    SavingsRecord,
                    type_expr=SavingsRecord.type,
                    description_expr=_null_text(),
                    month_expr=_null_text(),
                    status_expr=_null_text(),
                    source_expr=_null_text(),
                    pattern=pattern,
                )
            )
        elif name == "loan":
            branches.append(
                _transaction_branch(
                    name,
                    LoanRecord,
                    type_expr=LoanRecord.type,
                    description_expr=_null_text(),
                    month_expr=_null_text(),
                    status_expr=_null_text(),
                    source_expr=_null_text(),
                    pattern=pattern,
                )
            )
        elif name == "dues":
            branches.append(
                _transaction_branch(
                    name,
                    DuesRecord,
                    type_expr=literal("Monthly Dues", String(20)),
                    description_expr=DuesRecord.month,
                    month_expr=DuesRecord.month,
                    status_expr=_null_text(),
                    source_expr=_null_text(),
                    pattern=pattern,
                )
            )
        elif name == "social":
            branches.append(
                _transaction_branch(
                    name,
                    GrantRecord,
                    type_expr=func.coalesce(
                        GrantRecord.type, literal("Deposit", String(20))
                    ),
                    description_expr=GrantRecord.purpose,
                    month_expr=_null_text(),
                    status_expr=_null_text(),
                    source_expr=_null_text(),
                    pattern=pattern,
                )
            )
        elif name == "penalties":
            branches.append(
                _transaction_branch(
                    name,
                    PenaltyRecord,
                    type_expr=literal("Penalty", String(20)),
                    description_expr=PenaltyRecord.reason,
                    month_expr=_null_text(),
                    status_expr=PenaltyRecord.status,
                    source_expr=PenaltyRecord.source,
                    pattern=pattern,
                )
            )

    return branches


def _transaction_from_row(row) -> dict:
    category = row["category"]
    if category == "dues":
        tx_type = "Monthly Dues"
    elif category == "penalties":
        tx_type = "Penalty"
    elif category == "social":
        tx_type = row["tx_type"] or "Deposit"
    else:
        tx_type = row["tx_type"]

    record_id = int(row["record_id"])
    return {
        "key": f"{category}-{record_id}",
        "category": category,
        "recordId": record_id,
        "memberId": row["member_id"],
        "member": row["member_name"] or row["member_id"],
        "type": tx_type,
        "amount": float(row["amount"]),
        "date": row["tx_date"],
        "createdAt": row["tx_created_at"],
        "description": row["description"],
        "month": row["month"],
        "status": row["status"],
        "source": row["source"],
    }


def _normalize_category(category: str) -> str:
    value = (category or "").strip().lower()
    if value in {"", "all"}:
        return ""
    if value not in TRANSACTION_CATEGORIES:
        raise HTTPException(status_code=422, detail="Invalid transaction category.")
    return value


def _query_transactions_page(
    db: Session,
    *,
    page: int,
    limit: int,
    search: str,
    category: str,
) -> tuple[list[dict], int, int]:
    term = (search or "").strip()
    pattern = _like_pattern(term) if term else ""
    branches = _transaction_branches(pattern, category)
    combined = union_all(*branches).subquery("transactions")

    total = int(
        db.execute(select(func.count()).select_from(combined)).scalar() or 0
    )
    total_pages = max(1, math.ceil(total / limit)) if total else 1

    offset = (page - 1) * limit
    rows = []
    if total and offset < total:
        statement = (
            select(combined)
            .order_by(
                combined.c.tx_date.desc(),
                combined.c.tx_created_at.desc(),
                combined.c.category.asc(),
                combined.c.record_id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = db.execute(statement).mappings().all()

    return [_transaction_from_row(row) for row in rows], total, total_pages


@router.get("/transactions", response_model=FinanceTransactionPage)
def list_finance_transactions(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=10, ge=1, le=100),
    search: str = Query(default="", max_length=100),
    q: str = Query(default="", max_length=100),
    category: str = Query(default="", max_length=20),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    term = (search or q or "").strip()
    normalized_category = _normalize_category(category)
    items, total, total_pages = _query_transactions_page(
        db,
        page=page,
        limit=limit,
        search=term,
        category=normalized_category,
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
    }


@router.get("/search", response_model=FinanceSearchResponse)
def search_finance_transactions(
    q: str = Query(default="", max_length=100),
    search: str = Query(default="", max_length=100),
    category: str = Query(default="", max_length=20),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    term = (search or q or "").strip()
    normalized_category = _normalize_category(category)
    items, total, total_pages = _query_transactions_page(
        db,
        page=page,
        limit=limit,
        search=term,
        category=normalized_category,
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "count": total,
        "transactions": items,
    }


@router.put("/transactions/{category}/{record_id}")
def update_finance_transaction(
    category: str,
    record_id: int,
    payload: FinanceEntryUpdate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    category = category.lower()
    model = TRANSACTION_CATEGORIES.get(category)
    if model is None:
        raise HTTPException(status_code=404, detail="Transaction category not found")

    record = (
        db.query(model)
        .filter(model.id == record_id)
        .with_for_update()
        .first()
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Transaction not found")

    original_member = (
        db.query(addMember)
        .filter(addMember.MemberID == record.member_id)
        .first()
    )
    if original_member is None or original_member.archived_at is not None:
        raise HTTPException(status_code=404, detail="Transaction not found")

    target_id = (payload.memberId or "").strip().upper()
    target_member = _get_active_member_for_update(target_id, db)

    allowed_types = CATEGORY_TYPES.get(category)
    entry_type = (payload.type or "").strip()
    if allowed_types is not None:
        if entry_type not in allowed_types:
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail=f"Invalid transaction type for {category}.",
            )

    signed_amount = abs(payload.amount)
    if category in {"savings", "loan", "social"}:
        if entry_type in {"Withdrawal", "Payment"}:
            signed_amount = -signed_amount
        else:
            signed_amount = abs(signed_amount)

    if category in {"savings", "social"}:
        target_projected = _balance(
            db, model, target_member.MemberID, exclude_id=record.id
        ) + signed_amount
        if target_projected < -0.005:
            db.rollback()
            if entry_type == "Withdrawal":
                detail = (
                    INSUFFICIENT_BALANCE_MESSAGE
                    if category == "savings"
                    else SOCIAL_FUNDS_INSUFFICIENT_MESSAGE
                )
            else:
                label = "savings" if category == "savings" else "Social Funds"
                detail = (
                    f"This update would result in a negative {label} balance. "
                    "Please adjust the amount."
                )
            raise HTTPException(status_code=400, detail=detail)

        if original_member.MemberID != target_member.MemberID:
            source_balance = _balance(
                db, model, original_member.MemberID, exclude_id=record.id
            )
            if source_balance < -0.005:
                db.rollback()
                label = "savings" if category == "savings" else "Social Funds"
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "This update would leave the original member with a "
                        f"negative {label} balance."
                    ),
                )

    if category == "loan":
        target_projected = _balance(
            db, model, target_member.MemberID, exclude_id=record.id
        ) + signed_amount
        if target_projected < -0.005:
            db.rollback()
            raise HTTPException(
                status_code=400,
                detail=(
                    "This update would result in a negative loan balance. "
                    "Please adjust the payment amount."
                ),
            )

        if original_member.MemberID != target_member.MemberID:
            source_balance = _balance(
                db, model, original_member.MemberID, exclude_id=record.id
            )
            if source_balance < -0.005:
                db.rollback()
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "This update would leave the original member with a "
                        "negative loan balance."
                    ),
                )

    if category in {"savings", "loan", "social"}:
        record.type = entry_type
        record.amount = signed_amount

    if category == "dues":
        month = (payload.month or "").strip()
        if month:
            record.month = month
        record.amount = abs(payload.amount)

    if category == "social":
        description = (payload.description or "").strip()
        if not description:
            description = (record.purpose or "").strip()
        if not description:
            description = f"Social Funds {entry_type}"
        record.purpose = description

    if category == "penalties":
        if (
            record.source == "Automatic"
            and original_member.MemberID != target_member.MemberID
        ):
            db.rollback()
            raise HTTPException(
                status_code=400,
                detail=(
                    "Automatic loan penalties stay linked to the member who "
                    "owns the source loan and cannot be reassigned."
                ),
            )

        description = (payload.description or "").strip()
        if description:
            record.reason = description
        record.amount = abs(payload.amount)
        if payload.status is not None:
            record.status = payload.status

    record.member_id = target_member.MemberID
    record.date = payload.date

    if category == "loan":
        _reconcile_edited_loan(db, record, target_member)

    db.commit()

    if category == "loan":
        apply_loan_penalties(db, target_member.MemberID)
        if original_member.MemberID != target_member.MemberID:
            apply_loan_penalties(db, original_member.MemberID)

    return {
        "success": True,
        "message": "Transaction updated successfully.",
        "originalMemberId": original_member.MemberID,
        "memberId": target_member.MemberID,
        "recordId": record.id,
        "profile": _build_profile(target_member, db),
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

    apply_loan_penalties(db, member.MemberID)
    return _build_profile(member, db)


def _profile_response(member: addMember, db: Session) -> dict:
    profile = _build_profile(member, db)
    return MemberFinanceProfile.model_validate(profile).model_dump(mode="json")


def _finance_write(
    db: Session,
    *,
    idempotency_key: str | None,
    current_admin: dict,
    operation: str,
    member_id: str,
    payload,
    handler,
) -> dict:
    return run_idempotent(
        db,
        idempotency_key=idempotency_key,
        admin_id=str(current_admin.get("sub") or "admin"),
        operation=operation,
        request_hash=hash_request(
            operation,
            {
                "memberId": member_id,
                "payload": payload.model_dump(mode="json"),
            },
        ),
        handler=handler,
    )


def _apply_savings_entry(
    db: Session,
    member_id: str,
    payload: SavingsCreate,
) -> dict:
    if not math.isfinite(payload.amount) or payload.amount <= 0:
        raise HTTPException(status_code=422, detail="Amount must be greater than zero")

    if payload.type == "Withdrawal":
        # Lock the member row so concurrent withdrawals are serialized and
        # cannot both pass the balance check against the same balance.
        member = _get_active_member_for_update(member_id, db)

        balance = (
            db.query(func.coalesce(func.sum(SavingsRecord.amount), 0.0))
            .filter(SavingsRecord.member_id == member.MemberID)
            .scalar()
        )
        available = float(balance or 0.0)

        if _cents(payload.amount) > _cents(available):
            raise HTTPException(
                status_code=400,
                detail=INSUFFICIENT_BALANCE_MESSAGE,
            )

        entry = SavingsRecord(
            member_id=member.MemberID,
            type=payload.type,
            amount=-abs(payload.amount),
            date=payload.date,
        )
        db.add(entry)
    else:
        member = _get_member_or_404(member_id, db)
        entry = SavingsRecord(
            member_id=member.MemberID,
            type=payload.type,
            amount=abs(payload.amount),
            date=payload.date,
        )
        db.add(entry)

    db.flush()
    return _profile_response(member, db)


@router.post("/{member_id}/savings", response_model=MemberFinanceProfile)
def add_savings_entry(
    member_id: str,
    payload: SavingsCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    return _finance_write(
        db,
        idempotency_key=idempotency_key,
        current_admin=current_admin,
        operation="finance.savings",
        member_id=member_id,
        payload=payload,
        handler=lambda: _apply_savings_entry(db, member_id, payload),
    )


def _apply_loan_entry(db: Session, member_id: str, payload: LoanCreate) -> dict:
    member = _get_member_or_404(member_id, db)

    signed_amount = (
        abs(payload.amount)
        if payload.type == "New Loan"
        else -abs(payload.amount)
    )
    entry = LoanRecord(
        member_id=member.MemberID,
        type=payload.type,
        amount=signed_amount,
        date=payload.date,
    )
    db.add(entry)
    db.flush()

    apply_loan_penalties(db, member.MemberID, commit=False)
    db.flush()

    return _profile_response(member, db)


@router.post("/{member_id}/loan", response_model=MemberFinanceProfile)
def add_loan_entry(
    member_id: str,
    payload: LoanCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    return _finance_write(
        db,
        idempotency_key=idempotency_key,
        current_admin=current_admin,
        operation="finance.loan",
        member_id=member_id,
        payload=payload,
        handler=lambda: _apply_loan_entry(db, member_id, payload),
    )


def _apply_dues_entry(db: Session, member_id: str, payload: DuesCreate) -> dict:
    member = _get_member_or_404(member_id, db)

    entry = DuesRecord(
        member_id=member.MemberID,
        month=payload.month,
        amount=payload.amount,
        date=payload.date,
    )
    db.add(entry)
    db.flush()

    return _profile_response(member, db)


@router.post("/{member_id}/dues", response_model=MemberFinanceProfile)
def add_dues_entry(
    member_id: str,
    payload: DuesCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    return _finance_write(
        db,
        idempotency_key=idempotency_key,
        current_admin=current_admin,
        operation="finance.dues",
        member_id=member_id,
        payload=payload,
        handler=lambda: _apply_dues_entry(db, member_id, payload),
    )


def _apply_grant_entry(db: Session, member_id: str, payload: GrantCreate) -> dict:
    if not math.isfinite(payload.amount) or payload.amount <= 0:
        raise HTTPException(status_code=422, detail="Amount must be greater than zero")

    if payload.type == "Withdrawal":
        member = _get_active_member_for_update(member_id, db)
        available = _balance(db, GrantRecord, member.MemberID)

        if _cents(payload.amount) > _cents(available):
            raise HTTPException(
                status_code=400,
                detail=SOCIAL_FUNDS_INSUFFICIENT_MESSAGE,
            )

        signed_amount = -abs(payload.amount)
    else:
        member = _get_member_or_404(member_id, db)
        signed_amount = abs(payload.amount)

    purpose = (payload.purpose or "").strip()
    if not purpose:
        purpose = f"Social Funds {payload.type}"

    entry = GrantRecord(
        member_id=member.MemberID,
        type=payload.type,
        purpose=purpose,
        amount=signed_amount,
        date=payload.date,
    )
    db.add(entry)
    db.flush()

    return _profile_response(member, db)


@router.post("/{member_id}/grants", response_model=MemberFinanceProfile)
def add_grant_entry(
    member_id: str,
    payload: GrantCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    return _finance_write(
        db,
        idempotency_key=idempotency_key,
        current_admin=current_admin,
        operation="finance.grants",
        member_id=member_id,
        payload=payload,
        handler=lambda: _apply_grant_entry(db, member_id, payload),
    )


def _apply_penalty_entry(db: Session, member_id: str, payload: PenaltyCreate) -> dict:
    member = _get_member_or_404(member_id, db)

    entry = PenaltyRecord(
        member_id=member.MemberID,
        reason=payload.reason,
        amount=payload.amount,
        status=payload.status,
        date=payload.date,
        source="Manual",
    )
    db.add(entry)
    db.flush()

    return _profile_response(member, db)


@router.post("/{member_id}/penalties", response_model=MemberFinanceProfile)
def add_penalty_entry(
    member_id: str,
    payload: PenaltyCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    return _finance_write(
        db,
        idempotency_key=idempotency_key,
        current_admin=current_admin,
        operation="finance.penalties",
        member_id=member_id,
        payload=payload,
        handler=lambda: _apply_penalty_entry(db, member_id, payload),
    )
