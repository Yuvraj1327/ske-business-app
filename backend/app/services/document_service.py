"""Receipts / invoices as PDF and ready-to-send WhatsApp messages.

The PDFs are drawn server-side (reportlab) so money is never re-computed on
a phone, and they include the 'scan to pay' UPI QR built from the business
details saved in Settings (never hard-coded).
"""
import io
import uuid
from datetime import date
from decimal import Decimal
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError, PermissionDeniedError
from app.core.security import CurrentUser
from app.models.customer import Customer
from app.models.payment import Payment
from app.models.user import User
from app.schemas.common import money_str
from app.schemas.settings import BusinessSettings, MessageResponse
from app.services.balance import customer_outstanding
from app.services.customer_service import CustomerService
from app.services.delivery_service import DeliveryService
from app.services.payment_service import PaymentService, _can_approve
from app.services.report_ext_service import ReportExtService
from app.services.sale_service import SaleService
from app.services.settings_service import SettingsService


def upi_uri(biz: BusinessSettings, amount: Decimal | None = None) -> str | None:
    if not biz.upi_id:
        return None
    uri = f"upi://pay?pa={quote(biz.upi_id)}&pn={quote(biz.business_name)}&cu=INR"
    if amount and amount > 0:
        uri += f"&am={amount:.2f}"
    return uri


def pay_lines(biz: BusinessSettings) -> list[str]:
    lines = [f"Pay to {biz.business_name}"]
    if biz.upi_id:
        lines.append(f"UPI ID: {biz.upi_id}")
    if biz.gpay_number:
        lines.append(f"G Pay / PhonePe: {biz.gpay_number}")
    if biz.bank_name or biz.account_number:
        lines.append(f"Bank: {biz.bank_name} · A/c {biz.account_number} · IFSC {biz.ifsc}".strip(" ·"))
    return lines


