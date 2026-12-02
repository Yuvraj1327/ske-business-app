import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String
from sqlalchemy.dialects.postgresql import ENUM, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, new_uuid, utcnow

PaymentMethodEnum = ENUM(
    "cash", "upi", "bank_transfer", "cheque", name="payment_method_enum", create_type=False
)
PaymentStateEnum = ENUM(
    "pending",
    "cleared",
    "cancelled",
    # Added in migration 012: salesman collections wait for approval; a cleared
    # cheque that later comes back is "bounced".
    "awaiting_approval",
    "rejected",
    "bounced",
    name="payment_state_enum",
    create_type=False,
)


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("customers.id"), nullable=False)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("sales.id"), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    payment_method: Mapped[str] = mapped_column(PaymentMethodEnum, nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(PaymentStateEnum, nullable=False, default="cleared")
    received_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    notes: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approval_note: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    cheque_detail: Mapped["ChequeDetail | None"] = relationship(
        back_populates="payment", uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )


class ChequeDetail(Base):
    __tablename__ = "cheque_details"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("payments.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    cheque_number: Mapped[str] = mapped_column(String, nullable=False)
    cheque_date: Mapped[date] = mapped_column(Date, nullable=False)
    bank_name: Mapped[str] = mapped_column(String, nullable=False)
    cleared_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Full lifecycle (migration 012): received -> deposited -> cleared | bounced
    cheque_status: Mapped[str] = mapped_column(String, nullable=False, default="received")
    deposit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    deposit_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bank_accounts.id"), nullable=True
    )
    bounce_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    bounce_note: Mapped[str | None] = mapped_column(String, nullable=True)
    bounce_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)

    payment: Mapped["Payment"] = relationship(back_populates="cheque_detail")


class PaymentAllocation(Base):
    """Part of one payment applied to one specific sale (pay-against-bills)."""

    __tablename__ = "payment_allocations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("payments.id", ondelete="CASCADE"), nullable=False
    )
    sale_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("sales.id"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# cheque_details.deposit_account_id references bank_accounts: make sure that
# table is registered whenever payments are (e.g. in tests that create_all()).
import app.models.bank  # noqa: E402,F401
