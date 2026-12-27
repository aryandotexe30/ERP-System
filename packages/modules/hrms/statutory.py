from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.core.utils import to_decimal

"""Indian payroll rules: the shipped rates with their dates, and the arithmetic. No database access here.

Rates were checked in December 2026. A company adds a newer version in Setup when a rate changes; the version in
force on each day applies, so past months keep their own rates.
"""

ZERO = Decimal(0)
RUPEE = Decimal(1)

KINDS = ("wage", "pf", "esi", "pt", "tds", "gratuity")

# (kind, state, effective_from, source, values)
DEFAULT_RULES: List[Tuple[str, str, str, str, Dict[str, Any]]] = [
    ("wage", "", "1952-01-01", "Before the labour codes: basic pay and dearness allowance", {"excluded_cap_pct": 100}),
    ("wage", "", "2025-11-21", "Code on Wages 2019 s.2(y), Code on Social Security 2020 s.2(88)", {"excluded_cap_pct": 50}),
    ("pf", "", "2014-09-01", "EPF wage ceiling 15,000", {
        "ceiling": 15000, "employee_pct": 12, "employer_pct": 12, "pension_pct": 8.33, "pension_until_age": 58,
        "insurance_pct": 0.5, "admin_pct": 0.5, "admin_minimum": 500}),
    ("pf", "", "2026-09-17", "S.O. 5109(E) of 17 September 2026: ceiling 25,000", {
        "ceiling": 25000, "employee_pct": 12, "employer_pct": 12, "pension_pct": 8.33, "pension_until_age": 58,
        "insurance_pct": 0.5, "admin_pct": 0.5, "admin_minimum": 500}),
    ("esi", "", "2019-07-01", "ESI rates of 1 July 2019, ceiling 21,000", {
        "ceiling": 21000, "disabled_ceiling": 25000, "employee_pct": 0.75, "employer_pct": 3.25, "exempt_daily_wage": 176}),
    ("pt", "27", "2023-04-01", "Maharashtra", {"basis": "month", "slabs": [
        {"above": 7500, "amount": 175}, {"above": 10000, "amount": 200, "special_amount": 300}],
        "women_slabs": [{"above": 25000, "amount": 200, "special_amount": 300}], "special_month": 2}),
    ("pt", "29", "2025-04-01", "Karnataka", {"basis": "month", "slabs": [{"above": 24999.99, "amount": 200, "special_amount": 300}], "special_month": 2}),
    ("pt", "19", "2014-04-01", "West Bengal, until September 2026", {"basis": "month", "slabs": [
        {"above": 10000, "amount": 110}, {"above": 15000, "amount": 130}, {"above": 25000, "amount": 150}, {"above": 40000, "amount": 200}]}),
    ("pt", "19", "2026-10-01", "West Bengal, No. 1607-F.T. of 16 September 2026", {"basis": "month", "slabs": [
        {"above": 20000, "amount": 100}, {"above": 30000, "amount": 140}, {"above": 50000, "amount": 170}, {"above": 100000, "amount": 208}]}),
    ("pt", "36", "2014-06-02", "Telangana", {"basis": "month", "slabs": [{"above": 15000, "amount": 150}, {"above": 20000, "amount": 200}]}),
    ("pt", "37", "2014-06-02", "Andhra Pradesh", {"basis": "month", "slabs": [{"above": 15000, "amount": 150}, {"above": 20000, "amount": 200}]}),
    ("pt", "24", "2022-04-01", "Gujarat", {"basis": "month", "slabs": [{"above": 12000, "amount": 200}]}),
    # Tamil Nadu taxes the income of each half-year, and each local body sets its own amounts.
    ("pt", "33", "2024-10-01", "Tamil Nadu, Chennai amounts. Other local bodies differ", {"basis": "half_year", "slabs": [
        {"above": 21000, "amount": 180}, {"above": 30000, "amount": 425}, {"above": 45000, "amount": 930},
        {"above": 60000, "amount": 1025}, {"above": 75000, "amount": 1250}]}),
    ("tds", "", "2025-04-01", "Slabs unchanged for tax year 2026-27 (Income-tax Act 2025, s.202 and s.392)", {
        "cess_pct": 4, "no_pan_pct": 20,
        "new": {
            "standard_deduction": 75000,
            "slabs": [{"above": 400000, "pct": 5}, {"above": 800000, "pct": 10}, {"above": 1200000, "pct": 15},
                      {"above": 1600000, "pct": 20}, {"above": 2000000, "pct": 25}, {"above": 2400000, "pct": 30}],
            "rebate_limit": 1200000, "rebate_max": 60000, "rebate_marginal": True,
            "surcharge": [{"above": 5000000, "pct": 10}, {"above": 10000000, "pct": 15}, {"above": 20000000, "pct": 25}]},
        "old": {
            "standard_deduction": 50000,
            "slabs": [{"above": 250000, "pct": 5}, {"above": 500000, "pct": 20}, {"above": 1000000, "pct": 30}],
            "senior_slabs": [{"above": 300000, "pct": 5}, {"above": 500000, "pct": 20}, {"above": 1000000, "pct": 30}],
            "super_senior_slabs": [{"above": 500000, "pct": 20}, {"above": 1000000, "pct": 30}],
            "rebate_limit": 500000, "rebate_max": 12500, "rebate_marginal": False,
            "surcharge": [{"above": 5000000, "pct": 10}, {"above": 10000000, "pct": 15}, {"above": 20000000, "pct": 25}, {"above": 50000000, "pct": 37}],
            "limits": {"section_80c": 150000, "nps_extra": 50000, "medical_insurance": 100000, "home_loan_interest": 200000}}}),
    ("gratuity", "", "1972-09-16", "Fifteen days of wages a year after five years", {
        "min_years": 5, "fixed_term_min_years": 5, "days_per_year": 15, "month_days": 26, "maximum": 2000000}),
    ("gratuity", "", "2025-11-21", "Code on Social Security 2020: fixed-term staff after one year", {
        "min_years": 5, "fixed_term_min_years": 1, "days_per_year": 15, "month_days": 26, "maximum": 2000000}),
]

