from datetime import date, datetime
from typing import Optional
from pydantic import BaseModel, Field


class MemberCreate(BaseModel):
    MemberID: Optional[str] = Field(default=None, max_length=20)
    fullname: str = Field(min_length=1, max_length=150)
    date_joined: date
    password: str = Field(min_length=6, max_length=128)


class MemberLogin(BaseModel):
    MemberID: str = Field(min_length=1, max_length=20)
    password: str = Field(min_length=1, max_length=128)


class MemberResponse(BaseModel):
    MemberID: str
    fullname: str
    date_joined: date

    class Config:
        from_attributes = True


class MemberOut(BaseModel):
    MemberID: str
    fullname: str
    date_joined: Optional[datetime] = None

    class Config:
        from_attributes = True


class PaginatedMembers(BaseModel):
    items: list[MemberOut]
    total: int
    page: int
    limit: int
    total_pages: int
