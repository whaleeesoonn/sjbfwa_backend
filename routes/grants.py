from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from auth.dependencies import get_current_admin, get_current_user
from database import get_db
from models.models import GovernmentGrant
from schemas.grants import (
    GovernmentGrantCreate,
    GovernmentGrantOut,
    GovernmentGrantUpdate,
)

router = APIRouter(prefix="/grants", tags=["Government Grants"])

GRANT_STATUSES = {"Announced", "Ongoing", "Completed", "Cancelled"}


def _get_grant_or_404(grant_id: int, db: Session) -> GovernmentGrant:
    grant = db.query(GovernmentGrant).filter(GovernmentGrant.id == grant_id).first()
    if not grant:
        raise HTTPException(status_code=404, detail="Government grant not found")
    return grant


@router.get("/", response_model=list[GovernmentGrantOut])
def list_government_grants(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    return (
        db.query(GovernmentGrant)
        .order_by(GovernmentGrant.date.desc(), GovernmentGrant.id.desc())
        .all()
    )


@router.post("/", response_model=GovernmentGrantOut, status_code=201)
def create_government_grant(
    payload: GovernmentGrantCreate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    grant = GovernmentGrant(
        title=payload.title.strip(),
        agency=payload.agency.strip(),
        description=payload.description.strip(),
        amount=payload.amount,
        date=payload.date,
        status=payload.status,
        remarks=(payload.remarks or "").strip() or None,
    )
    db.add(grant)
    db.commit()
    db.refresh(grant)
    return grant


@router.put("/{grant_id}", response_model=GovernmentGrantOut)
def update_government_grant(
    grant_id: int,
    payload: GovernmentGrantUpdate,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    grant = _get_grant_or_404(grant_id, db)
    updates = payload.model_dump(exclude_unset=True)

    if "status" in updates and updates["status"] not in GRANT_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid grant status")

    for field, value in updates.items():
        if field in {"title", "agency", "description"} and isinstance(value, str):
            value = value.strip()
        if field == "remarks":
            value = (value or "").strip() or None
        setattr(grant, field, value)

    db.commit()
    db.refresh(grant)
    return grant


@router.delete("/{grant_id}")
def delete_government_grant(
    grant_id: int,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_admin),
):
    grant = _get_grant_or_404(grant_id, db)
    db.delete(grant)
    db.commit()

    return {
        "success": True,
        "message": "Government grant deleted successfully",
        "id": grant_id,
    }