# States and union territories where no professional tax is collected.
NO_PROFESSIONAL_TAX = {"01", "02", "04", "05", "06", "07", "08", "09", "12", "21", "22", "26", "30", "31", "35", "38"}


def rupees(value: Decimal) -> Decimal:
    return value.quantize(RUPEE, rounding=ROUND_HALF_UP)


def pct(value: Decimal, rate: Any) -> Decimal:
    return value * to_decimal(rate) / 100


def validate(kind: str, values: Any) -> None:
    """Check a rule typed by a person against the shape of the shipped one, so a typo cannot reach a payslip."""
    template = next(v for k, _, _, _, v in reversed(DEFAULT_RULES) if k == kind)
    if not isinstance(values, dict):
        raise ValueError("The rule must be a set of named values")

    def amount(v: Any, label: str) -> None:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v < 10**10:
            raise ValueError(f"{label} must be a number of zero or more")

    def slabs(rows: Any, label: str, value_key: str) -> None:
        if not isinstance(rows, list):
            raise ValueError(f"{label} must be a list")
        last = Decimal(-1)
        for row in rows:
            if not isinstance(row, dict) or "above" not in row or value_key not in row:
                raise ValueError(f"Each line of {label} needs 'above' and '{value_key}'")
            for key, v in row.items():
                amount(v, f"{label}: {key}")
            if to_decimal(row["above"]) <= last:
                raise ValueError(f"{label} must go from low to high")
            last = to_decimal(row["above"])

    if kind == "pt":
        if values.get("basis") not in ("month", "half_year"):
            raise ValueError("basis must be month or half_year")
        slabs(values.get("slabs"), "slabs", "amount")
        if "women_slabs" in values:
            slabs(values["women_slabs"], "women_slabs", "amount")
        if "special_month" in values and values["special_month"] not in range(1, 13):
            raise ValueError("special_month must be a month from 1 to 12")
        return

    def walk(expected: Dict[str, Any], given: Dict[str, Any], path: str) -> None:
        for key, sample in expected.items():
            label = f"{path}{key}"
            if key not in given:
                raise ValueError(f"The rule needs {label}")
            if isinstance(sample, dict):
                if not isinstance(given[key], dict):
                    raise ValueError(f"{label} must be a set of values")
                walk(sample, given[key], f"{label}.")
            elif isinstance(sample, list):
                slabs(given[key], label, "pct")
            elif isinstance(sample, bool):
                if not isinstance(given[key], bool):
                    raise ValueError(f"{label} must be true or false")
            else:
                amount(given[key], label)
                if key.endswith("_pct") and given[key] > 100:
                    raise ValueError(f"{label} cannot be more than 100")

    walk(template, values, "")


def statutory_wage(included: Decimal, excluded: Decimal, rule: Dict[str, Any]) -> Decimal:
    """Allowances above the capped share of total pay count as wages."""
    cap = pct(included + excluded, rule["excluded_cap_pct"])
    return included + max(ZERO, excluded - cap)


def provident_fund(segments: List[Tuple[Dict[str, Any], Decimal]], full_wage: Decimal, earned_wage: Decimal, age: Optional[int],
                   mode: str = "auto", on_actual: bool = False, pension: str = "auto", was_member: bool = False,
                   was_pensioner: bool = False, voluntary_pct: Any = 0) -> Dict[str, Decimal]:
    """Contributions for a month. Each segment is a rule and the share of the month it covers."""
    out = {k: ZERO for k in ("wage", "pension_wage", "insurance_wage", "employee", "voluntary", "employer", "pension", "employer_pf", "insurance", "admin")}
    for rule, share in segments:
        ceiling = to_decimal(rule["ceiling"])
        if mode == "none" or (mode == "auto" and not was_member and full_wage > ceiling):
            continue
        wage = earned_wage * share
        capped = min(wage, ceiling * share)
        base = wage if on_actual else capped
        out["wage"] += base
        out["insurance_wage"] += capped
        out["employee"] += pct(base, rule["employee_pct"])
        out["voluntary"] += pct(wage, voluntary_pct)
        out["employer"] += pct(base, rule["employer_pct"])
        out["insurance"] += pct(capped, rule["insurance_pct"])
        out["admin"] += pct(base, rule["admin_pct"])
        young = age is None or age < rule["pension_until_age"]
        if young and (pension == "yes" or (pension == "auto" and (was_pensioner or full_wage <= ceiling))):
            out["pension_wage"] += capped
            out["pension"] += pct(capped, rule["pension_pct"])
    for key in ("employee", "voluntary", "employer", "pension"):
        out[key] = rupees(out[key])
    out["employer_pf"] = out["employer"] - out["pension"]
    return out


