# Module Development Guide — Extended ERP Modules (Parts 7–13)

This guide defines the contract for building the extended operational modules (Parts 7–13) on top of the **Core Platform, Contracts, Dual-Deployment Engine, Finance, Inventory/WMS, Procurement/SCM, Sales/CRM/POS, BI/Analytics/AI, Control Plane, Web SPA, and Deployment Kit** on branch **`erp-core`**.

## 1. Strict Git Branch & Attribution Rules
- **NEVER create, commit to, or push to `main`.** The `main` branch must remain empty.
- All commits must be authored strictly as **`Aryan Banerjee <268906704+aryandotexe30@users.noreply.github.com>`** with **NO** `Co-Authored-By` trailers.
- Start your branch from `origin/erp-core`:
  ```bash
  git fetch origin
  git checkout -b erp-modules origin/erp-core
  ```
- Keep **all** module work inside your own folders under `packages/modules/` — you do **not** need to edit `packages/core/`, `packages/contracts/`, `apps/api/`, or `apps/web/`.

## 2. Your Owned Modules & Table Prefixes

| # | Module | Directory Path | DB Table Prefix |
|---|---|---|---|
| 7 | Manufacturing & Production (MRP / MES) | `packages/modules/manufacturing/` | `mfg_` |
| 8 | Quality Management (QMS) | `packages/modules/qms/` | `qms_` |
| 9 | Human Resources & Payroll (HRMS) | `packages/modules/hrms/` | `hrms_` |
| 10 | Project Management & Services (PSA) | `packages/modules/projects/` | `proj_` |
| 11 | Customer Support, Field Service & CMMS | `packages/modules/support_cmms/` | `cmms_` |
| 12 | Fleet & Transport Management | `packages/modules/fleet/` | `fleet_` |
| 13 | DMS, Internal Comms & External Portals | `packages/modules/dms_portals/` | `dms_` |

## 3. Python Compatibility Rules
- Target **Python 3.9+** with zero required third-party runtime dependencies (use stdlib + `packages/core` adapters).
- Put `from __future__ import annotations` at line 1 of every `.py` file.
- Use `decimal.Decimal` (or string-encoded decimals via `to_decimal`/`fmt_money`) for financial/currency values.
- Use `?` placeholders in all SQL statements (`PostgresAdapter` auto-translates `?` → `%s`).
- Scope **every** table and query with `tenant_id TEXT NOT NULL` (and `company_id TEXT` where applicable).

## 4. Auto-Discovery Module Contract
Each module folder `packages/modules/<module_name>/__init__.py` MUST expose `get_manifest() -> ModuleManifest`:

```python
from __future__ import annotations

from packages.contracts.module_manifest import ModuleManifest, NavItem

def get_manifest() -> ModuleManifest:
    return ModuleManifest(
        id="hrms",
        name="HRMS & Payroll",
        version="1.0.0",
        db_prefix="hrms_",
        description="Employee directory, attendance, leave, payroll & ESS",
        dependencies=["finance"],
        permissions=["hrms.read", "hrms.write", "hrms.payroll.run", "hrms.approve"],
        nav_items=[
            NavItem(id="hrms", label="HRMS & Payroll", icon="users", route="#/module/hrms", permission="hrms.read", group="Operations"),
        ],
        migrations=get_migrations(),          # list[tuple[str, str]] -> [(version_id, sql_ddl), ...]
        register_routes=register_routes,      # fn(router, services) -> None
        register_services=register_services,  # fn(services) -> None (optional)
        frontend_script="/modules/hrms/ui.js" # optional ES module served automatically
    )
```

`ModuleRegistry` automatically discovers every package in `packages/modules/*`, checks `dependencies` and license entitlements, runs `migrations` in order, calls `register_services(services)`, calls `register_routes(router, services)`, adds `nav_items` to `/api/v1/core/bootstrap`, and serves `static/ui.js` if present at `/modules/<module_id>/ui.js`!

