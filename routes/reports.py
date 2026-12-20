import logging
import re
from datetime import date
from typing import Iterable

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from auth.dependencies import get_current_admin, get_current_user
from database import get_db
from models.models import (
    DuesRecord,
    GrantRecord,
    LoanRecord,
    PenaltyRecord,
    SavingsRecord,
    addMember,
)
from services.financial_report import (
    DOCX_MEDIA_TYPE,
    build_financial_report,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/reports",
    tags=["Reports"],
)

CHUNK_SIZE = 64 * 1024
REPORT_GENERATION_ERROR = (
    "Unable to generate the financial report. Please try again."
)


def _safe_filename_part(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", value or "").strip("_")
    return cleaned or "member"


def _docx_response(content: bytes, filename: str) -> StreamingResponse:
    def iter_chunks():
        for offset in range(0, len(content), CHUNK_SIZE):
            yield content[offset:offset + CHUNK_SIZE]

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Length": str(len(content)),
        "Cache-Control": "no-store",
    }
    return StreamingResponse(
        iter_chunks(),
        media_type=DOCX_MEDIA_TYPE,
        headers=headers,
    )


def _fetch_records(db: Session, model, member_ids: Iterable[str]):
    ids = list(member_ids)
    if not ids:
        return []
    return (
        db.query(model)
        .filter(model.member_id.in_(ids))
        .order_by(model.date.desc(), model.id.desc())
        .all()
    )


def _build_categories(
    db: Session,
    members: list[addMember],
) -> dict[str, list[dict]]:
    names = {member.MemberID: member.fullname for member in members}
    member_ids = list(names)

    def member_name(member_id: str) -> str:
        return names.get(member_id) or member_id

    savings_rows = [
        {
            "id": row.id,
            "member_id": row.member_id,
            "member_name": member_name(row.member_id),
            "date": row.date,
            "details": row.type,
            "amount": float(row.amount),
            "status": "Completed",
        }
        for row in _fetch_records(db, SavingsRecord, member_ids)
    ]

    loan_rows = [
        {
            "id": row.id,
            "member_id": row.member_id,
            "member_name": member_name(row.member_id),
            "date": row.date,
            "details": row.type,
            "amount": float(row.amount),
            "status": "Completed",
        }
        for row in _fetch_records(db, LoanRecord, member_ids)
    ]

    dues_rows = [
        {
            "id": row.id,
            "member_id": row.member_id,
            "member_name": member_name(row.member_id),
            "date": row.date,
            "details": f"Monthly Dues - {row.month}",
            "amount": float(row.amount),
            "status": "Paid",
        }
        for row in _fetch_records(db, DuesRecord, member_ids)
    ]

    social_rows = []
    for row in _fetch_records(db, GrantRecord, member_ids):
        entry_type = row.type or "Deposit"
        purpose = (row.purpose or "").strip()
        details = f"{entry_type} - {purpose}" if purpose else entry_type
        social_rows.append(
            {
                "id": row.id,
                "member_id": row.member_id,
                "member_name": member_name(row.member_id),
                "date": row.date,
                "details": details,
                "amount": float(row.amount),
                "status": "Completed",
            }
        )

    penalty_rows = [
        {
            "id": row.id,
            "member_id": row.member_id,
            "member_name": member_name(row.member_id),
            "date": row.date,
            "details": (row.reason or "").strip() or "Penalty",
            "amount": abs(float(row.amount)),
            "status": row.status or "Pending",
        }
        for row in _fetch_records(db, PenaltyRecord, member_ids)
    ]

    return {
        "savings": savings_rows,
        "loan": loan_rows,
        "dues": dues_rows,
        "social": social_rows,
        "penalties": penalty_rows,
    }


@router.get("/admin/financial-transactions/download")
def download_all_financial_transactions(
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    generated_on = date.today()
    try:
        members = (
            db.query(addMember)
            .filter(addMember.archived_at.is_(None))
            .order_by(addMember.MemberID.asc())
            .all()
        )
        categories = _build_categories(db, members)
        content = build_financial_report(
            scope="admin",
            generated_on=generated_on,
            categories=categories,
            member_count=len(members),
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to generate admin financial transaction report")
        raise HTTPException(status_code=500, detail=REPORT_GENERATION_ERROR)

    filename = (
        f"SJBFWA_All_Financial_Transactions_{generated_on.isoformat()}.docx"
    )
    return _docx_response(content, filename)


@router.get("/member/financial-transactions/download")
def download_my_financial_transactions(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    if current_user.get("role") != "user":
        raise HTTPException(status_code=403, detail="Member access required")

    member_id = (current_user.get("sub") or "").strip()
    if not member_id:
        raise HTTPException(
            status_code=401,
            detail="Unable to identify the signed-in member",
        )

    member = (
        db.query(addMember)
        .filter(addMember.MemberID == member_id)
        .first()
    )
    if member is None or member.archived_at is not None:
        raise HTTPException(status_code=404, detail="Member account not found")

    generated_on = date.today()
    try:
        categories = _build_categories(db, [member])
        content = build_financial_report(
            scope="member",
            generated_on=generated_on,
            categories=categories,
            member={"id": member.MemberID, "name": member.fullname},
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to generate member financial transaction report")
        raise HTTPException(status_code=500, detail=REPORT_GENERATION_ERROR)

    filename = (
        "SJBFWA_Financial_Transactions_"
        f"{_safe_filename_part(member.MemberID)}_{generated_on.isoformat()}.docx"
    )
    return _docx_response(content, filename)
