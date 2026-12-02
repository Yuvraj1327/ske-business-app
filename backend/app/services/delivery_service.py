"""
Delivery workflow on top of the existing picklists (reference-project
features, adapted to SKE's "post at confirmation" money model):

    assigned -> dispatched -> delivered -> submitted -> settled

  * Items are confirmed (cash / online / credit / cheque) while the picklist is
    `dispatched` — that is what already creates the Payments / outstanding.
  * `finish_deliveries` closes the round (nothing may still be pending unless
    it was put on hold); the agent then `submit_accounts` (optionally with a
    note-and-coin count); a manager `settle`s: expected-vs-handed-over cash,
    online and cheque, stock shortage, and the shortage is charged to the
    agent's ledger. Held items are carried to a new next-day picklist.
  * `undo_settle` reverses the settlement record and ledger entry.
"""
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_action
from app.core.exceptions import BusinessRuleError, NotFoundError, PermissionDeniedError, ValidationError
from app.core.security import CurrentUser
from app.models.delivery_ext import AgentLedgerEntry, AgentLocation, PicklistSettlement
from app.models.picklist import Picklist, PicklistItem
from app.models.role import Role
from app.models.user import User
from app.repositories.picklist_repo import PicklistRepository
from app.schemas.common import money_str
from app.schemas.picklist import (
    AgentAccountResponse,
    AgentLedgerEntryResponse,
    AgentLocationResponse,
    PicklistItemResponse,
    PicklistScanResponse,
    PicklistSettleRequest,
)

ZERO = Decimal("0")
_LIVE_WINDOW = timedelta(minutes=30)


def _manages(user: CurrentUser) -> bool:
    return user.is_admin or user.has_permission("picklists.manage")


def _settles(user: CurrentUser) -> bool:
    return user.is_admin or user.has_permission("picklists.settle")


