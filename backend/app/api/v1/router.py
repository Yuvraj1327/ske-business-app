from fastapi import APIRouter

from app.api.v1 import (
    admin,
    agents,
    audit,
    bank,
    cheques,
    auth,
    customers,
    dashboard,
    documents,
    expenses,
    health,
    imports,
    invoices,
    payments,
    payroll,
    picklists,
    products,
    purchases,
    reports,
    returns,
    roles,
    sales,
    salesmen,
    settings,
    settlements,
    transactions,
    users,
)

api_router = APIRouter()

api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(roles.router)
api_router.include_router(dashboard.router)
api_router.include_router(customers.router)
api_router.include_router(products.router)
api_router.include_router(sales.router)
api_router.include_router(invoices.router)
api_router.include_router(payments.router)
api_router.include_router(transactions.router)
api_router.include_router(returns.router)
api_router.include_router(expenses.router)
api_router.include_router(salesmen.router)
api_router.include_router(reports.router)
api_router.include_router(imports.router)
api_router.include_router(picklists.router)
api_router.include_router(settlements.router)
api_router.include_router(admin.router)
api_router.include_router(audit.router)
api_router.include_router(cheques.router)
api_router.include_router(agents.router)
api_router.include_router(bank.router)
api_router.include_router(purchases.router)
api_router.include_router(payroll.router)
api_router.include_router(documents.router)
api_router.include_router(settings.router)
