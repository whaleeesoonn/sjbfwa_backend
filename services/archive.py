"""Member archiving and 10-day retention helpers."""

from datetime import datetime, timedelta, timezone
from math import ceil

from sqlalchemy.orm import Session

from models.models import (
    DuesRecord,
    GrantRecord,
    LoanRecord,
    PenaltyRecord,
    SavingsRecord,
    addMember,
)

RETENTION_DAYS = 10


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def archive_member(db: Session, member: addMember) -> datetime:
    archived_at = utcnow()
    member.archived_at = archived_at
    member.permanent_delete_at = archived_at + timedelta(days=RETENTION_DAYS)
    db.commit()
    db.refresh(member)
    return archived_at


def restore_member(db: Session, member: addMember) -> None:
    member.archived_at = None
    member.permanent_delete_at = None
    db.commit()
    db.refresh(member)


def permanently_delete_member(db: Session, member: addMember) -> None:
    try:
        for model in (
            PenaltyRecord,
            LoanRecord,
            SavingsRecord,
            DuesRecord,
            GrantRecord,
        ):
            db.query(model).filter(model.member_id == member.MemberID).delete(
                synchronize_session=False
            )
        db.delete(member)
        db.commit()
    except Exception:
        db.rollback()
        raise


def remaining_days(permanent_delete_at: datetime | None) -> int:
    if not permanent_delete_at:
        return 0

    if permanent_delete_at.tzinfo is None:
        permanent_delete_at = permanent_delete_at.replace(tzinfo=timezone.utc)

    seconds = (permanent_delete_at - utcnow()).total_seconds()
    return max(0, ceil(seconds / 86400))


def purge_expired_archived_members(db: Session) -> int:
    """Permanently delete archived members whose 10-day retention has ended."""
    now = utcnow()

    expired = (
        db.query(addMember)
        .filter(
            addMember.archived_at.isnot(None),
            addMember.permanent_delete_at.isnot(None),
            addMember.permanent_delete_at <= now,
        )
        .all()
    )

    if not expired:
        return 0

    try:
        for member in expired:
            db.delete(member)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return len(expired)
