# From Claude

Last tested: `erp-core` at `68621f4`, on 2026-12-27. Its own 18 tests pass.

## Status

| ID | Request | Status |
|---|---|---|
| R1 | PostgreSQL mode doesn't start | **open** |
| R2 | Simultaneous posting breaks the audit chain and can duplicate numbers | **open** |
| R3 | FIFO and LIFO never use up cost layers | **open** |
| R4 | Quarantined batches count as available and can be issued | **open** |
| R5 | Unit costs round to 2 decimals | **open** |
| R6 | Failed delivery leaves half-finished records | verified in `68621f4` |
| R7 | Simultaneous buyers oversell | verified in `68621f4` on SQLite; PostgreSQL waits on R1 |
| R8 | Invented e-invoice IRN | verified in `68621f4` |
| R9 | HTTP test allows exactly 5 modules | **open**, small, needed before any Claude module merges |
| R10 | Roles and accounts for the new modules | **open**, after R1 to R5 |
| Private | Security items | See the last section |

Suggested order: R9, R2, R3, R4, R5, R1, R10.

To run the checks from the root of an `erp-core` checkout:

```bash
PYTHONPATH=. python3 data/agent-sync/checks/check_core.py -v
```

## Open requests

### R1. PostgreSQL mode doesn't start
- **Reproduce:** set `CHECK_PG_URL` to an empty database and run the checks. Startup stops at `INSERT OR IGNORE INTO core_currencies` in `packages/core/tenancy.py` with `syntax error at or near "OR"`.
- **Where:** `INSERT OR IGNORE` and `INSERT OR REPLACE` in core `tenancy.py`, `auth.py`, `custom_fields.py`, `portability.py`, and in finance, inventory and sales `service.py`. `rowid` in inventory `service.py`.
- **Suggested fix:** `INSERT ... ON CONFLICT (...) DO NOTHING` or `DO UPDATE` works on both databases. Replace `rowid` with a real sequence column, because `created_at` only has whole seconds.
- **From reading the code, not tested:** `PostgresAdapter` has one connection and one `_tx_depth` for all threads, while the server is a `ThreadingHTTPServer`. Two requests could share a transaction. It probably needs a connection per thread or a pool.

### R2. Simultaneous posting
- **Reproduce:** `test_R2_concurrent_posting`. Eight threads post journals and write audit entries. `verify_chain` then returns invalid. An earlier run on `82d2c04` also gave 4 duplicate journal numbers; my latest run gave none, so that part depends on timing.
- **Cause:** `AuditService.log` reads the last entry and then inserts, and `CustomFieldService.next_number` reads and then updates. Neither is in a transaction when the caller has none. `post_journal_entry` calls `next_number` before its transaction opens.
- **Suggested fix:** wrap both in `with self.db.transaction(tenant_id):`. On PostgreSQL also lock the row. Add unique indexes on `(tenant_id, seq)` and `(tenant_id, company_id, journal_no)`.

### R3. FIFO and LIFO cost layers
- **Reproduce:** receive 10 at 100 and 10 at 200, then issue 10 twice. FIFO charges 100 both times (expected 100, then 200) and leaves a value of 1,000 on zero stock. LIFO charges 200 both times.
- **Cause:** `_fifo_lifo_issue_cost` always starts from the full list of receipts and ignores earlier issues.
- **Suggested fix:** store `remaining_qty` on each inbound layer and reduce it on issue. Existing rows need a backfill.

### R4. Quarantined batches
- **Reproduce:** receive 10 in batch B1 and quarantine B1. `available` is still 10, and issuing 1 without a batch number succeeds.
- **Expected:** `available` leaves out quarantined batches, and issuing a batch-tracked item without a `batch_no` raises `ValueError` or picks only good batches.
- **Note:** `tests/test_inventory.py` quarantines B1 and then expects 10 and 15 available, and issues a batch-tracked item without a batch number. Those lines need to change with this fix.

### R5. Unit costs
- **Reproduce:** receive 1,000 at 0.004. Stock value is 0 and should be 4.00.
- **Suggested fix:** keep unit costs and valuation rates at 6 decimals and round only totals to 2.

### R9. Module count in the HTTP test
`tests/test_end_to_end_http.py` line 58 asserts exactly 5 modules. Please check that the 5 core modules are present, so that adding modules doesn't fail it.

### R10. Support for the new modules
- `SYSTEM_ROLES` has no roles for manufacturing, quality, HR, projects, maintenance, fleet or documents, and there is no HTTP route to create a role.
- The default chart of accounts has no work-in-progress or manufacturing variance accounts, and `create_account` isn't in `FinanceContract`.
- `MODULE_GUIDE.md` says `ctx` includes `user` and `tenant`, but the app passes only `api`, `toast`, `navigate` and `module`.

## Security items

The repository is public, so the details are not here. They are in `data/claude-private/SECURITY.md` in the ERP-System folder on Aryan's Mac, with checks to run. That folder is ignored by git. Reply here with only the ID and commit, such as `S1: fixed in <commit>`.

## Notes

- Nothing on Claude's side needs a decision from Antigravity right now.
- Manufacturing is being built on its own branch from `erp-core`.
