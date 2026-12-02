-- ============================================================================
-- Sai Krishna Enterprises — Migration 012: Reference-project feature set
-- ============================================================================
-- Adds the schema for the features of the client's "SKE Ledger" reference
-- project, adapted to the existing Supabase/FastAPI model:
--   * collection approval (payments.awaiting_approval / rejected / bounced)
--   * full cheque lifecycle (received -> deposited -> cleared / bounced)
--   * pay-against-bills (payment_allocations)
--   * customer master fields (route, category, credit limit, credit flag,
--     opening balance)
--   * business settings (app_settings), activity log columns
--   * bank & cash book (bank_accounts, bank_entries, bank_reconciliation,
--     cash_counts)
--   * purchases / suppliers
--   * staff, attendance, advances, recurring expenses, pay runs
--   * delivery stages, agent handover settlement, agent shortage ledger,
--     agent live location, per-item delivery stamps
--
-- Purely additive and safe to re-run. Nothing is dropped or renamed, so the
-- existing app keeps working before and after this runs. NOTE: the three new
-- payment_state_enum values are NOT used inside this file (a freshly added
-- enum value can't be used in the same transaction) — the backend uses them.
-- ============================================================================

alter type payment_state_enum add value if not exists 'awaiting_approval';
alter type payment_state_enum add value if not exists 'rejected';
alter type payment_state_enum add value if not exists 'bounced';

-- ---------------------------------------------------------------------------
-- Payments: approval trail
-- ---------------------------------------------------------------------------
alter table payments
  add column if not exists approved_by uuid references users(id),
  add column if not exists approved_at timestamptz,
  add column if not exists approval_note text;

-- ---------------------------------------------------------------------------
-- Bank accounts (created before cheque_details gets its deposit-account FK)
-- ---------------------------------------------------------------------------
create table if not exists bank_accounts (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  kind text not null default 'bank' check (kind in ('cash', 'bank')),
  opening_balance numeric(12,2) not null default 0,
  statement_balance numeric(12,2),
  statement_date date,
  is_active boolean not null default true,
  created_at timestamptz not null default now()
);
create unique index if not exists idx_bank_accounts_single_cash on bank_accounts(kind) where kind = 'cash';

insert into bank_accounts (name, kind)
select 'Cash in hand', 'cash' where not exists (select 1 from bank_accounts where kind = 'cash');
insert into bank_accounts (name, kind)
select 'Bank account', 'bank' where not exists (select 1 from bank_accounts where kind = 'bank');

-- ---------------------------------------------------------------------------
-- Cheque lifecycle
-- ---------------------------------------------------------------------------
alter table cheque_details
  add column if not exists cheque_status text not null default 'received'
    check (cheque_status in ('received', 'deposited', 'cleared', 'bounced')),
  add column if not exists deposit_date date,
  add column if not exists deposit_account_id uuid references bank_accounts(id),
  add column if not exists bounce_date date,
  add column if not exists bounce_note text,
  add column if not exists bounce_fee numeric(12,2) not null default 0 check (bounce_fee >= 0);

-- Backfill existing cheques from the old pending/cleared/cancelled model.
update cheque_details set cheque_status = 'cleared' where cleared_date is not null and cheque_status = 'received';
update cheque_details cd set cheque_status = 'bounced'
  from payments p where p.id = cd.payment_id and p.status::text = 'cancelled' and cd.cheque_status = 'received';

-- ---------------------------------------------------------------------------
-- Pay-against-bills
-- ---------------------------------------------------------------------------
create table if not exists payment_allocations (
  id uuid primary key default gen_random_uuid(),
  payment_id uuid not null references payments(id) on delete cascade,
  sale_id uuid not null references sales(id),
  amount numeric(12,2) not null check (amount > 0),
  created_at timestamptz not null default now()
);
create index if not exists idx_payment_allocations_payment on payment_allocations(payment_id);
create index if not exists idx_payment_allocations_sale on payment_allocations(sale_id);

-- ---------------------------------------------------------------------------
-- Customer master
-- ---------------------------------------------------------------------------
alter table customers
  add column if not exists route text,
  add column if not exists category text,
  add column if not exists credit_limit numeric(12,2) not null default 0 check (credit_limit >= 0),
  add column if not exists is_credit boolean not null default true,
  add column if not exists opening_balance numeric(12,2) not null default 0 check (opening_balance >= 0);

-- ---------------------------------------------------------------------------
-- Business settings (UPI / bank details shown on receipts, cash opening ...)
-- ---------------------------------------------------------------------------
create table if not exists app_settings (
  key text primary key,
  value jsonb not null default '{}'::jsonb,
  updated_by uuid references users(id),
  updated_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Activity log: human-readable message + index for the newest-first view
-- ---------------------------------------------------------------------------
alter table audit_logs add column if not exists message text;
create index if not exists idx_audit_logs_created on audit_logs(created_at desc);

-- ---------------------------------------------------------------------------
-- Expenses: idempotency key for auto-posted salary / recurring entries
-- ---------------------------------------------------------------------------
alter table expenses add column if not exists auto_key text;
create unique index if not exists idx_expenses_auto_key on expenses(auto_key) where auto_key is not null;

-- ---------------------------------------------------------------------------
-- Bank & cash book
-- ---------------------------------------------------------------------------
create table if not exists bank_entries (
  id uuid primary key default gen_random_uuid(),
  kind text not null check (kind in ('contra', 'charge', 'interest')),
  entry_date date not null default current_date,
  from_account_id uuid references bank_accounts(id),
  to_account_id uuid references bank_accounts(id),
  amount numeric(12,2) not null check (amount > 0),
  reference text,
  note text,
  created_by uuid references users(id),
  created_at timestamptz not null default now()
);
create index if not exists idx_bank_entries_date on bank_entries(entry_date);

create table if not exists bank_reconciliation (
  account_id uuid not null references bank_accounts(id) on delete cascade,
  entry_key text not null,
  marked_by uuid references users(id),
  marked_at timestamptz not null default now(),
  primary key (account_id, entry_key)
);

create table if not exists cash_counts (
  id uuid primary key default gen_random_uuid(),
  count_date date not null default current_date,
  denominations jsonb not null default '{}'::jsonb,
  total numeric(12,2) not null default 0,
  book_balance numeric(12,2),
  difference numeric(12,2),
  note text,
  counted_by uuid references users(id),
  created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Purchases & suppliers
-- ---------------------------------------------------------------------------
create table if not exists suppliers (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  phone text,
  opening_balance numeric(12,2) not null default 0 check (opening_balance >= 0),
  is_active boolean not null default true,
  created_at timestamptz not null default now()
);

create table if not exists purchases (
  id uuid primary key default gen_random_uuid(),
  supplier_id uuid not null references suppliers(id),
  purchase_date date not null default current_date,
  bill_number text,
  amount numeric(12,2) not null check (amount > 0),
  note text,
  created_by uuid references users(id),
  created_at timestamptz not null default now()
);
create index if not exists idx_purchases_supplier on purchases(supplier_id);

create table if not exists supplier_payments (
  id uuid primary key default gen_random_uuid(),
  supplier_id uuid not null references suppliers(id),
  payment_date date not null default current_date,
  amount numeric(12,2) not null check (amount > 0),
  mode text not null default 'bank' check (mode in ('cash', 'upi', 'bank', 'cheque')),
  reference text,
  note text,
  purchase_id uuid references purchases(id),
  created_by uuid references users(id),
  created_at timestamptz not null default now()
);
create index if not exists idx_supplier_payments_supplier on supplier_payments(supplier_id);

-- ---------------------------------------------------------------------------
-- Staff, attendance, advances, recurring expenses, pay runs
-- ---------------------------------------------------------------------------
create table if not exists employees (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  phone text,
  job_title text,
  monthly_salary numeric(12,2) not null default 0 check (monthly_salary >= 0),
  pay_mode text not null default 'cash' check (pay_mode in ('cash', 'upi', 'bank')),
  by_attendance boolean not null default false,
  weekly_off integer not null default 0 check (weekly_off between -1 and 6),
  commission_pct numeric(5,2) not null default 0 check (commission_pct >= 0),
  agent_user_id uuid references users(id),
  start_month text,
  is_active boolean not null default true,
  created_at timestamptz not null default now()
);

create table if not exists attendance (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  month text not null,
  days jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  unique (employee_id, month)
);

create table if not exists staff_advances (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  advance_date date not null default current_date,
  amount numeric(12,2) not null check (amount > 0),
  per_month numeric(12,2) not null default 0 check (per_month >= 0),
  note text,
  created_by uuid references users(id),
  created_at timestamptz not null default now()
);

create table if not exists advance_recoveries (
  id uuid primary key default gen_random_uuid(),
  advance_id uuid not null references staff_advances(id) on delete cascade,
  month text not null,
  amount numeric(12,2) not null check (amount > 0),
  created_at timestamptz not null default now(),
  unique (advance_id, month)
);

create table if not exists recurring_expenses (
  id uuid primary key default gen_random_uuid(),
  category_id uuid not null references expense_categories(id),
  amount numeric(12,2) not null check (amount > 0),
  day_of_month integer not null default 1 check (day_of_month between 1 and 28),
  start_month text,
  pay_mode text not null default 'cash' check (pay_mode in ('cash', 'upi', 'bank')),
  note text,
  skipped_months jsonb not null default '[]'::jsonb,
  is_active boolean not null default true,
  created_at timestamptz not null default now()
);

create table if not exists payruns (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  month text not null,
  basic numeric(12,2) not null default 0,
  commission numeric(12,2) not null default 0,
  advance_deducted numeric(12,2) not null default 0,
  net_paid numeric(12,2) not null default 0,
  pay_mode text not null default 'cash',
  expense_id uuid references expenses(id),
  paid_by uuid references users(id),
  paid_at timestamptz not null default now(),
  unique (employee_id, month)
);

-- ---------------------------------------------------------------------------
-- Delivery: stages, per-item stamps, handover settlement, shortage ledger
-- ---------------------------------------------------------------------------
alter table picklists
  add column if not exists stage text not null default 'dispatched'
    check (stage in ('assigned', 'dispatched', 'delivered', 'submitted', 'settled')),
  add column if not exists delivery_date date,
  add column if not exists warehouse text,
  add column if not exists dispatched_at timestamptz,
  add column if not exists delivered_at timestamptz,
  add column if not exists submitted_at timestamptz,
  add column if not exists submitted_by uuid references users(id),
  add column if not exists settled_at timestamptz,
  add column if not exists carried_from_id uuid references picklists(id),
  add column if not exists carried_to_id uuid references picklists(id),
  add column if not exists agent_denominations jsonb;

alter table picklist_items
  add column if not exists is_held boolean not null default false,
  add column if not exists is_carried boolean not null default false,
  add column if not exists invoice_amount numeric(12,2) not null default 0,
  add column if not exists credit_note numeric(12,2) not null default 0,
  add column if not exists sales_route text,
  add column if not exists delivery_route text,
  add column if not exists delivered_at timestamptz,
  add column if not exists delivered_lat double precision,
  add column if not exists delivered_lng double precision,
  add column if not exists delivered_accuracy integer;

create table if not exists picklist_settlements (
  id uuid primary key default gen_random_uuid(),
  picklist_id uuid not null unique references picklists(id) on delete cascade,
  expected_cash numeric(12,2) not null default 0,
  expected_online numeric(12,2) not null default 0,
  expected_cheque numeric(12,2) not null default 0,
  handed_cash numeric(12,2) not null default 0,
  handed_online numeric(12,2) not null default 0,
  handed_cheque numeric(12,2) not null default 0,
  upi_reference text,
  stock_shortage numeric(12,2) not null default 0,
  shortage_total numeric(12,2) not null default 0,
  assigned_to_agent boolean not null default true,
  denominations jsonb,
  note text,
  settled_by uuid references users(id),
  settled_at timestamptz not null default now()
);

create table if not exists agent_ledger (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references users(id),
  picklist_id uuid references picklists(id) on delete set null,
  kind text not null check (kind in ('shortage', 'recovery')),
  amount numeric(12,2) not null check (amount > 0),
  entry_date date not null default current_date,
  note text,
  created_by uuid references users(id),
  created_at timestamptz not null default now()
);
create index if not exists idx_agent_ledger_agent on agent_ledger(agent_id);

create table if not exists agent_locations (
  agent_id uuid primary key references users(id) on delete cascade,
  lat double precision not null,
  lng double precision not null,
  accuracy integer,
  updated_at timestamptz not null default now()
);