def state_insurance(rule: Dict[str, Any], full_wage: Decimal, earned_wage: Decimal, paid_days: Decimal, disabled: bool = False,
                    covered_this_period: bool = False) -> Dict[str, Decimal]:
    """ESI. Someone covered at the start of a contribution period stays covered until it ends."""
    ceiling = to_decimal(rule["disabled_ceiling" if disabled else "ceiling"])
    if earned_wage <= 0 or (full_wage > ceiling and not covered_this_period):
        return {"wage": ZERO, "employee": ZERO, "employer": ZERO}
    up = lambda v: v.quantize(RUPEE, rounding=ROUND_CEILING)  # noqa: E731
    exempt = paid_days > 0 and earned_wage / paid_days <= to_decimal(rule["exempt_daily_wage"])
    return {"wage": earned_wage, "employee": ZERO if exempt else up(pct(earned_wage, rule["employee_pct"])), "employer": up(pct(earned_wage, rule["employer_pct"]))}


def professional_tax(rule: Dict[str, Any], gross: Decimal, month: int, woman: bool = False) -> Decimal:
    rows = rule["women_slabs"] if woman and "women_slabs" in rule else rule["slabs"]
    hit = next((r for r in reversed(rows) if gross > to_decimal(r["above"])), None)
    if not hit:
        return ZERO
    special = month == rule.get("special_month") and "special_amount" in hit
    return to_decimal(hit["special_amount" if special else "amount"])


def _slab_tax(slabs: List[Dict[str, Any]], income: Decimal) -> Decimal:
    tax = ZERO
    for i, slab in enumerate(slabs):
        top = to_decimal(slabs[i + 1]["above"]) if i + 1 < len(slabs) else income
        tax += pct(max(ZERO, min(income, top) - to_decimal(slab["above"])), slab["pct"])
    return tax


def annual_tax(rule: Dict[str, Any], regime: str, income: Decimal, age: Optional[int] = None) -> Decimal:
    """Tax with surcharge and cess on a year's taxable income, after the rebate."""
    r = rule[regime]
    slabs = r["slabs"]
    if regime == "old" and age is not None and age >= 60:
        slabs = r["super_senior_slabs" if age >= 80 else "senior_slabs"]
    income = max(ZERO, (income / 10).quantize(RUPEE, rounding=ROUND_HALF_UP) * 10)
    tax = _slab_tax(slabs, income)
    limit = to_decimal(r["rebate_limit"])
    if income <= limit:
        tax = max(ZERO, tax - to_decimal(r["rebate_max"]))
    elif r["rebate_marginal"]:
        tax = min(tax, income - limit)
    rate_below = ZERO
    for band in r["surcharge"]:
        floor = to_decimal(band["above"])
        if income <= floor:
            break
        at_floor = _slab_tax(slabs, floor)
        most = at_floor + pct(at_floor, rate_below) + income - floor
        with_surcharge = min(_slab_tax(slabs, income) * (1 + to_decimal(band["pct"]) / 100), most)
        tax, rate_below = with_surcharge, to_decimal(band["pct"])
    return rupees(tax * (1 + to_decimal(rule["cess_pct"]) / 100))


def rent_exemption(allowance: Decimal, basic: Decimal, rent: Decimal, metro: bool) -> Decimal:
    """House rent allowance exempt under the old regime, on yearly amounts."""
    return max(ZERO, min(allowance, rent - basic / 10, basic * (Decimal("0.5") if metro else Decimal("0.4"))))


def old_regime_deductions(rule: Dict[str, Any], declared: Dict[str, Any], provident: Decimal) -> Decimal:
    limits = rule["old"]["limits"]
    total = min(to_decimal(declared.get("section_80c")) + provident, to_decimal(limits["section_80c"]))
    for key in ("nps_extra", "medical_insurance", "home_loan_interest"):
        total += min(to_decimal(declared.get(key)), to_decimal(limits[key]))
    return total + to_decimal(declared.get("other"))


def gratuity(rule: Dict[str, Any], monthly_wage: Decimal, months_served: int, fixed_term: bool) -> Decimal:
    needed = int(rule["fixed_term_min_years" if fixed_term else "min_years"]) * 12
    if months_served < needed:
        return ZERO
    years = Decimal(months_served) / 12 if fixed_term else Decimal((months_served + 6) // 12)
    amount = monthly_wage * to_decimal(rule["days_per_year"]) / to_decimal(rule["month_days"]) * years
    return rupees(min(amount, to_decimal(rule["maximum"])))
