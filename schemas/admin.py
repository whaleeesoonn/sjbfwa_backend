from pydantic import BaseModel


class Config:
        from_attributes = True


# --- Admin login (default credentials from .env) ---
class AdminLoginRequest(BaseModel):
    username: str
    password: str