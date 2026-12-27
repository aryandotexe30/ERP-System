from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import Request, Router


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    books, gst, bank = services["books"], services["gst_returns"], services["bank_matching"]
    base = "/api/v1/books"

    def _key(req: Request) -> Any:
        return req.tenant_id, req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    def _span(req: Request) -> Any:
        return req.query.get("start", ""), req.query.get("end", "")

    def _read(path: str, answer: Any) -> None:
        router.get(base + path, permission="finance.read", tags=["Books"])(answer)

    def _write(path: str, answer: Any) -> None:
        router.post(base + path, permission="finance.write", tags=["Books"])(answer)

    _read("/trial-balance", lambda r: books.trial_balance(*_key(r), *_span(r)))
    _read("/balance-sheet", lambda r: books.balance_sheet(*_key(r), r.query.get("on", "")))
    _read("/cash-flow", lambda r: books.cash_flow(*_key(r), *_span(r)))
    _read("/day-book", lambda r: books.day_book(*_key(r), *_span(r)))
    _read("/ledger/{code}", lambda r: books.account_ledger(*_key(r), r.path_params["code"], *_span(r)))
    _read("/journal/{journal_id}", lambda r: books.journal(*_key(r), r.path_params["journal_id"]))

    _read("/gstr1/{period}", lambda r: gst.gstr1(*_key(r), r.path_params["period"]))
    _read("/gstr1/{period}/file", lambda r: gst.gstr1_file(*_key(r), r.path_params["period"]))
    _read("/gstr3b/{period}", lambda r: gst.gstr3b(*_key(r), r.path_params["period"]))
    _write("/gstr3b/{period}/credit", lambda r: gst.save_credit(*_key(r), r.path_params["period"], r.json_dict(), r.require_user()["id"]))

    _read("/banks", lambda r: {"accounts": bank.accounts(*_key(r))})
    _write("/banks", lambda r: bank.add_account(*_key(r), r.json_dict(), r.require_user()["id"]))
    _read("/banks/{bank_id}/reconciliation", lambda r: bank.reconciliation(*_key(r), r.path_params["bank_id"], r.query.get("on", "")))
    _write("/banks/{bank_id}/statement", lambda r: bank.import_statement(*_key(r), r.path_params["bank_id"], str(r.json_dict().get("name", "")), str(r.json_dict().get("content", "")), r.require_user()["id"]))
    _write("/banks/{bank_id}/match", lambda r: {"matched": bank.match_again(*_key(r), r.path_params["bank_id"])})
    _read("/bank-lines/{line_id}/choices", lambda r: {"entries": bank.choices(*_key(r), r.path_params["line_id"])})
    _write("/bank-lines/{line_id}/match", lambda r: bank.match(*_key(r), r.path_params["line_id"], str(r.json_dict().get("entry_id", "")), r.require_user()["id"]))
    _write("/bank-lines/{line_id}/unmatch", lambda r: bank.unmatch(*_key(r), r.path_params["line_id"], r.require_user()["id"]))
    _write("/bank-lines/{line_id}/record", lambda r: bank.record(*_key(r), r.path_params["line_id"], r.json_dict(), r.require_user()["id"]))