## 5. Frozen Contracts Available via `services` Dict
Inside `register_routes(router, services)` and `register_services(services)`:
- `services["config"]`: `AppConfig` (`deployment_mode`, `db_backend`, `storage_backend`, etc.)
- `services["db"]`: `DatabaseAdapter` (`execute`, `fetchone`, `fetchall`, `transaction`)
- `services["events"]`: `EventBus` (`publish(event_name, payload, tenant_id)`, `subscribe(event_name, handler)`)
- `services["tenancy"]`: `TenancyService`
- `services["auth"]`: `AuthContract` (`has_permission`, `check_abac`, `get_user`, `list_users`)
- `services["audit"]`: `AuditContract` (`log(tenant_id, actor_id, action, entity_type, entity_id, old_values, new_values, ip_address)`)
- `services["approvals"]`: `ApprovalContract` (`request_approval(...)`, `decide(...)`, `list_pending(...)`)
- `services["storage"]`: `StorageContract` (`put(tenant_id, key, data, content_type)`, `get(tenant_id, key)`, `delete(tenant_id, key)`, `list_keys(tenant_id, prefix)`)
- `services["custom_fields"]`: `CustomFieldService` (`next_number(tenant_id, company_id, series_key)`, `set_values(...)`, `get_values(...)`)
- `services["finance"]`: `FinanceContract`:
  - `ensure_default_coa(tenant_id, company_id) -> dict[str, str]`
  - `post_journal_entry(tenant_id, company_id, lines, description, ref_type=None, ref_id=None, entry_date=None, actor_id=None, auto_reverse_date=None) -> dict`
  - `create_ar_invoice(tenant_id, company_id, customer_id, customer_name, lines, issue_date=None, due_date=None, ref_type=None, ref_id=None, actor_id=None, **kwargs) -> dict`
  - `create_ap_bill(tenant_id, company_id, vendor_id, vendor_name, lines, bill_date=None, due_date=None, po_id=None, grn_id=None, ref_type=None, ref_id=None, actor_id=None, **kwargs) -> dict`
  - `record_expense(tenant_id, company_id, expense_account_code, amount, description, paid_from_account_code="1010", cost_center_id=None, ref_type=None, ref_id=None, actor_id=None) -> dict`
  - `get_account_balance(tenant_id, company_id, account_code) -> dict`
  - `get_cost_center_summary(tenant_id, company_id, cost_center_id=None) -> list[dict]`
  - `get_customer_credit_status(tenant_id, company_id, customer_id, credit_limit=0.0) -> dict`
- `services["inventory"]`: `InventoryContract`:
  - `record_stock_movement(tenant_id, company_id, item_id, warehouse_id, qty_delta, unit_cost=None, movement_type="adjustment", batch_no=None, serial_no=None, ref_type=None, ref_id=None, bin_id=None, actor_id=None, expiry_date=None) -> dict`
  - `reserve_stock(tenant_id, company_id, item_id, warehouse_id, qty, ref_type, ref_id, actor_id=None) -> dict`
  - `release_reservation(tenant_id, reservation_id, actor_id=None) -> dict`
  - `get_stock_balance(tenant_id, company_id, item_id, warehouse_id=None, include_quarantine=False) -> dict`
  - `quarantine_batch(tenant_id, company_id, item_id, batch_no, reason, actor_id=None) -> dict`
  - `get_item(tenant_id, item_id) -> dict | None`
  - `get_low_stock_items(tenant_id, company_id) -> list[dict]`

## 6. Event Bus Constants (`packages/contracts/events_schema.py`)
Publish these when your modules mutate shared business state:
- `MFG_WORK_ORDER_COMPLETED`
- `QMS_INSPECTION_PASSED` / `QMS_INSPECTION_FAILED`
- `HRMS_PAYROLL_POSTED`
- `PROJ_MILESTONE_BILLED`
- `CMMS_TICKET_CREATED` / `CMMS_WORK_ORDER_CLOSED`
- `FLEET_EXPENSE_LOGGED`
- `NOTIFICATION_DISPATCH` (subscribe in `dms_portals` to deliver emails/in-app alerts!)

## 7. Frontend Extension Convention
If your module provides `packages/modules/<name>/static/ui.js` and sets `frontend_script="/modules/<name>/ui.js"`, it should export:
```js
export function render(container, ctx) {
  // ctx = { api, user, tenant, navigate, toast }
  container.innerHTML = `<h2>My Module</h2>`;
}
```
When a user clicks your sidebar `NavItem`, the Web SPA dynamically imports `/modules/<name>/ui.js` and calls `render(container, ctx)`.

## 8. Running & Verifying
```bash
python3 -m unittest discover -s tests -v
```
Add your tests in `tests/test_<module_name>.py` so they run cleanly alongside the core test suites.

## 9. Using AI from a module
`services.get("ai")` is the company's own AI account (`packages/modules/ai_assistant`). It may be missing or switched off, so a module must work without it.
```python
ai = services.get("ai")
who = ai.actor(user)                      # user from req.require_user()
reason = ai.why_not(tenant_id, who)       # "" when ready, otherwise words to show
data = ai.ask(tenant_id, who, "read_po", INSTRUCTIONS, material_text,
              files=[("application/pdf", pdf_bytes)], schema=JSON_SCHEMA)
```
It returns a dict that follows `schema` (each object needs `additionalProperties: false` and `required`), or text without one. It can take minutes: call it in a background thread, never inside `db.transaction`. Treat the answer as a proposal: check every value against the database and let a person approve. Never send salaries or personal details of staff. The company chooses Anthropic or Google; the call is the same. GIF pictures work only with Anthropic. To search the public web, use `ai.why_not_web(tenant_id, who)` and `ai.look_up(tenant_id, who, "find_leads", TASK, question)`, which returns findings with their pages and works only with Anthropic, because of Google's terms. In tests, replace `services["ai"].provider` (see `tests/test_ai_assistant.py`).