class DocumentService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.settings = SettingsService(db)

    # ------------------------------------------------------------------
    # PDF
    # ------------------------------------------------------------------
    async def sale_receipt_pdf(self, sale_id: uuid.UUID, user: CurrentUser) -> tuple[str, bytes]:
        sale = await SaleService(self.db).get_sale(sale_id, user)  # enforces row scoping
        biz = await self.settings.business()
        balance = await customer_outstanding(self.db, sale.customer_id)
        invoice_no = sale.invoice.invoice_number if sale.invoice else str(sale.id)[:8]
        rows = [
            ("Date", sale.sale_date.strftime("%d %b %Y")),
            ("Customer", sale.customer_name),
            ("Subtotal", f"Rs {sale.subtotal}"),
        ]
        if Decimal(sale.discount_amount) > 0:
            rows.append(("Discount", f"- Rs {sale.discount_amount}"))
        rows += [("Bill amount", f"Rs {sale.total_amount}"), ("Paid", f"Rs {sale.paid_amount}"),
                 ("Balance on this bill", f"Rs {sale.outstanding_amount}"), ("Customer total outstanding", f"Rs {money_str(balance)}")]
        items = [(i.product_name, i.quantity, i.unit_price, i.line_total) for i in sale.items]
        return invoice_no, self._pdf(f"Invoice {invoice_no}", biz, rows, items, Decimal(sale.outstanding_amount))

    async def payment_receipt_pdf(self, payment_id: uuid.UUID, user: CurrentUser) -> tuple[str, bytes]:
        payment = (await self.db.execute(select(Payment).where(Payment.id == payment_id))).scalar_one_or_none()
        if payment is None:
            raise NotFoundError("Payment not found")
        customer = (await self.db.execute(select(Customer).where(Customer.id == payment.customer_id))).scalar_one()
        if not _can_approve(user) and customer.assigned_salesman_id != user.id and payment.received_by != user.id:
            raise PermissionDeniedError("You do not have access to this receipt.")
        response = (await PaymentService(self.db)._build_responses([payment]))[0]
        biz = await self.settings.business()
        balance = await customer_outstanding(self.db, customer.id)
        rows = [
            ("Date", payment.payment_date.strftime("%d %b %Y")),
            ("Customer", customer.name),
            ("Paid by", payment.payment_method.replace("_", " ").title()),
            ("Amount received", f"Rs {money_str(payment.amount)}"),
        ]
        if response.cheque_detail:
            rows.append(("Cheque", f"#{response.cheque_detail.cheque_number} · {response.cheque_detail.bank_name}"))
        for b in response.bills:
            rows.append((f"Against {b.invoice_number or 'bill'}", f"Rs {b.amount}"))
        if payment.status != "cleared":
            rows.append(("Status", payment.status.replace("_", " ").title()))
        rows.append(("Outstanding balance", f"Rs {money_str(balance)}"))
        return str(payment.id)[:8], self._pdf("Receipt", biz, rows, [], balance)

    @staticmethod
    def _pdf(title: str, biz: BusinessSettings, rows, items, due: Decimal) -> bytes:
        from reportlab.graphics import renderPDF
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        pdf = canvas.Canvas(buf, pagesize=A4)
        w, h = A4
        y = h - 20 * mm
        pdf.setFont("Helvetica-Bold", 16)
        pdf.drawString(20 * mm, y, biz.business_name)
        y -= 6 * mm
        pdf.setFont("Helvetica", 9)
        for extra in (biz.address, f"GSTIN: {biz.gstin}" if biz.gstin else ""):
            if extra:
                pdf.drawString(20 * mm, y, extra[:100])
                y -= 4.5 * mm
        y -= 4 * mm
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawString(20 * mm, y, title)
        y -= 8 * mm
        pdf.setFont("Helvetica", 10)
        for label, value in rows:
            pdf.drawString(20 * mm, y, str(label))
            pdf.drawRightString(w - 20 * mm, y, str(value)[:70])
            pdf.line(20 * mm, y - 1.5 * mm, w - 20 * mm, y - 1.5 * mm)
            y -= 7 * mm
        if items:
            y -= 3 * mm
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(20 * mm, y, "Item")
            pdf.drawRightString(w - 80 * mm, y, "Qty")
            pdf.drawRightString(w - 50 * mm, y, "Rate")
            pdf.drawRightString(w - 20 * mm, y, "Amount")
            y -= 6 * mm
            pdf.setFont("Helvetica", 10)
            for name, qty, rate, total in items:
                if y < 70 * mm:
                    pdf.showPage()
                    y = h - 25 * mm
                    pdf.setFont("Helvetica", 10)
                pdf.drawString(20 * mm, y, str(name)[:44])
                pdf.drawRightString(w - 80 * mm, y, str(qty))
                pdf.drawRightString(w - 50 * mm, y, str(rate))
                pdf.drawRightString(w - 20 * mm, y, str(total))
                y -= 6 * mm
        uri = upi_uri(biz, due if due > 0 else None)
        y = min(y - 8 * mm, 70 * mm)
        if uri:
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(20 * mm, y + 38 * mm, "Scan to pay")
            widget = QrCodeWidget(uri)
            x0, y0, x1, y1 = widget.getBounds()
            size = 32 * mm
            drawing = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
            drawing.add(widget)
            renderPDF.draw(drawing, pdf, 20 * mm, y)
        pdf.setFont("Helvetica", 9)
        ty = y + 28 * mm
        for line in pay_lines(biz):
            pdf.drawString(60 * mm, ty, line[:80])
            ty -= 5 * mm
        pdf.save()
        return buf.getvalue()

    # ------------------------------------------------------------------
    # WhatsApp text
    # ------------------------------------------------------------------
    async def _tx_count(self) -> int:
        return (await self.settings.general()).tx_count

    async def customer_message(self, customer_id: uuid.UUID, user: CurrentUser) -> MessageResponse:
        customer_svc = CustomerService(self.db)
        customer = await customer_svc._get_scoped(customer_id, user)
        biz = await self.settings.business()
        ledger = await customer_svc.get_ledger(customer_id, user)
        n = await self._tx_count()
        recent = ledger.entries[-n:][::-1]
        lines = [f"{biz.short_name} · Account statement", f"Dear {customer.name},", f"Outstanding as on {date.today().strftime('%d %b %Y')}: Rs {ledger.outstanding}"]
        if recent:
            lines.append(f"\nLast {len(recent)} transactions:")
            for e in recent:
                sign = "+" if Decimal(e.debit) > 0 else "-"
                amount = e.debit if Decimal(e.debit) > 0 else e.credit
                lines.append(f"{e.entry_date.strftime('%d %b')} {e.reference_label}: {sign}Rs {amount}")
        if Decimal(ledger.outstanding) > 0:
            lines += ["", *pay_lines(biz)]
        lines.append("\nThank you.")
        return MessageResponse(phone=_wa_number(customer.phone), text="\n".join(lines))

    async def payment_message(self, payment_id: uuid.UUID, user: CurrentUser) -> MessageResponse:
        payment = (await self.db.execute(select(Payment).where(Payment.id == payment_id))).scalar_one_or_none()
        if payment is None:
            raise NotFoundError("Payment not found")
        customer = (await self.db.execute(select(Customer).where(Customer.id == payment.customer_id))).scalar_one()
        if not _can_approve(user) and customer.assigned_salesman_id != user.id and payment.received_by != user.id:
            raise PermissionDeniedError("You do not have access to this payment.")
        biz = await self.settings.business()
        balance = await customer_outstanding(self.db, customer.id)
        lines = [
            f"{biz.short_name} · Receipt",
            f"Dear {customer.name},",
            f"Received Rs {money_str(payment.amount)} by {payment.payment_method.replace('_', ' ')} on {payment.payment_date.strftime('%d %b %Y')}.",
            f"Outstanding balance: Rs {money_str(balance)}",
        ]
        if balance > 0:
            lines += ["", *pay_lines(biz)]
        lines.append("\nThank you.")
        return MessageResponse(phone=_wa_number(customer.phone), text="\n".join(lines))

    async def salesman_message(self, salesman_id: uuid.UUID) -> MessageResponse:
        salesman = (await self.db.execute(select(User).where(User.id == salesman_id))).scalar_one_or_none()
        if salesman is None:
            raise NotFoundError("Salesman not found")
        biz = await self.settings.business()
        report = await ReportExtService(self.db).credit_by_salesman()
        row = next((r for r in report.rows if r.salesman_id == str(salesman_id)), None)
        lines = [f"{biz.short_name} · Credit report", f"Hello {salesman.full_name},"]
        if row:
            lines += [
                f"Credit given: Rs {row.given}",
                f"Received: Rs {row.received}",
                f"Still open: Rs {row.open}",
                f"Customers: {row.customers} · their total outstanding Rs {row.customer_outstanding}",
            ]
        else:
            lines.append("No credit entries yet.")
        return MessageResponse(phone=_wa_number(salesman.phone), text="\n".join(lines))

    async def agent_message(self, agent_id: uuid.UUID, user: CurrentUser) -> MessageResponse:
        account = await DeliveryService(self.db).agent_ledger(agent_id, user)
        biz = await self.settings.business()
        agent = (await self.db.execute(select(User).where(User.id == agent_id))).scalar_one()
        due = Decimal(account.balance_due)
        lines = [f"{biz.short_name} · Account", f"Hello {account.agent_name},"]
        lines.append(
            f"You owe the office Rs {money_str(due)}." if due > 0 else
            (f"The office owes you Rs {money_str(-due)}." if due < 0 else "Nothing is due.")
        )
        for e in account.entries[:5]:
            lines.append(f"{e.entry_date.strftime('%d %b')} {'Shortage' if e.kind == 'shortage' else 'Recovery'}: Rs {e.amount}")
        return MessageResponse(phone=_wa_number(agent.phone), text="\n".join(lines))


def _wa_number(phone: str | None) -> str | None:
    digits = "".join(c for c in (phone or "") if c.isdigit())
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        digits = "91" + digits
    return digits or None
