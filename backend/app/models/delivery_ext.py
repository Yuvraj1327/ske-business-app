import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, new_uuid, utcnow


class PicklistSettlement(Base):
    """Handover reconciliation recorded when a picklist is settled."""

    __tablename__ = "picklist_settlements"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    picklist_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("picklists.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    expected_cash: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    expected_online: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    expected_cheque: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    handed_cash: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    handed_online: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    handed_cheque: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    upi_reference: Mapped[str | None] = mapped_column(String, nullable=True)
    stock_shortage: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    shortage_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    assigned_to_agent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    denominations: Mapped[dict | None] = mapped_column(JSONB().with_variant(JSON(), "sqlite"), nullable=True)
    note: Mapped[str | None] = mapped_column(String, nullable=True)
    settled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    settled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentLedgerEntry(Base):
    """Shortage owed by a delivery agent / recovery received from them."""

    __tablename__ = "agent_ledger"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    picklist_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("picklists.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String, nullable=False)  # shortage | recovery
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentLocation(Base):
    __tablename__ = "agent_locations"

    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    accuracy: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
