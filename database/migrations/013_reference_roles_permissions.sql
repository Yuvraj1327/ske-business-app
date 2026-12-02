-- ============================================================================
-- Sai Krishna Enterprises — Migration 013: Roles & permissions for the
-- reference-project features
-- ============================================================================
-- Additive and idempotent (same pattern as migrations 002/003/004):
--   * new permission keys for the new modules (admin gets all of them)
--   * new 'manager' role (staff role: everything except user/role management)
--   * new 'pending' role (self-signed-up user waiting for an admin to assign a
--     real role — deliberately has NO permissions)
-- ============================================================================

insert into permissions (key, module, description)
select v.key, v.module, v.description
from (values
  ('payments.approve',    'payments',   'Approve or reject salesman collections'),
  ('audit.view',          'audit',      'View the activity log'),
  ('settings.manage',     'settings',   'Edit business details (UPI / bank) and app settings'),
  ('bank.manage',         'bank',       'Bank & cash book, contra entries, reconciliation, cash count'),
  ('purchases.manage',    'purchases',  'Suppliers, purchase bills and supplier payments'),
  ('payroll.manage',      'payroll',    'Staff, attendance, advances, recurring expenses and pay runs'),
  ('picklists.settle',    'picklists',  'Dispatch, settle and undo picklist handovers; agent shortage ledger'),
  ('agents.track',        'agents',     'See delivery agents'' live location'),
  ('backup.export',       'backup',     'Download the full Excel backup')
) as v(key, module, description)
where not exists (select 1 from permissions p where p.key = v.key);

-- Admin gets every permission that exists (including the ones above).
insert into role_permissions (role_id, permission_id)
select (select id from roles where name = 'admin'), p.id
from permissions p
where not exists (
  select 1 from role_permissions rp
  where rp.role_id = (select id from roles where name = 'admin') and rp.permission_id = p.id
);

-- Roles
insert into roles (name, description)
select 'manager', 'Office staff: everything except user and role management'
where not exists (select 1 from roles where name = 'manager');

insert into roles (name, description)
select 'pending', 'Signed up and waiting for an admin to assign a role (no access)'
where not exists (select 1 from roles where name = 'pending');

-- Manager permissions
insert into role_permissions (role_id, permission_id)
select (select id from roles where name = 'manager'), p.id
from permissions p
where p.key in (
  'dashboard.view',
  'customers.view_all', 'customers.view_assigned', 'customers.create', 'customers.edit',
  'products.manage',
  'sales.create', 'sales.view_all', 'sales.view_assigned', 'sales.cancel',
  'invoices.view',
  'payments.create', 'payments.manage_cheque_status', 'payments.approve',
  'returns.create',
  'transactions.manage',
  'expenses.manage',
  'salesmen.manage',
  'reports.view',
  'imports.manage',
  'picklists.manage', 'picklists.view_assigned', 'picklists.settle',
  'settlements.manage', 'settlements.view_assigned',
  'bank.manage', 'purchases.manage', 'payroll.manage',
  'agents.track'
)
and not exists (
  select 1 from role_permissions rp
  where rp.role_id = (select id from roles where name = 'manager') and rp.permission_id = p.id
);
