"""Automatic 5% loan penalties.

A loan that is not fully paid receives a 5% penalty on its original principal
for every completed three-month period measured from the loan date. Each
penalty is stored as a regular PenaltyRecord row with the originating loan and
period referenced, so the unique index (loan_record_id, penalty_period)
guarantees the same period can never be charged twice.
"""

import calendar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.models import PenaltyRecord, addMember

PENALTY_RATE = Decimal("0.05")
PENALTY_MONTHS = 3


def add_months(value: date, months: int) -> date:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def completed_months(start: date, end: date) -> int:
    if end <= start:
        return 0
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return max(0, months)


def penalty_for(principal: float) -> float:
    amount = (Decimal(str(principal)) * PENALTY_RATE).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return float(amount)


def _loan_outstanding(
    loan_records: list, as_of: date
) -> list[tuple[int, date, float]]:
    """Return (loan id, loan date, outstanding principal) using FIFO payments."""
    ordered = sorted(
        loan_records,
        key=lambda row: (
            row.date,
            getattr(row, "created_at", None) or row.date,
            row.id,
        ),
    )

    open_loans: list[dict] = []
    for row in ordered:
        amount = abs(float(row.amount or 0))
        if row.type == "New Loan":
            open_loans.append({"id": row.id, "date": row.date, "outstanding": amount})
        elif row.type == "Payment" or (row.amount or 0) < 0:
            remaining = amount
            for loan in open_loans:
                if remaining <= 0:
                    break
                if loan["outstanding"] <= 0:
                    continue
                applied = min(loan["outstanding"], remaining)
                loan["outstanding"] -= applied
                remaining -= applied

    return [(loan["id"], loan["date"], loan["outstanding"]) for loan in open_loans]


def apply_loan_penalties(
    db: Session,
    member_id: str | None = None,
    commit: bool = True,
) -> int:
    """Create any missing automatic penalties. Safe to call repeatedly.

    Pass ``commit=False`` when the caller wants the new penalties to share an
    outer transaction (for example, an idempotent write request).
    """
    today = date.today()

    member_query = db.query(addMember).filter(addMember.archived_at.is_(None))
    if member_id:
        member_query = member_query.filter(addMember.MemberID == member_id)
    members = member_query.all()

    created = 0

    for member in members:
        loan_records = list(member.loan_records)
        if not loan_records:
            continue

        existing = {
            (row.loan_record_id, row.penalty_period)
            for row in db.query(PenaltyRecord)
            .filter(
                PenaltyRecord.member_id == member.MemberID,
                PenaltyRecord.loan_record_id.isnot(None),
                PenaltyRecord.penalty_period.isnot(None),
            )
            .all()
        }

        for loan_id, loan_date, outstanding in _loan_outstanding(loan_records, today):
            if outstanding <= 0.005:
                continue

            months = completed_months(loan_date, today)
            periods = months // PENALTY_MONTHS
            if periods <= 0:
                continue

            principal = next(
                abs(float(row.amount or 0))
                for row in loan_records
                if row.id == loan_id
            )
            amount = penalty_for(principal)

            for period in range(1, periods + 1):
                if (loan_id, period) in existing:
                    continue

                due_date = add_months(loan_date, period * PENALTY_MONTHS)
                record = PenaltyRecord(
                    member_id=member.MemberID,
                    reason=(
                        f"Automatic 5% penalty on loan #{loan_id} "
                        f"for 3-month period {period}"
                    ),
                    amount=amount,
                    status="Pending",
                    date=due_date,
                    loan_record_id=loan_id,
                    penalty_period=period,
                    source="Automatic",
                )

                try:
                    with db.begin_nested():
                        db.add(record)
                        db.flush()
                except IntegrityError:
                    # Another request/worker already recorded this period.
                    continue

                existing.add((loan_id, period))
                created += 1

    if created and commit:
        db.commit()

    return created
