"""Broker QA data sheets — the two review artifacts (besides the text sheet) that go to
Drive each week so brokers can check prices before anything is sent:

  * Data-Delivered: per customer × delivered grade -> price + the winning Selling Shire
    (SELL), the delivered BUY price (BUY), or blank (grade the customer neither buys nor
    sells). Faithful to the VBA `Create_Delivered_Text_Data` sheet layout.
  * Data-Origin: per customer × origin commodity -> cheapest delivered-in price + the
    winning Origin (or POA / blank). Built on the LIVE Fixed Grade Origin Prices (the VBA's
    `Create_Origin_Text_Data` used a now-retired hand-copied origin sheet, so its exact
    column layout is intentionally not reproduced).

GENERATION ONLY: these are review artifacts. Nothing here sends or writes the send queue.

NOTE: byte-exact parity with the legacy .xlsx is unverified — no golden data-sheet sample
is in the repo. The columns and arithmetic follow the VBA / the validated engine; one
sample would let the column order/formatting be pinned. Output is CSV (same convention as
the text sheet) for the brokers to open and for upload to Drive.
"""
from __future__ import annotations

import csv
import io
from typing import List, Optional

from pricing.grain_engine import delivered_detail, origin_detail


def delivered_grade_order(matrix) -> List[str]:
    """Delivered grades in sheet-column order (first-seen across points)."""
    seen: List[str] = []
    for p in matrix.values():
        for g in p.grades:
            if g not in seen:
                seen.append(g)
    return seen


def origin_commodity_order(origin_prices) -> List[str]:
    """Origin commodities in load order from the Fixed Grade Origin Prices sheet."""
    return list(origin_prices.keys())


def build_data_delivered(inputs, errors: Optional[list] = None) -> List[list]:
    """Rows for the Data-Delivered sheet (header first). Per-customer error isolation like
    build_all: a customer that fails to price is skipped (and recorded in `errors`)."""
    grades = delivered_grade_order(inputs.matrix)
    header = ["Customer ID", "Customer Name", "Customer Shire"]
    for g in grades:
        header += [g, "Selling Shire"]
    rows: List[list] = [header]
    for c in inputs.customers:
        try:
            row = [c.customer_id, c.name, c.shire]
            for g in grades:
                _side, val, shire = delivered_detail(c, g, inputs.matrix, inputs.delivered_distances)
                row += ["" if val is None else val, shire]
            rows.append(row)
        except Exception as e:  # noqa: BLE001 - isolate one bad record
            if errors is not None:
                errors.append({"customer_id": c.customer_id, "name": c.name,
                               "error": f"{type(e).__name__}: {e}"})
    return rows


def build_data_origin(inputs, brokerage: float = 0.0, errors: Optional[list] = None) -> List[list]:
    """Rows for the Data-Origin sheet (header first), on the live origin model.

    Layout matches the VBA Data-Origin sheet: leading column is "Customer ID" only (no
    name/shire), then [commodity, "Origin"] per origin commodity, for EVERY customer ×
    EVERY commodity (no buy/sell filter). The price is the UNROUNDED delivered-in value
    (the VBA wrote the float), or "POA" / blank. Because this uses the LIVE Fixed Grade
    Origin Prices (not the VBA's retired origin sheet), values and commodity order can
    differ from the legacy Data-Origin xlsx — that is intended.
    """
    coms = origin_commodity_order(inputs.origin_prices)
    header = ["Customer ID"]
    for com in coms:
        header += [com, "Origin"]
    rows: List[list] = [header]
    for c in inputs.customers:
        try:
            row = [c.customer_id]
            for com in coms:
                price, origin = origin_detail(c, com, inputs.origin_prices, inputs.origin_distances,
                                              inputs.matrix, inputs.freight_adj, brokerage)
                row += ["" if price is None else price, origin]
            rows.append(row)
        except Exception as e:  # noqa: BLE001
            if errors is not None:
                errors.append({"customer_id": c.customer_id, "name": c.name,
                               "error": f"{type(e).__name__}: {e}"})
    return rows


def rows_to_csv(rows: List[list]) -> str:
    """CSV text, CRLF line endings (matching the text-sheet convention)."""
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(rows)
    return buf.getvalue()