class DeliveryService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.picklists = PicklistRepository(db)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    async def _get(self, picklist_id: uuid.UUID) -> Picklist:
        picklist = await self.picklists.get_by_id(picklist_id)
        if picklist is None:
            raise NotFoundError("Picklist not found")
        return picklist

    def _check_own_or_manage(self, picklist: Picklist, user: CurrentUser) -> None:
        if _manages(user) or _settles(user):
            return
        if user.has_permission("picklists.view_assigned") and picklist.delivery_agent_id == user.id:
            return
        raise PermissionDeniedError("You do not have access to this picklist.")

    @staticmethod
    def _expected(picklist: Picklist) -> dict[str, Decimal]:
        cash = sum((i.amount_payable for i in picklist.items if i.status == "cash"), ZERO)
        online = sum((i.amount_payable for i in picklist.items if i.status == "online"), ZERO)
        cheque = sum((i.cheque_amount for i in picklist.items if i.status == "cheque"), ZERO)
        return {"cash": cash, "online": online, "cheque": cheque}

    # ------------------------------------------------------------------
    # stage transitions
    # ------------------------------------------------------------------
    async def dispatch(self, picklist_id: uuid.UUID, actor: CurrentUser) -> Picklist:
        if not _manages(actor):
            raise PermissionDeniedError("Only the office can dispatch a picklist.")
        picklist = await self._get(picklist_id)
        if picklist.stage != "assigned":
            raise BusinessRuleError(f"This picklist is '{picklist.stage}' and cannot be dispatched.")
        picklist.stage = "dispatched"
        picklist.dispatched_at = datetime.utcnow()
        log_action(self.db, actor, "picklist.dispatch", f"Picklist {picklist.picklist_no} dispatched", "picklist", picklist.id)
        await self.db.commit()
        return picklist

    async def hold_item(self, item_id: uuid.UUID, hold: bool, actor: CurrentUser) -> PicklistItem:
        item = await self.picklists.get_item(item_id)
        if item is None:
            raise NotFoundError("Picklist item not found")
        self._check_own_or_manage(item.picklist, actor)
        if item.picklist.stage != "dispatched":
            raise BusinessRuleError("Items can only be held while the picklist is out for delivery.")
        if item.status != "pending":
            raise BusinessRuleError("This delivery is already recorded and cannot be held.")
        item.is_held = hold
        await self.db.commit()
        return item

    async def finish_deliveries(self, picklist_id: uuid.UUID, actor: CurrentUser) -> Picklist:
        picklist = await self._get(picklist_id)
        self._check_own_or_manage(picklist, actor)
        if picklist.stage != "dispatched":
            raise BusinessRuleError(f"This picklist is '{picklist.stage}', not out for delivery.")
        pending = [i for i in picklist.items if i.status == "pending" and not i.is_held]
        if pending:
            raise BusinessRuleError(
                f"{len(pending)} item(s) are still pending. Record each delivery or put it on hold first."
            )
        picklist.stage = "delivered"
        picklist.delivered_at = datetime.utcnow()
        log_action(self.db, actor, "picklist.delivered", f"Deliveries finished: {picklist.picklist_no}", "picklist", picklist.id)
        await self.db.commit()
        return picklist

    async def submit_accounts(
        self, picklist_id: uuid.UUID, denominations: dict[str, int] | None, actor: CurrentUser
    ) -> Picklist:
        picklist = await self._get(picklist_id)
        self._check_own_or_manage(picklist, actor)
        if picklist.stage != "delivered":
            raise BusinessRuleError("Finish the deliveries before submitting accounts.")
        picklist.stage = "submitted"
        picklist.submitted_at = datetime.utcnow()
        picklist.submitted_by = actor.id
        picklist.agent_denominations = denominations
        log_action(self.db, actor, "picklist.submit", f"Accounts submitted: {picklist.picklist_no}", "picklist", picklist.id)
        await self.db.commit()
        return picklist

    async def settle(self, picklist_id: uuid.UUID, payload: PicklistSettleRequest, actor: CurrentUser) -> Picklist:
        if not _settles(actor):
            raise PermissionDeniedError("You do not have permission to settle picklists.")
        picklist = await self._get(picklist_id)
        if picklist.stage not in {"delivered", "submitted"}:
            raise BusinessRuleError("Only a delivered or submitted picklist can be settled.")

        exp = self._expected(picklist)
        handed = {
            "cash": exp["cash"] if payload.handed_cash is None else payload.handed_cash,
            "online": exp["online"] if payload.handed_online is None else payload.handed_online,
            "cheque": exp["cheque"] if payload.handed_cheque is None else payload.handed_cheque,
        }
        gap = sum((exp[k] - handed[k] for k in exp), ZERO)
        shortage = max(ZERO, gap) + payload.stock_shortage
        denominations = payload.denominations if payload.denominations is not None else picklist.agent_denominations

        try:
            self.db.add(
                PicklistSettlement(
                    picklist_id=picklist.id,
                    expected_cash=exp["cash"],
                    expected_online=exp["online"],
                    expected_cheque=exp["cheque"],
                    handed_cash=handed["cash"],
                    handed_online=handed["online"],
                    handed_cheque=handed["cheque"],
                    upi_reference=payload.upi_reference,
                    stock_shortage=payload.stock_shortage,
                    shortage_total=shortage,
                    assigned_to_agent=payload.assign_to_agent,
                    denominations=denominations,
                    note=payload.note,
                    settled_by=actor.id,
                )
            )
            if payload.assign_to_agent and shortage > 0:
                self.db.add(
                    AgentLedgerEntry(
                        agent_id=picklist.delivery_agent_id,
                        picklist_id=picklist.id,
                        kind="shortage",
                        amount=shortage,
                        entry_date=date.today(),
                        note=payload.note or f"Short on {picklist.picklist_no}",
                        created_by=actor.id,
                    )
                )

            carried = [i for i in picklist.items if i.is_held and i.status == "pending" and not i.is_carried]
            if carried:
                await self._carry_forward(picklist, carried, actor)

            picklist.stage = "settled"
            picklist.settled_at = datetime.utcnow()
            log_action(
                self.db, actor, "picklist.settle",
                f"Picklist settled: {picklist.picklist_no} · shortage {money_str(shortage)}", "picklist", picklist.id,
            )
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return picklist

    async def _carry_forward(self, picklist: Picklist, items: list[PicklistItem], actor: CurrentUser) -> None:
        n = (
            await self.db.execute(select(func.count()).select_from(Picklist).where(Picklist.carried_from_id == picklist.id))
        ).scalar_one()
        new_no = f"{picklist.picklist_no}-N{n + 1}"
        nxt = Picklist(
            picklist_no=new_no,
            delivery_agent_id=picklist.delivery_agent_id,
            psr_route=picklist.psr_route,
            raw_delivery_agent_label=picklist.raw_delivery_agent_label,
            total_amount=sum((i.amount_payable for i in items), ZERO),
            created_by=actor.id,
            stage="assigned",
            warehouse=picklist.warehouse,
            delivery_date=date.today() + timedelta(days=1),
            carried_from_id=picklist.id,
        )
        for idx, i in enumerate(items, start=1):
            nxt.items.append(
                PicklistItem(
                    row_no=idx,
                    invoice_number=i.invoice_number,
                    customer_code=i.customer_code,
                    customer_name=i.customer_name,
                    salesman_label=i.salesman_label,
                    amount_payable=i.amount_payable,
                    customer_id=i.customer_id,
                    sale_id=i.sale_id,
                    status="pending",
                    invoice_amount=i.invoice_amount,
                    credit_note=i.credit_note,
                    sales_route=i.sales_route,
                    delivery_route=i.delivery_route,
                )
            )
            i.is_carried = True
        self.db.add(nxt)
        await self.db.flush()
        picklist.carried_to_id = nxt.id

    async def undo_settle(self, picklist_id: uuid.UUID, actor: CurrentUser) -> Picklist:
        if not _settles(actor):
            raise PermissionDeniedError("You do not have permission to undo a settlement.")
        picklist = await self._get(picklist_id)
        if picklist.stage != "settled":
            raise BusinessRuleError("This picklist is not settled.")
        try:
            if picklist.carried_to_id is not None:
                nxt = await self.picklists.get_by_id(picklist.carried_to_id)
                if nxt is not None:
                    if any(i.status != "pending" for i in nxt.items) or nxt.stage not in {"assigned"}:
                        raise BusinessRuleError(
                            "The next-day picklist for held items has already been worked on, so this settlement can't be undone."
                        )
                    await self.db.delete(nxt)
                picklist.carried_to_id = None
                for i in picklist.items:
                    i.is_carried = False
            row = (
                await self.db.execute(select(PicklistSettlement).where(PicklistSettlement.picklist_id == picklist.id))
            ).scalar_one_or_none()
            if row is not None:
                await self.db.delete(row)
            ledger = await self.db.execute(
                select(AgentLedgerEntry).where(AgentLedgerEntry.picklist_id == picklist.id, AgentLedgerEntry.kind == "shortage")
            )
            for entry in ledger.scalars().all():
                await self.db.delete(entry)
            picklist.stage = "submitted" if picklist.submitted_at else "delivered"
            picklist.settled_at = None
            log_action(self.db, actor, "picklist.undo_settle", f"Settlement undone: {picklist.picklist_no}", "picklist", picklist.id)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return picklist

    # ------------------------------------------------------------------
    # QR scan + labels
    # ------------------------------------------------------------------
    @staticmethod
    def parse_code(raw: str) -> str:
        """QR payload is `SKE|<picklist id>|<invoice number>`; a plain invoice
        number typed by hand works too."""
        parts = raw.strip().split("|")
        return "|".join(parts[2:]).strip() if parts[0] == "SKE" and len(parts) >= 3 else raw.strip()

    async def scan(self, picklist_id: uuid.UUID, payload, actor: CurrentUser) -> PicklistScanResponse:
        picklist = await self._get(picklist_id)
        self._check_own_or_manage(picklist, actor)
        if picklist.stage != "dispatched":
            raise BusinessRuleError("Scanning is only available while the picklist is out for delivery.")
        invoice = self.parse_code(payload.code).lower()
        item = next((i for i in picklist.items if i.invoice_number.lower() == invoice), None)
        if item is None:
            raise NotFoundError(f"Bill {payload.code.strip()} is not on this picklist.")
        already = item.delivered_at is not None
        if not already:
            item.delivered_at = datetime.utcnow()
            item.is_held = False
            if payload.lat is not None and payload.lng is not None:
                item.delivered_lat, item.delivered_lng, item.delivered_accuracy = payload.lat, payload.lng, payload.accuracy
            await self.db.commit()
            await self.db.refresh(item)
        return PicklistScanResponse(already_delivered=already, item=PicklistItemResponse.from_model(item))

    async def qr_labels_pdf(self, picklist_id: uuid.UUID, actor: CurrentUser) -> tuple[Picklist, bytes]:
        if not _manages(actor):
            raise PermissionDeniedError("Only the office can print bill labels.")
        picklist = await self._get(picklist_id)
        from reportlab.graphics import renderPDF
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        pdf = canvas.Canvas(buf, pagesize=A4)
        page_w, page_h = A4
        cols, rows = 3, 7
        cell_w, cell_h = (page_w - 20 * mm) / cols, (page_h - 30 * mm) / rows
        items = sorted(picklist.items, key=lambda i: i.row_no)
        per_page = cols * rows
        for idx, item in enumerate(items):
            slot = idx % per_page
            if slot == 0:
                if idx:
                    pdf.showPage()
                pdf.setFont("Helvetica-Bold", 11)
                pdf.drawString(10 * mm, page_h - 12 * mm, f"Picklist {picklist.picklist_no} - stick each label on its bill")
            col, row = slot % cols, slot // cols
            x = 10 * mm + col * cell_w
            y = page_h - 20 * mm - (row + 1) * cell_h
            pdf.setDash(2, 2)
            pdf.rect(x + 1 * mm, y + 1 * mm, cell_w - 2 * mm, cell_h - 2 * mm)
            pdf.setDash()
            widget = QrCodeWidget(f"SKE|{picklist.id}|{item.invoice_number}")
            bx0, by0, bx1, by1 = widget.getBounds()
            size = 24 * mm
            drawing = Drawing(size, size, transform=[size / (bx1 - bx0), 0, 0, size / (by1 - by0), 0, 0])
            drawing.add(widget)
            renderPDF.draw(drawing, pdf, x + 3 * mm, y + cell_h - size - 4 * mm)
            pdf.setFont("Helvetica-Bold", 9)
            pdf.drawString(x + size + 6 * mm, y + cell_h - 10 * mm, item.invoice_number[:22])
            pdf.setFont("Helvetica", 8)
            pdf.drawString(x + size + 6 * mm, y + cell_h - 15 * mm, item.customer_name[:24])
            pdf.drawString(x + size + 6 * mm, y + cell_h - 20 * mm, f"Rs {money_str(item.amount_payable)}")
        pdf.save()
        return picklist, buf.getvalue()

    # ------------------------------------------------------------------
    # agent ledger + accounts
    # ------------------------------------------------------------------
    async def _agent_totals(self, agent_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[Decimal, Decimal]]:
        if not agent_ids:
            return {}
        rows = (
            await self.db.execute(
                select(AgentLedgerEntry.agent_id, AgentLedgerEntry.kind, func.coalesce(func.sum(AgentLedgerEntry.amount), 0))
                .where(AgentLedgerEntry.agent_id.in_(agent_ids))
                .group_by(AgentLedgerEntry.agent_id, AgentLedgerEntry.kind)
            )
        ).all()
        out: dict[uuid.UUID, list[Decimal]] = {a: [ZERO, ZERO] for a in agent_ids}
        for agent_id, kind, total in rows:
            out[agent_id][0 if kind == "shortage" else 1] = Decimal(total)
        return {a: (v[0], v[1]) for a, v in out.items()}

    async def agent_accounts(self, actor: CurrentUser, only_agent: uuid.UUID | None = None) -> list[AgentAccountResponse]:
        stmt = select(User).join(Role, Role.id == User.role_id).where(Role.name == "delivery_agent", User.is_active.is_(True))
        if only_agent:
            stmt = stmt.where(User.id == only_agent)
        agents = list((await self.db.execute(stmt.order_by(User.full_name))).scalars().all())
        totals = await self._agent_totals([a.id for a in agents])
        agent_ids = [a.id for a in agents]
        stats: dict[uuid.UUID, tuple[int, int]] = {}
        done: dict[uuid.UUID, int] = {}
        if agent_ids:
            for agent_id, n_lists, n_items in (
                await self.db.execute(
                    select(Picklist.delivery_agent_id, func.count(func.distinct(Picklist.id)), func.count(PicklistItem.id))
                    .join(PicklistItem, PicklistItem.picklist_id == Picklist.id)
                    .where(Picklist.delivery_agent_id.in_(agent_ids))
                    .group_by(Picklist.delivery_agent_id)
                )
            ).all():
                stats[agent_id] = (n_lists, n_items)
            for agent_id, n in (
                await self.db.execute(
                    select(Picklist.delivery_agent_id, func.count(PicklistItem.id))
                    .join(PicklistItem, PicklistItem.picklist_id == Picklist.id)
                    .where(Picklist.delivery_agent_id.in_(agent_ids), PicklistItem.status != "pending")
                    .group_by(Picklist.delivery_agent_id)
                )
            ).all():
                done[agent_id] = n
        out = []
        for a in agents:
            sh, rc = totals.get(a.id, (ZERO, ZERO))
            n_lists, n_items = stats.get(a.id, (0, 0))
            out.append(
                AgentAccountResponse(
                    agent_id=a.id,
                    agent_name=a.full_name,
                    phone=a.phone,
                    shortage_total=money_str(sh),
                    recovery_total=money_str(rc),
                    balance_due=money_str(sh - rc),
                    picklists=n_lists,
                    items_total=n_items,
                    items_delivered=done.get(a.id, 0),
                )
            )
        return out

    async def agent_ledger(self, agent_id: uuid.UUID, actor: CurrentUser) -> AgentAccountResponse:
        if not (_settles(actor) or _manages(actor) or actor.id == agent_id):
            raise PermissionDeniedError("You can only see your own balance.")
        accounts = await self.agent_accounts(actor, agent_id)
        if not accounts:
            raise NotFoundError("Delivery agent not found")
        account = accounts[0]
        entries = (
            await self.db.execute(
                select(AgentLedgerEntry, Picklist.picklist_no, User.full_name)
                .outerjoin(Picklist, Picklist.id == AgentLedgerEntry.picklist_id)
                .outerjoin(User, User.id == AgentLedgerEntry.created_by)
                .where(AgentLedgerEntry.agent_id == agent_id)
                .order_by(AgentLedgerEntry.entry_date.desc(), AgentLedgerEntry.created_at.desc())
                .limit(100)
            )
        ).all()
        account.entries = [
            AgentLedgerEntryResponse(
                id=e.id, kind=e.kind, amount=money_str(e.amount), entry_date=e.entry_date, note=e.note,
                picklist_no=no, created_by_name=by,
            )
            for e, no, by in entries
        ]
        return account

    async def record_recovery(self, agent_id: uuid.UUID, payload, actor: CurrentUser) -> AgentAccountResponse:
        if not _settles(actor):
            raise PermissionDeniedError("You do not have permission to record recoveries.")
        accounts = await self.agent_accounts(actor, agent_id)
        if not accounts:
            raise NotFoundError("Delivery agent not found")
        due = Decimal(accounts[0].balance_due)
        if due <= 0:
            raise BusinessRuleError("This agent has nothing due.")
        if payload.amount > due:
            raise ValidationError(f"Recovery ({money_str(payload.amount)}) is more than the amount due ({money_str(due)}).", field="amount")
        self.db.add(
            AgentLedgerEntry(
                agent_id=agent_id,
                kind="recovery",
                amount=payload.amount,
                entry_date=payload.entry_date or date.today(),
                note=payload.note,
                created_by=actor.id,
            )
        )
        log_action(self.db, actor, "agent.recovery", f"Recovery from {accounts[0].agent_name}: {money_str(payload.amount)}", "user", agent_id)
        await self.db.commit()
        return await self.agent_ledger(agent_id, actor)

    # ------------------------------------------------------------------
    # live location
    # ------------------------------------------------------------------
    async def update_location(self, payload, actor: CurrentUser) -> None:
        if not actor.has_permission("picklists.view_assigned"):
            raise PermissionDeniedError("Location sharing is for delivery agents.")
        row = (await self.db.execute(select(AgentLocation).where(AgentLocation.agent_id == actor.id))).scalar_one_or_none()
        now = datetime.now(timezone.utc)  # timezone-aware: freshness must not depend on the DB server's timezone
        if row is None:
            row = AgentLocation(agent_id=actor.id, lat=payload.lat, lng=payload.lng, accuracy=payload.accuracy, updated_at=now)
            self.db.add(row)
        else:
            row.lat, row.lng, row.accuracy = payload.lat, payload.lng, payload.accuracy
            row.updated_at = now
        await self.db.commit()

    async def stop_sharing(self, actor: CurrentUser) -> None:
        row = (await self.db.execute(select(AgentLocation).where(AgentLocation.agent_id == actor.id))).scalar_one_or_none()
        if row is not None:
            await self.db.delete(row)
            await self.db.commit()

    async def locations(self) -> list[AgentLocationResponse]:
        agents = list(
            (
                await self.db.execute(
                    select(User).join(Role, Role.id == User.role_id).where(Role.name == "delivery_agent", User.is_active.is_(True)).order_by(User.full_name)
                )
            ).scalars().all()
        )
        locs = {l.agent_id: l for l in (await self.db.execute(select(AgentLocation))).scalars().all()}
        now = datetime.now(timezone.utc)
        out = []
        for a in agents:
            loc = locs.get(a.id)
            updated = None
            if loc and loc.updated_at:  # SQLite returns naive values: those are UTC
                updated = loc.updated_at if loc.updated_at.tzinfo else loc.updated_at.replace(tzinfo=timezone.utc)
            out.append(
                AgentLocationResponse(
                    agent_id=a.id,
                    agent_name=a.full_name,
                    lat=loc.lat if loc else None,
                    lng=loc.lng if loc else None,
                    accuracy=loc.accuracy if loc else None,
                    updated_at=loc.updated_at if loc else None,
                    is_live=bool(updated and now - updated < _LIVE_WINDOW),
                )
            )
        return out
