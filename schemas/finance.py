from datetime import date, datetime
from typing import Literal, Optional
from pydantic import BaseModel


# --- Create payloads (one per finance category) ---
class SavingsCreate(BaseModel):
    type: Literal["Deposit", "Withdrawal"]
    amount: float
    date: date


class LoanCreate(BaseModel):
    type: Literal["New Loan", "Payment"]
    amount: float
    date: date


class DuesCreate(BaseModel):
    month: str
    amount: float
    date: date


class GrantCreate(BaseModel):
    purpose: str
    amount: float
    date: date


class PenaltyCreate(BaseModel):
    reason: str
    amount: float
    status: Literal["Pending", "Paid"] = "Pending"
    date: date


# --- Record responses ---
class SavingsRecordOut(BaseModel):
    date: date
    type: str
    amount: float

    class Config:
        from_attributes = True


class LoanRecordOut(BaseModel):
    date: date
    type: str
    amount: float

    class Config:
        from_attributes = True


class DuesRecordOut(BaseModel):
    date: date
    month: str
    amount: float

    class Config:
        from_attributes = True


class GrantRecordOut(BaseModel):
    date: date
    purpose: str
    amount: float

    class Config:
        from_attributes = True


class PenaltyRecordOut(BaseModel):
    date: date
    reason: str
    amount: float
    status: str

    class Config:
        from_attributes = True


# --- Full member finance profile (mirrors Finance.vue's expected shape) ---
class MemberFinanceProfile(BaseModel):
    id: str
    name: str
    status: str
    joined: Optional[date] = None
    savings: float
    loanBalance: float
    duesPaidCount: int
    grantsReceived: float
    penaltiesOwed: float
    savingsRecords: list[SavingsRecordOut]
    loanRecords: list[LoanRecordOut]
    duesRecords: list[DuesRecordOut]
    grantRecords: list[GrantRecordOut]
    penaltyRecords: list[PenaltyRecordOut]


# --- Admin dashboard summary ---
class FinanceActivityOut(BaseModel):
    id: str
    date: date
    createdAt: Optional[datetime] = None
    memberId: str
    member: str
    type: str
    typeLabel: str
    details: str
    note: Optional[str] = None
    status: Optional[str] = None
    amount: float


class FinanceLoanBalanceOut(BaseModel):
    memberId: str
    member: str
    principal: float
    balance: float
    status: str


class FinanceDashboardTotals(BaseModel):
    members: int
    savings: float
    loan: float
    dues: float
    grants: float
    penalties: float
    penaltiesPending: float
    pendingPenalties: int
    activeLoans: int
    duesPayments: int
    grantsCount: int


class FinanceDashboardSummary(BaseModel):
    totals: FinanceDashboardTotals
    loans: list[FinanceLoanBalanceOut]
    activities: list[FinanceActivityOut]

