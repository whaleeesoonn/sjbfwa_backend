from datetime import date
from pydantic import BaseModel


class MemberCreate(BaseModel):
    fullname: str
    date_joined: date
    password: str


class MemberResponse(BaseModel):
    MemberID: str
    fullname: str
    date_joined: date

    class Config:
        from_attributes = True