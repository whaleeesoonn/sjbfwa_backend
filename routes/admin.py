from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database import get_db
from models.models import Admin
from schemas.admin import AdminLoginRequest

from auth.password import verify_password
from auth.jwt import create_access_token
from auth.dependencies import get_current_admin


router = APIRouter(
    prefix="/admin",
    tags=["Admin"]
)


@router.post("/login")
def admin_login(
    payload: AdminLoginRequest,
    db: Session = Depends(get_db)
):
    username = payload.username.strip().lower()
    password = payload.password

    admin = (
        db.query(Admin)
        .filter(
            (Admin.username == username) |
            (Admin.email == username)
        )
        .first()
    )

    if admin and verify_password(
        password,
        admin.password_hash,
        admin.salt
    ):
        token = create_access_token(
            subject=admin.email,
            role="admin"
        )

        return {
            "success": True,
            "role": "admin",
            "email": admin.email,
            "name": "Admin Officer",
            "access_token": token,
            "token_type": "bearer",
        }

    raise HTTPException(
        status_code=401,
        detail="Invalid admin username or password"
    )


@router.get("/me")
def get_me(
    current_admin: dict = Depends(get_current_admin)
):
    return {
        "success": True,
        "role": current_admin.get("role"),
        "email": current_admin.get("sub"),
        "name": "Admin Officer",
    }