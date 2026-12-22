"""Database-backed idempotency for financial and member write requests.

A request that supplies an ``Idempotency-Key`` header is reserved in
PostgreSQL before its business handler runs.  The reservation, the business
change, and the stored response are committed together, so concurrent
duplicates cannot create duplicate records and failed requests release their
key for a legitimate retry.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.models import IdempotencyKey

IDEMPOTENCY_TTL = timedelta(hours=24)
PROCESSING_TIMEOUT = timedelta(minutes=5)
MAX_KEY_LENGTH = 255


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def normalize_idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None

    key = value.strip()
    if not key:
        return None

    if len(key) > MAX_KEY_LENGTH:
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key header must be 255 characters or fewer.",
        )

    if any(ord(char) < 32 or ord(char) == 127 for char in key):
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key header contains invalid characters.",
        )

    return key


def hash_request(operation: str, data: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"operation": operation, "data": data},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _find_row(
    db: Session,
    admin_id: str,
    operation: str,
    key: str,
) -> IdempotencyKey | None:
    return (
        db.query(IdempotencyKey)
        .filter(
            IdempotencyKey.admin_id == admin_id,
            IdempotencyKey.operation == operation,
            IdempotencyKey.idempotency_key == key,
        )
        .first()
    )


def _delete_row(db: Session, row_id: int) -> None:
    db.query(IdempotencyKey).filter(IdempotencyKey.id == row_id).delete(
        synchronize_session=False
    )
    db.commit()


def _claim_or_replay(
    db: Session,
    *,
    admin_id: str,
    operation: str,
    key: str,
    request_hash: str,
) -> tuple[dict[str, Any] | None, int | None]:
    """Return ``(replayed_body, None)`` or ``(None, new_row_id)``."""
    now = _utcnow()

    for _ in range(3):
        row = _find_row(db, admin_id, operation, key)

        if row is not None:
            expires_at = _as_utc(row.expires_at)
            if expires_at is not None and expires_at <= now:
                _delete_row(db, row.id)
                continue

            if row.request_hash != request_hash:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Idempotency-Key was already used with a different "
                        "request payload."
                    ),
                )

            if row.status == "completed":
                try:
                    body = json.loads(row.response_body or "{}")
                except (TypeError, ValueError):
                    raise HTTPException(
                        status_code=500,
                        detail="Stored idempotent response could not be read.",
                    )
                return body, None

            updated_at = _as_utc(row.updated_at or row.created_at) or now
            if now - updated_at > PROCESSING_TIMEOUT:
                # A crashed worker left this reservation behind; release it.
                _delete_row(db, row.id)
                continue

            raise HTTPException(
                status_code=409,
                detail=(
                    "A request with this Idempotency-Key is currently being "
                    "processed. Please retry shortly."
                ),
            )

        new_row = IdempotencyKey(
            idempotency_key=key,
            admin_id=admin_id,
            operation=operation,
            request_hash=request_hash,
            status="processing",
            expires_at=now + IDEMPOTENCY_TTL,
            created_at=now,
            updated_at=now,
        )
        db.add(new_row)
        try:
            db.flush()
            row_id = new_row.id
            db.commit()
            return None, row_id
        except IntegrityError:
            # Another concurrent request claimed the same key first.
            db.rollback()
            continue

    raise HTTPException(
        status_code=409,
        detail="Could not reserve this Idempotency-Key. Please retry.",
    )


def _release_reservation(db: Session, row_id: int) -> None:
    try:
        db.rollback()
        db.query(IdempotencyKey).filter(
            IdempotencyKey.id == row_id,
            IdempotencyKey.status == "processing",
        ).delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()


def run_idempotent(
    db: Session,
    *,
    idempotency_key: str | None,
    admin_id: str,
    operation: str,
    request_hash: str,
    handler: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """Execute ``handler`` at most once for a given key and admin/operation.

    Handlers must only flush/flush-like changes and must not commit; this
    function commits the business change and the stored response in one
    transaction.
    """
    key = normalize_idempotency_key(idempotency_key)

    if key is None:
        try:
            result = handler()
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise

    replay, row_id = _claim_or_replay(
        db,
        admin_id=admin_id,
        operation=operation,
        key=key,
        request_hash=request_hash,
    )
    if replay is not None:
        return replay

    try:
        result = handler()
        row = db.get(IdempotencyKey, row_id)
        if row is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "The idempotency record expired before the request "
                    "completed. Please retry."
                ),
            )
        now = _utcnow()
        row.status = "completed"
        row.response_status = 200
        row.response_body = json.dumps(result, default=str)
        row.updated_at = now
        row.expires_at = now + IDEMPOTENCY_TTL
        db.commit()
        return result
    except Exception:
        _release_reservation(db, row_id)
        raise


def purge_expired_idempotency_keys(db: Session) -> int:
    """Remove expired/completed keys and stale processing reservations."""
    now = _utcnow()
    stale_before = now - PROCESSING_TIMEOUT

    try:
        rows = (
            db.query(IdempotencyKey)
            .filter(
                (IdempotencyKey.expires_at <= now)
                | (
                    (IdempotencyKey.status == "processing")
                    & (IdempotencyKey.updated_at <= stale_before)
                )
            )
            .all()
        )
        if not rows:
            return 0

        for row in rows:
            db.delete(row)
        db.commit()
        return len(rows)
    except Exception:
        db.rollback()
        raise
