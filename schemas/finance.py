from datetime import date, datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field

MAX_AMOUNT = 100_000_000


# --- Create payloads (one per finance category) ---
class SavingsCreate(BaseModel):
    type: Literal["Deposit", "Withdrawal"]
    amount: float = Field(gt=0, le=MAX_AMOUNT)
    date: date


class LoanCreate(BaseModel):
    type: Literal["New Loan", "Payment"]
    amount: float = Field(gt=0, le=MAX_AMOUNT)
    date: date


class DuesCreate(BaseModel):
    month: str = Field(min_length=1, max_length=20)
    amount: float = Field(gt=0, le=MAX_AMOUNT)
    date: date


class GrantCreate(BaseModel):
    type: Literal["Deposit", "Withdrawal"] = "Deposit"
    purpose: Optional[str] = Field(default=None, max_length=255)
    amount: float = Field(gt=0, le=MAX_AMOUNT)
    date: date


class PenaltyCreate(BaseModel):
    reason: str = Field(min_length=1, max_length=255)
    amount: float = Field(gt=0, le=MAX_AMOUNT)
    status: Literal["Pending", "Paid"] = "Pending"
    date: date


# --- Record responses ---
class SavingsRecordOut(BaseModel):
    id: int
    date: date
    type: str
    amount: float

    class Config:
        from_attributes = True


class LoanRecordOut(BaseModel):
    id: int
    date: date
    type: str
    amount: float

    class Config:
        from_attributes = True


class DuesRecordOut(BaseModel):
    id: int
    date: date
    month: str
    amount: float

    class Config:
        from_attributes = True


class GrantRecordOut(BaseModel):
    id: int
    date: date
    type: str = "Deposit"
    purpose: str
    amount: float

    class Config:
        from_attributes = True


class PenaltyRecordOut(BaseModel):
    id: int
    date: date
    reason: str
    amount: float
    status: str
    source: str = "Manual"

    class Config:
        from_attributes = True


class LoanPenaltyOut(BaseModel):
    id: int
    loanId: Optional[int] = None
    period: Optional[int] = None
    date: date
    amount: float
    status: str
    reason: str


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
    socialFundsBalance: float = 0
    penaltiesOwed: float
    loanPenaltyTotal: float = 0
    loanPenalties: list[LoanPenaltyOut] = Field(default_factory=list)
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


# --- Transaction editing / searching ---
class FinanceEntryUpdate(BaseModel):
    memberId: str = Field(min_length=3, max_length=20)
    type: Optional[str] = Field(default=None, max_length=20)
    amount: float = Field(gt=0, le=MAX_AMOUNT)
    date: date
    month: Optional[str] = Field(default=None, max_length=20)
    description: Optional[str] = Field(default=None, max_length=255)
    status: Optional[Literal["Pending", "Paid"]] = None


class FinanceTransactionOut(BaseModel):
    key: str
    category: str
    recordId: int
    memberId: str
    member: str
    type: str
    amount: float
    date: date
    createdAt: Optional[datetime] = None
    description: Optional[str] = None
    month: Optional[str] = None
    status: Optional[str] = None
    source: Optional[str] = None


class FinanceTransactionPage(BaseModel):
    items: list[FinanceTransactionOut]
    total: int
    page: int
    limit: int
    total_pages: int


class FinanceSearchResponse(FinanceTransactionPage):
    count: int
    transactions: list[FinanceTransactionOut]
