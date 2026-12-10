import jwt
from fastapi import Depends, HTTPException
from fastapi.security import (
    HTTPBearer,
    HTTPAuthorizationCredentials,
)

from config import JWT_SECRET_KEY, JWT_ALGORITHM

security = HTTPBearer()


def _decode_token(credentials: HTTPAuthorizationCredentials) -> dict:
    token = credentials.credentials
    try:
        return jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")


def get_current_admin(credentials: HTTPAuthorizationCredentials = Depends(security)):
    payload = _decode_token(credentials)

    if payload.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    return payload


def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    payload = _decode_token(credentials)

    if payload.get("role") not in ("admin", "user"):
        raise HTTPException(status_code=403, detail="Access denied")

    return payload
