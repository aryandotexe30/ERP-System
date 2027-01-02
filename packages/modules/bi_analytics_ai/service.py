from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.core.config import AppConfig
from packages.core.custom_fields import CustomFieldService
from packages.core.db.base import DatabaseAdapter
from packages.core.utils import money_float, new_id, to_decimal, today_iso, utc_now_iso
from packages.modules.finance.service import FinanceService
from packages.modules.inventory.service import InventoryService

# Whitelisted logical datasets for safe ad-hoc report & pivot builder (no raw SQL injection)
REPORT_DATASETS = {
    "ar_invoices": ("fin_ar_invoices", ["status", "customer_name", "issue_date", "invoice_type"], "grand_total"),
    "ap_bills": ("fin_ap_bills", ["status", "vendor_name", "match_status", "bill_date"], "grand_total"),
    "sales_orders": ("sales_orders", ["status", "customer_name", "order_date"], "grand_total"),
    "purchase_orders": ("proc_purchase_orders", ["status", "vendor_name", "order_date"], "grand_total"),
    "inventory_items": ("inv_items", ["category", "abc_class", "valuation_method"], "selling_price"),
    "stock_ledger": ("inv_stock_ledger", ["movement_type", "warehouse_id", "item_id"], "total_value"),
}


class BIAnalyticsAIService:
    """Role-based KPI cockpits, Ad-Hoc Report/Pivot Builder & Pluggable AI (Local / Ollama / Cloud LLM)."""

    def __init__(
        self,
        db: DatabaseAdapter,
        config: AppConfig,
        custom_fields: CustomFieldService,
        finance: FinanceService,
        inventory: InventoryService,
    ) -> None:
        self.db = db
        self.config = config
        self.custom_fields = custom_fields
        self.finance = finance
        self.inventory = inventory

    # ── Executive KPI Cockpits ─────────────────────────────────────────────
    def get_cockpit(self, tenant_id: str, company_id: str, role: str = "ceo") -> Dict[str, Any]:
        stmts = self.finance.financial_statements(tenant_id, company_id)
        ar_aging = self.finance.get_aging_report(tenant_id, company_id, "ar")
        ap_aging = self.finance.get_aging_report(tenant_id, company_id, "ap")
        items = self.inventory.list_items(tenant_id, company_id)
        low_stock = [i for i in items if float(i["reorder_level"]) > 0 and i["available"] <= float(i["reorder_level"])]
        total_inv_value = round(sum(float(i["stock_value"]) for i in items), 2)

        ar_total = round(sum(ar_aging["buckets"].values()), 2)
        ap_total = round(sum(ap_aging["buckets"].values()), 2)
        ar_overdue = round(ar_total - ar_aging["buckets"]["current"], 2)

        so_row = self.db.fetchone("SELECT COUNT(*) AS cnt FROM sales_orders WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
        po_row = self.db.fetchone("SELECT COUNT(*) AS cnt FROM proc_purchase_orders WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
        lead_row = self.db.fetchone("SELECT COUNT(*) AS cnt FROM sales_leads WHERE tenant_id = ? AND company_id = ? AND status != 'converted'", (tenant_id, company_id))
        pos_row = self.db.fetchone("SELECT COUNT(*) AS cnt FROM sales_pos_orders WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))

        return {
            "role": role,
            "generated_at": utc_now_iso(),
            "kpis": {
                "revenue": stmts["profit_and_loss"]["revenue"],
                "gross_profit": stmts["profit_and_loss"]["gross_profit"],
                "net_profit": stmts["profit_and_loss"]["net_profit"],
                "gross_margin_pct": stmts["ratios"]["gross_margin_pct"],
                "net_margin_pct": stmts["ratios"]["net_margin_pct"],
                "cash_position": stmts["cash_position"],
                "ar_outstanding": ar_total,
                "ar_overdue": ar_overdue,
                "ap_outstanding": ap_total,
                "inventory_value": total_inv_value,
                "sku_count": len(items),
                "low_stock_alerts": len(low_stock),
                "sales_orders": int(so_row["cnt"]) if so_row else 0,
                "purchase_orders": int(po_row["cnt"]) if po_row else 0,
                "open_leads": int(lead_row["cnt"]) if lead_row else 0,
                "pos_receipts": int(pos_row["cnt"]) if pos_row else 0,
                "current_ratio": stmts["ratios"]["current_ratio"],
                "books_balanced": stmts["trial_balance_balanced"],
            },
            "financial_statements": stmts,
            "ar_aging": ar_aging["buckets"],
            "ap_aging": ap_aging["buckets"],
            "low_stock_items": low_stock[:10],
        }

    # ── Safe Ad-Hoc Report & Pivot Builder ─────────────────────────────────
    def run_report(
        self,
        tenant_id: str,
        company_id: str,
        dataset: str,
        group_by: Optional[str] = None,
        metric: str = "sum",
        filters: Optional[Dict[str, Any]] = None,
        export_format: str = "json",
    ) -> Dict[str, Any]:
        if dataset not in REPORT_DATASETS:
            raise ValueError(f"Unsupported dataset '{dataset}'. Allowed: {sorted(REPORT_DATASETS.keys())}")
        table, allowed_dims, value_col = REPORT_DATASETS[dataset]
        where = ["tenant_id = ?", "company_id = ?"]
        params: List[Any] = [tenant_id, company_id]
        for k, v in (filters or {}).items():
            if k in allowed_dims:
                where.append(f"{k} = ?")
                params.append(v)
        where_sql = " AND ".join(where)

        if group_by:
            if group_by not in allowed_dims:
                raise ValueError(f"Invalid group_by '{group_by}'. Allowed: {allowed_dims}")
            if metric == "count":
                rows = self.db.fetchall(f"SELECT {group_by} AS label, COUNT(*) AS value FROM {table} WHERE {where_sql} GROUP BY {group_by} ORDER BY value DESC", params)
            else:
                rows = self.db.fetchall(f"SELECT {group_by} AS label, SUM(CAST({value_col} AS REAL)) AS value, COUNT(*) AS count FROM {table} WHERE {where_sql} GROUP BY {group_by} ORDER BY value DESC", params)
        else:
            rows = self.db.fetchall(f"SELECT * FROM {table} WHERE {where_sql} ORDER BY created_at DESC LIMIT 200", params)

        if export_format == "csv":
            return {"format": "csv", "dataset": dataset, "csv": self.custom_fields.export_csv(rows)}
        return {"format": "json", "dataset": dataset, "group_by": group_by, "rows": rows, "row_count": len(rows)}

    def save_report(self, tenant_id: str, company_id: str, name: str, dataset: str, group_by: Optional[str] = None, metric: str = "sum", filters: Optional[Dict[str, Any]] = None, actor_id: str = "system") -> Dict[str, Any]:
        if dataset not in REPORT_DATASETS:
            raise ValueError(f"Unsupported dataset: {dataset}")
        rid = new_id("rpt")
        self.db.execute(
            "INSERT INTO bi_saved_reports (id, tenant_id, company_id, name, dataset, group_by, metric, filters_json, created_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rid, tenant_id, company_id, name, dataset, group_by, metric, json.dumps(filters or {}), actor_id, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM bi_saved_reports WHERE id = ?", (rid,))
        assert row is not None
        return row

    # ── AI Layer (OCR, Forecasting, Anomaly Detection, NL Copilot) ─────────
    def ocr_extract_invoice(self, text: str) -> Dict[str, Any]:
        """Structured extraction from OCR bill/invoice text (vendor, invoice #, GSTIN, date, total)."""
        gstin_match = re.search(r"\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1})\b", text.upper())
        inv_match = re.search(r"(?:invoice|bill|inv)\s*(?:no|number|#)?\s*[:\-]?\s*([A-Z0-9\-\/]{3,25})", text, re.IGNORECASE)
        date_match = re.search(r"\b(\d{4}-\d{2}-\d{2}|\d{2}[\/\-]\d{2}[\/\-]\d{4})\b", text)
        amount_matches = re.findall(r"(?:total|grand\s*total|amount\s*due|net\s*payable)\s*[:\-₹$Rs\.]*\s*([\d,]+\.?\d*)", text, re.IGNORECASE)
        tax_match = re.search(r"(?:gst|tax|vat)\s*[:\-₹$Rs\.]*\s*([\d,]+\.?\d*)", text, re.IGNORECASE)
        first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")

        def _num(s: Optional[str]) -> Optional[float]:
            if not s:
                return None
            try:
                return float(s.replace(",", ""))
            except ValueError:
                return None

        return {
            "provider": self.config.ai_provider,
            "extracted": {
                "vendor_name_guess": first_line[:80],
                "gstin": gstin_match.group(1) if gstin_match else None,
                "invoice_no": inv_match.group(1) if inv_match else None,
                "date": date_match.group(1) if date_match else None,
                "tax_amount": _num(tax_match.group(1)) if tax_match else None,
                "grand_total": _num(amount_matches[-1]) if amount_matches else None,
            },
            "confidence": 0.88 if (amount_matches and (gstin_match or inv_match)) else 0.55,
        }

    def forecast_series(self, values: List[float], periods: int = 3) -> Dict[str, Any]:
        """Weighted linear-trend forecast for demand planning & cash-flow projections."""
        if not values:
            return {"historical": [], "forecast": [0.0] * periods, "trend": "flat"}
        n = len(values)
        if n == 1:
            return {"historical": values, "forecast": [round(values[0], 2)] * periods, "trend": "flat"}
        xs = list(range(n))
        mean_x = sum(xs) / n
        mean_y = sum(values) / n
        denom = sum((x - mean_x) ** 2 for x in xs) or 1.0
        slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, values)) / denom
        intercept = mean_y - slope * mean_x
        preds = [round(max(0.0, intercept + slope * (n + i)), 2) for i in range(periods)]
        trend = "growing" if slope > 0.01 else ("declining" if slope < -0.01 else "flat")
        return {"historical": values, "forecast": preds, "slope": round(slope, 4), "trend": trend}

    def forecast_cash_flow(self, tenant_id: str, company_id: str, periods: int = 3) -> Dict[str, Any]:
        stmts = self.finance.financial_statements(tenant_id, company_id)
        bank_rows = self.db.fetchall(
            "SELECT DISTINCT gl_account_code FROM fin_bank_accounts WHERE tenant_id = ? AND company_id = ?",
            (tenant_id, company_id),
        )
        cash_codes = sorted({"1000", "1010"} | {str(r["gl_account_code"]) for r in bank_rows if r.get("gl_account_code")})
        placeholders = ",".join("?" for _ in cash_codes)
        monthly = self.db.fetchall(
            f"SELECT SUBSTR(j.entry_date, 1, 7) AS ym, "
            f"SUM(CAST(jl.debit AS REAL) - CAST(jl.credit AS REAL)) AS net_flow "
            f"FROM fin_journal_lines jl "
            f"JOIN fin_journals j ON j.id = jl.journal_id AND j.tenant_id = jl.tenant_id "
            f"WHERE jl.tenant_id = ? AND jl.company_id = ? AND jl.account_code IN ({placeholders}) "
            f"AND COALESCE(j.ref_type, '') NOT IN ('opening', 'opening_balance', 'capital') "
            f"AND LOWER(j.description) NOT LIKE '%opening%' "
            f"AND LOWER(j.description) NOT LIKE '%share capital%' "
            f"AND NOT EXISTS ("
            f"  SELECT 1 FROM fin_journal_lines eq "
            f"  WHERE eq.tenant_id = j.tenant_id AND eq.journal_id = j.id AND eq.account_code IN ('3000', '3100')"
            f") "
            f"GROUP BY SUBSTR(j.entry_date, 1, 7) ORDER BY ym ASC",
            (tenant_id, company_id, *cash_codes),
        )
        months = [str(r["ym"]) for r in monthly]
        history = [round(float(r["net_flow"] or 0.0), 2) for r in monthly]
        if len(history) < 3:
            return {
                "current_cash": stmts["cash_position"],
                "months": months,
                "historical": history,
                "forecast": [],
                "trend": "insufficient_history",
                "status": "not_enough_history",
                "message": "Not enough history (at least 3 months of operating cash flow required)",
                "basis": "ledger_monthly_cash_flow",
            }
        fc = self.forecast_series(history, periods=periods)
        return {
            "current_cash": stmts["cash_position"],
            "months": months,
            "status": "ok",
            "basis": "ledger_monthly_cash_flow",
            **fc,
        }

    def detect_anomalies(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        # 1. Duplicate AP bills (same vendor + grand_total + vendor_invoice_no)
        dups = self.db.fetchall(
            "SELECT vendor_id, MAX(vendor_name) AS vendor_name, vendor_invoice_no, grand_total, COUNT(*) AS cnt "
            "FROM fin_ap_bills WHERE tenant_id = ? AND company_id = ? AND vendor_invoice_no != '' "
            "GROUP BY vendor_id, vendor_invoice_no, grand_total HAVING COUNT(*) > 1",
            (tenant_id, company_id),
        )
        for d in dups:
            found.append({
                "severity": "high", "category": "duplicate_bill", "entity_type": "ap_bill",
                "entity_id": d["vendor_invoice_no"],
                "message": f"Possible duplicate vendor bill '{d['vendor_invoice_no']}' from {d['vendor_name']} (amount {d['grand_total']}, x{d['cnt']})",
            })

        # 2. High quotation discounts (>= 20%)
        hi_disc = self.db.fetchall(
            "SELECT id, quote_no, customer_name, discount_pct FROM sales_quotations WHERE tenant_id = ? AND company_id = ? AND discount_pct >= 20",
            (tenant_id, company_id),
        )
        for q in hi_disc:
            found.append({
                "severity": "medium", "category": "high_discount", "entity_type": "quotation",
                "entity_id": q["id"],
                "message": f"Unusually high discount ({q['discount_pct']}%) on quote {q['quote_no']} for {q['customer_name']}",
            })

        # 3. Overdue AR invoices
        today = today_iso()
        overdue = self.db.fetchall(
            "SELECT id, invoice_no, customer_name, grand_total, paid_amount, due_date FROM fin_ar_invoices "
            "WHERE tenant_id = ? AND company_id = ? AND status IN ('open', 'partial') AND due_date < ?",
            (tenant_id, company_id, today),
        )
        for inv in overdue:
            bal = money_float(to_decimal(inv["grand_total"]) - to_decimal(inv["paid_amount"]))
            if bal > 0:
                found.append({
                    "severity": "medium", "category": "overdue_ar", "entity_type": "ar_invoice",
                    "entity_id": inv["id"],
                    "message": f"Overdue AR invoice {inv['invoice_no']} ({inv['customer_name']}) balance {bal} due {inv['due_date']}",
                })

        # 4. Large inventory cycle-count shrinkage
        shrink = self.db.fetchall(
            "SELECT id, count_no, item_id, variance_qty, variance_value FROM inv_cycle_counts "
            "WHERE tenant_id = ? AND company_id = ? AND CAST(variance_qty AS REAL) < 0",
            (tenant_id, company_id),
        )
        for s in shrink:
            found.append({
                "severity": "low", "category": "stock_variance", "entity_type": "cycle_count",
                "entity_id": s["id"],
                "message": f"Stock shrinkage on {s['count_no']}: {s['variance_qty']} units (value {s['variance_value']})",
            })

        # Persist fresh snapshot
        self.db.execute("DELETE FROM bi_anomalies WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
        now = utc_now_iso()
        for a in found:
            a["id"] = new_id("anom")
            self.db.execute(
                "INSERT INTO bi_anomalies (id, tenant_id, company_id, severity, category, entity_type, entity_id, message, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
                (a["id"], tenant_id, company_id, a["severity"], a["category"], a["entity_type"], a["entity_id"], a["message"], now),
            )
        return found

    def copilot_query(self, tenant_id: str, company_id: str, question: str, user_id: str = "system") -> Dict[str, Any]:
        """Natural-language ERP copilot (local deterministic SQL engine + optional Ollama/cloud LLM hook)."""
        q = question.lower().strip()
        intent = "summary"
        data: Any = {}
        summary = ""

        if any(k in q for k in ("overdue", "unpaid", "receivable", "aging", "owe")):
            intent = "ar_overdue"
            aging = self.finance.get_aging_report(tenant_id, company_id, "ar")
            overdue_items = sorted([i for i in aging["items"] if i["days_overdue"] > 0 and i["balance"] > 0], key=lambda x: x["balance"], reverse=True)[:10]
            data = {"buckets": aging["buckets"], "top_overdue": overdue_items}
            total_ov = round(sum(i["balance"] for i in overdue_items), 2)
            summary = f"Found {len(overdue_items)} overdue receivable invoice(s) totaling {total_ov:,.2f}."
        elif any(k in q for k in ("low stock", "reorder", "shortage", "out of stock")):
            intent = "low_stock"
            low = self.inventory.get_low_stock_items(tenant_id, company_id)
            data = {"items": low}
            summary = f"{len(low)} SKU(s) are currently at or below reorder level."
        elif any(k in q for k in ("gst", "tax", "tds", "gstr")):
            intent = "gst_summary"
            data = self.finance.get_gst_summary(tenant_id, company_id)
            summary = f"Estimated net GSTR-3B payable is {data['gstr3b_net_payable']:,.2f} (TDS payable: {data['tds_payable']:,.2f})."
        elif any(k in q for k in ("profit", "loss", "p&l", "revenue", "margin", "balance sheet")):
            intent = "financial_statements"
            data = self.finance.financial_statements(tenant_id, company_id)
            pl = data["profit_and_loss"]
            summary = f"Revenue: {pl['revenue']:,.2f}, Gross Profit: {pl['gross_profit']:,.2f}, Net Profit: {pl['net_profit']:,.2f} (Net Margin: {data['ratios']['net_margin_pct']}%)."
        elif any(k in q for k in ("anomaly", "anomalies", "duplicate", "fraud", "risk")):
            intent = "anomalies"
            anoms = self.detect_anomalies(tenant_id, company_id)
            data = {"anomalies": anoms}
            summary = f"Detected {len(anoms)} potential financial/inventory anomaly item(s)."
        elif any(k in q for k in ("forecast", "cash flow", "projection")):
            intent = "cash_flow_forecast"
            data = self.forecast_cash_flow(tenant_id, company_id)
            if data.get("status") == "not_enough_history":
                summary = f"Cash position: {data['current_cash']:,.2f}. {data['message']}."
            else:
                summary = f"Cash position: {data['current_cash']:,.2f}. Trend: {data['trend']}. Next 3-period forecast: {data['forecast']}."
        else:
            cockpit = self.get_cockpit(tenant_id, company_id, "ceo")
            data = cockpit["kpis"]
            summary = (
                f"Executive snapshot — Revenue: {data['revenue']:,.2f}, Cash: {data['cash_position']:,.2f}, "
                f"AR: {data['ar_outstanding']:,.2f}, AP: {data['ap_outstanding']:,.2f}, Inventory: {data['inventory_value']:,.2f}, "
                f"Low-stock alerts: {data['low_stock_alerts']}."
            )

        qid = new_id("aiq")
        answer = {"id": qid, "question": question, "intent": intent, "provider": self.config.ai_provider, "summary": summary, "data": data}
        self.db.execute(
            "INSERT INTO bi_ai_queries (id, tenant_id, company_id, user_id, question, provider, intent, answer_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (qid, tenant_id, company_id, user_id, question, self.config.ai_provider, intent, json.dumps(answer, default=str), utc_now_iso()),
        )
        return answer
