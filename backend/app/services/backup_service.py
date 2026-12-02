"""One-click Excel backup of the business data (read-only)."""
import io

from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.bank import BankEntry
from app.models.customer import Customer
from app.models.expense import Expense, ExpenseCategory
from app.models.invoice import Invoice
from app.models.payment import ChequeDetail, Payment
from app.models.picklist import Picklist, PicklistItem
from app.models.sale import Sale
from app.models.staff import Employee
from app.models.supplier import Purchase, Supplier, SupplierPayment
from app.models.transaction import Transaction
from app.models.user import User


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        return v
    if hasattr(v, "isoformat"):
        return v.isoformat()
    try:
        return float(v) if v.__class__.__name__ == "Decimal" else str(v)
    except Exception:
        return str(v)


class BackupService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def build(self) -> bytes:
        names = {u.id: u.full_name for u in (await self.db.execute(select(User))).scalars().all()}
        cust = {c.id: c.name for c in (await self.db.execute(select(Customer))).scalars().all()}
        sup = {s.id: s.name for s in (await self.db.execute(select(Supplier))).scalars().all()}
        cats = {c.id: c.name for c in (await self.db.execute(select(ExpenseCategory))).scalars().all()}
        inv = {i.sale_id: i.invoice_number for i in (await self.db.execute(select(Invoice))).scalars().all()}
        cheques = {c.payment_id: c for c in (await self.db.execute(select(ChequeDetail))).scalars().all()}

        wb = Workbook()
        wb.remove(wb.active)

        def sheet(title, head, rows):
            ws = wb.create_sheet(title)
            ws.append(head)
            for c in ws[1]:
                c.font = Font(bold=True)
            for r in rows:
                ws.append([_cell(x) for x in r])

        sheet("Customers", ["Code", "Name", "Phone", "Route", "Type", "Salesman", "Credit limit", "Credit customer", "Opening balance", "Active"],
              [(c.external_code, c.name, c.phone, c.route, c.category, names.get(c.assigned_salesman_id), c.credit_limit, "Yes" if c.is_credit else "No", c.opening_balance, "Yes" if c.is_active else "No")
               for c in (await self.db.execute(select(Customer).order_by(Customer.name))).scalars().all()])
        sheet("Sales", ["Invoice", "Date", "Customer", "Salesman", "Subtotal", "Discount", "Total", "Paid", "Status", "Payment status"],
              [(inv.get(s.id), s.sale_date, cust.get(s.customer_id), names.get(s.salesman_id), s.subtotal, s.discount_amount, s.total_amount, s.paid_amount, s.status, s.payment_status)
               for s in (await self.db.execute(select(Sale).order_by(Sale.sale_date.desc()))).scalars().all()])
        sheet("Payments", ["Date", "Customer", "Mode", "Amount", "Status", "Received by", "Cheque no", "Cheque status", "Notes"],
              [(p.payment_date, cust.get(p.customer_id), p.payment_method, p.amount, p.status, names.get(p.received_by),
                cheques[p.id].cheque_number if p.id in cheques else "", cheques[p.id].cheque_status if p.id in cheques else "", p.notes)
               for p in (await self.db.execute(select(Payment).order_by(Payment.payment_date.desc()))).scalars().all()])
        sheet("Expenses", ["Date", "Category", "Amount", "Status", "Description"],
              [(e.expense_date, cats.get(e.category_id), e.amount, e.status, e.description) for e in (await self.db.execute(select(Expense).order_by(Expense.expense_date.desc()))).scalars().all()])
        sheet("Cash-UPI-Bank", ["Date", "Type", "Direction", "Amount", "Note"],
              [(t.transaction_date, t.transaction_type, t.direction, t.amount, t.reference_note) for t in (await self.db.execute(select(Transaction).order_by(Transaction.transaction_date.desc()))).scalars().all()])
        sheet("Bank entries", ["Date", "Kind", "Amount", "Reference", "Note"],
              [(b.entry_date, b.kind, b.amount, b.reference, b.note) for b in (await self.db.execute(select(BankEntry).order_by(BankEntry.entry_date.desc()))).scalars().all()])
        pl_rows = []
        for p in (await self.db.execute(select(Picklist).order_by(Picklist.created_at.desc()))).scalars().all():
            for i in p.items:
                pl_rows.append((p.picklist_no, p.stage, names.get(p.delivery_agent_id), i.invoice_number, i.customer_name, i.amount_payable, i.status, i.cheque_amount))
        sheet("Picklists", ["Picklist", "Stage", "Agent", "Invoice", "Customer", "Amount payable", "Status", "Cheque amount"], pl_rows)
        sheet("Suppliers", ["Name", "Phone", "Opening balance"], [(s.name, s.phone, s.opening_balance) for s in sup_rows(await self.db.execute(select(Supplier)))])
        sheet("Purchases", ["Date", "Supplier", "Bill", "Amount", "Note"],
              [(p.purchase_date, sup.get(p.supplier_id), p.bill_number, p.amount, p.note) for p in (await self.db.execute(select(Purchase))).scalars().all()])
        sheet("Supplier payments", ["Date", "Supplier", "Mode", "Amount", "Reference"],
              [(p.payment_date, sup.get(p.supplier_id), p.mode, p.amount, p.reference) for p in (await self.db.execute(select(SupplierPayment))).scalars().all()])
        sheet("Staff", ["Name", "Job", "Salary", "By attendance", "Active"],
              [(e.name, e.job_title, e.monthly_salary, "Yes" if e.by_attendance else "No", "Yes" if e.is_active else "No") for e in (await self.db.execute(select(Employee))).scalars().all()])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()


def sup_rows(result):
    return result.scalars().all()
