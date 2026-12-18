
from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, Date, Float, ForeignKey, Index, Text
from sqlalchemy.orm import relationship
from database import Base
from sqlalchemy.sql import func



class Admin(Base):
    __tablename__ = "admins"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(150), nullable=False)
    username = Column(String, unique=True, nullable=False, index=True)
    email = Column(String, unique=True, nullable=False)
    salt = Column(String, nullable=False)
    password_hash = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class addMember(Base):
    __tablename__ = "addmembers"

    MemberID = Column(
        String(20),
        primary_key=True,
        unique=True,
        nullable=False,
        index=True
    )

    fullname = Column(
        String(150),
        nullable=False
    )

    date_joined = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    password_hash = Column(
        String(255),
        nullable=False
    )

    # Soft-deletion / archive fields. A member with archived_at set is not an
    # active member and is permanently deleted after permanent_delete_at.
    archived_at = Column(DateTime(timezone=True), nullable=True, index=True)
    permanent_delete_at = Column(DateTime(timezone=True), nullable=True, index=True)

    savings_records = relationship("SavingsRecord", back_populates="member", cascade="all, delete-orphan")
    loan_records = relationship("LoanRecord", back_populates="member", cascade="all, delete-orphan")
    dues_records = relationship("DuesRecord", back_populates="member", cascade="all, delete-orphan")
    grant_records = relationship("GrantRecord", back_populates="member", cascade="all, delete-orphan")
    penalty_records = relationship("PenaltyRecord", back_populates="member", cascade="all, delete-orphan")


class SavingsRecord(Base):
    __tablename__ = "savings_records"

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(String(20), ForeignKey("addmembers.MemberID", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(String(20), nullable=False)  # "Deposit" | "Withdrawal"
    amount = Column(Float, nullable=False)  # signed: + deposit, - withdrawal
    date = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    member = relationship("addMember", back_populates="savings_records")


class LoanRecord(Base):
    __tablename__ = "loan_records"

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(String(20), ForeignKey("addmembers.MemberID", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(String(20), nullable=False)  # "New Loan" | "Payment"
    amount = Column(Float, nullable=False)  # signed: + new loan, - payment
    date = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    member = relationship("addMember", back_populates="loan_records")


class DuesRecord(Base):
    __tablename__ = "dues_records"

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(String(20), ForeignKey("addmembers.MemberID", ondelete="CASCADE"), nullable=False, index=True)
    month = Column(String(20), nullable=False)
    amount = Column(Float, nullable=False)
    date = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    member = relationship("addMember", back_populates="dues_records")


class GrantRecord(Base):
    __tablename__ = "grant_records"

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(String(20), ForeignKey("addmembers.MemberID", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(String(20), nullable=False, default="Deposit")  # "Deposit" | "Withdrawal"
    purpose = Column(String(255), nullable=False)
    amount = Column(Float, nullable=False)  # signed: + deposit, - withdrawal
    date = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    member = relationship("addMember", back_populates="grant_records")


class PenaltyRecord(Base):
    __tablename__ = "penalty_records"

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(String(20), ForeignKey("addmembers.MemberID", ondelete="CASCADE"), nullable=False, index=True)
    reason = Column(String(255), nullable=False)
    amount = Column(Float, nullable=False)
    status = Column(String(20), nullable=False, default="Pending")  # "Pending" | "Paid"
    date = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Automatic loan penalty tracking. Manual penalties leave these NULL.
    loan_record_id = Column(Integer, ForeignKey("loan_records.id", ondelete="SET NULL"), nullable=True, index=True)
    penalty_period = Column(Integer, nullable=True)
    source = Column(String(20), nullable=False, default="Manual")  # "Manual" | "Automatic"

    member = relationship("addMember", back_populates="penalty_records")

    __table_args__ = (
        Index(
            "uq_penalty_loan_period",
            "loan_record_id",
            "penalty_period",
            unique=True,
            postgresql_where=(loan_record_id.isnot(None)),
        ),
    )


class GovernmentGrant(Base):
    """Association-level government grant program (not a member disbursement)."""

    __tablename__ = "government_grants"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    agency = Column(String(200), nullable=False)
    description = Column(Text, nullable=False)
    amount = Column(Float, nullable=False)
    date = Column(Date, nullable=False)
    status = Column(String(30), nullable=False, default="Announced")
    remarks = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )