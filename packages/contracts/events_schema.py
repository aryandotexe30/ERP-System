from __future__ import annotations

"""Typed domain event name constants for cross-module decoupling."""

# Core & Security
CORE_TENANT_CREATED = "core.tenant.created"
CORE_USER_CREATED = "core.user.created"
CORE_APPROVAL_REQUESTED = "core.approval.requested"
CORE_APPROVAL_DECIDED = "core.approval.decided"

# Finance & Accounting
FINANCE_JOURNAL_POSTED = "finance.journal.posted"
FINANCE_AR_INVOICE_CREATED = "finance.ar_invoice.created"
FINANCE_AP_BILL_CREATED = "finance.ap_bill.created"
FINANCE_PAYMENT_RECORDED = "finance.payment.recorded"
FINANCE_PERIOD_LOCKED = "finance.period.locked"

# Inventory & WMS
INVENTORY_STOCK_MOVED = "inventory.stock.moved"
INVENTORY_STOCK_LOW = "inventory.stock.low"
INVENTORY_BATCH_QUARANTINED = "inventory.batch.quarantined"
INVENTORY_CYCLE_COUNT_POSTED = "inventory.cycle_count.posted"

# Procurement & SCM
PROCUREMENT_PO_CREATED = "procurement.po.created"
PROCUREMENT_PO_APPROVED = "procurement.po.approved"
PROCUREMENT_GRN_RECEIVED = "procurement.grn.received"
PROCUREMENT_LANDED_COST_APPLIED = "procurement.landed_cost.applied"

# Sales, CRM & POS
SALES_LEAD_CREATED = "sales.lead.created"
SALES_ORDER_CONFIRMED = "sales.order.confirmed"
SALES_DELIVERY_DISPATCHED = "sales.delivery.dispatched"
SALES_RMA_PROCESSED = "sales.rma.processed"
POS_ORDER_SYNCED = "pos.order.synced"

# Extended Operational Event Contracts (Parts 7–13)
MFG_WORK_ORDER_COMPLETED = "mfg.work_order.completed"
QMS_INSPECTION_PASSED = "qms.inspection.passed"
QMS_INSPECTION_FAILED = "qms.inspection.failed"
HRMS_PAYROLL_POSTED = "hrms.payroll.posted"
PROJ_MILESTONE_BILLED = "proj.milestone.billed"
CMMS_TICKET_CREATED = "cmms.ticket.created"
CMMS_WORK_ORDER_CLOSED = "cmms.work_order.closed"
FLEET_EXPENSE_LOGGED = "fleet.expense.logged"
NOTIFICATION_DISPATCH = "dms.notification.dispatch"
