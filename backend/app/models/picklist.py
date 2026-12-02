import uuid
from datetime import datetime
from decimal import Decimal

from datetime import date

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import ENUM, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, new_uuid, utcnow

PicklistItemStatusEnum = ENUM(
    "pending", "cash", "online", "credit", "cheque", name="picklist_item_status_enum", create_type=False
)


class Picklist(Base):
    __tablename__ = "picklists"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    picklist_no: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    delivery_agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    psr_route: Mapped[str | None] = mapped_column(String, nullable=True)
    raw_delivery_agent_label: Mapped[str | None] = mapped_column(String, nullable=True)
    import_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("import_jobs.id"), nullable=True)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Delivery stages (migration 012): assigned -> dispatched -> delivered ->
    # submitted -> settled. Rows created before the migration read as
    # 'dispatched', i.e. they keep working exactly as before.
    stage: Mapped[str] = mapped_column(String, nullable=False, default="dispatched")
    delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    warehouse: Mapped[str | None] = mapped_column(String, nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    carried_from_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("picklists.id"), nullable=True)
    carried_to_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("picklists.id"), nullable=True)
    agent_denominations: Mapped[dict | None] = mapped_column(JSONB().with_variant(JSON(), "sqlite"), nullable=True)

    items: Mapped[list["PicklistItem"]] = relationship(
        back_populates="picklist", cascade="all, delete-orphan", lazy="selectin"
    )


class PicklistItem(Base):
    __tablename__ = "picklist_items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    picklist_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("picklists.id", ondelete="CASCADE"), nullable=False
    )
    row_no: Mapped[int] = mapped_column(Integer, nullable=False)
    invoice_number: Mapped[str] = mapped_column(String, nullable=False)
    customer_code: Mapped[str | None] = mapped_column(String, nullable=True)
    customer_name: Mapped[str] = mapped_column(String, nullable=False)
    salesman_label: Mapped[str | None] = mapped_column(String, nullable=True)
    amount_payable: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("customers.id"), nullable=True)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("sales.id"), nullable=True)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("payments.id"), nullable=True)
    status: Mapped[str] = mapped_column(PicklistItemStatusEnum, nullable=False, default="pending")
    # Amount collected by cheque — only non-zero when status == "cheque".
    cheque_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    # Salesman chosen by the Delivery Agent to handle this Credit/Udhaar row —
    # only set when status == "credit".
    credit_salesman_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    # Reference-feature fields (migration 012).
    is_held: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_carried: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    invoice_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    credit_note: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    sales_route: Mapped[str | None] = mapped_column(String, nullable=True)
    delivery_route: Mapped[str | None] = mapped_column(String, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivered_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivered_accuracy: Mapped[int | None] = mapped_column(Integer, nullable=True)
    collected_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    picklist: Mapped["Picklist"] = relationship(back_populates="items")
    credit_salesman: Mapped["User | None"] = relationship(foreign_keys=[credit_salesman_id], lazy="selectin")
