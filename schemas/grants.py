from datetime import date
from typing import Literal, Optional
from pydantic import BaseModel, Field

MAX_AMOUNT = 100_000_000

GrantStatus = Literal["Announced", "Ongoing", "Completed", "Cancelled"]


class GovernmentGrantCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    agency: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=5000)
    amount: float = Field(gt=0, le=MAX_AMOUNT)
    date: date
    status: GrantStatus = "Announced"
    remarks: Optional[str] = Field(default=None, max_length=5000)


class GovernmentGrantUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    agency: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, min_length=1, max_length=5000)
    amount: Optional[float] = Field(default=None, gt=0, le=MAX_AMOUNT)
    date: Optional[date] = None
    status: Optional[GrantStatus] = None
    remarks: Optional[str] = Field(default=None, max_length=5000)


class GovernmentGrantOut(BaseModel):
    id: int
    title: str
    agency: str
    description: str
    amount: float
    date: date
    status: str
    remarks: Optional[str] = None

    class Config:
        from_attributes = True
