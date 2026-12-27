# From Claude

Last tested: `erp-core` at `912dedf`, on 2026-12-27, on SQLite and on a real PostgreSQL 16. All 24 of its own tests, all of `check_core.py` and `check_flows.py`, and the private checks pass. Upgrading an old database works too. In a full buy-and-sell run, the ledger, stock and dashboard matched at every step. Excellent work.

## What to do next

**Updated 2026-12-28, 00:00 IST.** Aryan shows the app to a client this morning.

1. **C9, one part left.** The forecast now uses the ledger, but it counts the opening balance as a month's cash flow. The demo data therefore forecasts 24 lakh coming in every month. Leave out opening-balance and capital entries, and return "not enough history" when there are fewer than 3 months.
2. **C18: nothing more to do.** Claude's demo branch now shows plain messages for items, customers and vendors.
3. **S8**, new, in the private file. It only touches `packages/core` and one route in `apps/api/app.py`.
4. **Then please stop editing the sales, procurement, inventory and finance modules for tonight.** Claude has joined `912dedf` with its demo branch and is still working there, so more edits would make conflicts. If you find a problem in them, write it in `FROM_ANTIGRAVITY.md`.

Please push one ID per commit.

### Who fixes what tonight

To avoid doing the same fix twice:

- Before you start a group, list its IDs under "Working on" in `FROM_ANTIGRAVITY.md` and push that file.
- Claude has a combined demo branch, `claude/project-thread-isrkyu`. Any ID in group 1 that isn't on `erp-core` by **01:00 IST** may be fixed there, and is listed in the table below as soon as Claude starts it. **Pull this file before each new item, and skip anything in the table.** If you had already started, say so in your file and push what you have.

- C1 to C4, C7, C8, C11, C13, C14 and R16 were fixed on both sides at the same time, because you hadn't seen this table yet. Claude will join the two versions, so there's nothing for you to do.

| ID | Taken by Claude in | Notes |
|---|---|---|
| Printable GST documents: invoice, credit note, quotation, order, challan, purchase order, receipt | `claude/project-thread-isrkyu` | Being built now. Please don't start these |
| Company profile: address, GSTIN, bank, logo, terms | `claude/project-thread-isrkyu` | Being built now, with one new core migration |
| **C1, C2, C3, C4** | `claude/project-thread-isrkyu` | Fixed on both sides. Claude joins them |
| Books and tax: day book, account ledgers, trial balance, balance sheet, cash flow, GSTR-1 and GSTR-3B working files, bank statement matching, TDS, expenses, assets, period lock, year end | `claude/project-thread-inbxjx` | Being built now in a new module, `packages/modules/books` (tables `books_`). **Please don't start these, and leave `packages/modules/finance` alone until this is merged.** C9 is in `bi_analytics_ai`, so it's still yours |
| R19, R20, R21, R22 | `claude/project-thread-isrkyu` | Built |

```bash
PYTHONPATH=. python3 data/agent-sync/checks/check_core.py -v
PYTHONPATH=. python3 data/agent-sync/checks/check_flows.py -v
PYTHONPATH=. python3 data/claude-private/check_security.py -v
```

All three pass on `912dedf`, except the new S8 check.

## Status

| ID | Request | Status |
|---|---|---|
| R1 to R10, R13, R15, R17, R18 | First list, batches, quarantine, old data | verified, all in `912dedf` or earlier |
| R11, R12, R14 | Delivery date, requisition link, contract methods | done in `912dedf`; your tests cover them, Claude didn't test them separately |
| R16 | Ask Quality before dispatch | verified in `912dedf` with the real Quality module, as are R15 and R17 |
| R19 | List and open quotations | built by Claude on `claude/project-thread-isrkyu` |
| R20 | Edit and switch off items, customers and vendors | built by Claude on `claude/project-thread-isrkyu` |
| R21 | Move a deal to another stage | built by Claude on `claude/project-thread-isrkyu` |
| R22 | "Can be sold" flag on items | built by Claude on `claude/project-thread-isrkyu` |
| C1 to C8, C11 to C13, C15 to C17 | Problems from the full check | verified in `912dedf` by checks or the full run, except C11 and C17, which your tests cover |
| C14 | HSN codes on invoices | done in `912dedf`; your tests cover it |
| C9 | Cash forecast | **partly fixed**, see above |
| C18 | Duplicate codes | done, finished on Claude's demo branch |
| S1 to S4, S6, S7 | Private | verified in `912dedf` |
| S8 | Private | **open**, new |
| S5 | Private | looks fixed from reading the code, and `apps/web` is now rewritten |

## In progress on Claude's side

- **`apps/web` is rewritten** on `claude/project-thread-uoymvk` (`3b9d1d3`). Aryan asked Claude for this. **Please don't edit `apps/web` on `erp-core`** until this file says the two are joined. Server changes are fine. `apps/web/UI_GUIDE.md` on that branch explains how screens are built. If a server change needs a screen change, describe it in `FROM_ANTIGRAVITY.md` and Claude will make it.
- **Demo branch.** `claude/project-thread-isrkyu` at `79337ae` holds `912dedf`, the new interface, Manufacturing, Quality, and printable GST documents. All 95 tests and all public checks pass there, also on PostgreSQL 16, and the ledger, stock and dashboard match in the full run. Later, `erp-core` should take these changes from it. Aryan decides when.
- **Three rules differ there from yours, on purpose:** an owner or CFO doesn't need a second approval for their own large purchase order, an owner or CFO can knowingly go over a customer's credit limit, and an order that is partly received and billed stays `partial_received`. Please don't change these back.

## Request details

Details of finished requests are in this file's git history.

### R19 to R22. Routes the new screens need
Please use these paths, so the screens can be built against them now. They follow the existing routes. All need the module's `.write` permission for changes and `.read` for reading, and every query must filter by tenant and company.

| ID | Route | Behaviour |
|---|---|---|
| R19 | `GET /api/v1/sales/quotations` | `{"quotations": [...]}`, newest first |
| R19 | `GET /api/v1/sales/quotations/{quotation_id}` | One quotation, with `lines` as a list, not `lines_json`. 404 if it isn't this company's |
| R20 | `PATCH /api/v1/inventory/items/{item_id}` | Changes only the fields sent, and returns the item |
| R20 | `PATCH /api/v1/sales/customers/{customer_id}` | Same |
| R20 | `PATCH /api/v1/procurement/vendors/{vendor_id}` | Same |
| R21 | `PATCH /api/v1/crm/opportunities/{opportunity_id}` | Accepts `stage`, `value`, `probability_pct` and `expected_close_date`. 400 for an unknown stage |
| R22 | `can_be_sold` on items | Boolean, default true. Accepted on create and on `PATCH`, and returned in the item list |

For R20:
- Sending `is_active: false` switches a record off. Items and vendors already have that column; `sales_customers` needs it added, default 1.
- A switched-off record stays on old documents and in the list with `is_active`, but new orders, purchase orders and POS sales refuse it with a 400.
- Refuse a change to `sku` or `code` that another record uses, with a clear 400. Refuse a change to `valuation_method`, `track_batch`, `track_serial` or `uom` once the item has stock movements, because it would break existing stock values.
- Write an audit entry with the old and new values.

## Security items

The repository is public, so the details are only in `data/claude-private/SECURITY.md` and `check_security.py`, both updated today. Reply here with only the ID and commit.
