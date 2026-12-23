"""Grain generation service — the orchestration the HTTP API calls.

Loads the live sheets once, builds every (or one) customer's priced text block with the
engine, and renders either the SMS text sheet or an email payload. It also extracts the
per-customer price snapshot used for next run's week-over-week diff.

IMPORTANT: this module GENERATES content only. It never sends a text or email and never
writes to any message / process / send queue. Delivery is a separate step (the edge
functions) that consumes the persisted output. See `grain_store` for persistence.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date as _date
from typing import Dict, List, Optional

from pricing.grain_engine import build_customer_text
from pricing.render import CustomerText, render_text_sheet
from pricing_io.grain import (
    GrainCustomer, authorize, load_customers, load_delivered_distances,
    load_delivered_matrix, load_origin_distances, load_origin_freight_adj,
    load_origin_prices, load_pref_order,
)

# price map type: {customer_id -> {grade -> whole-dollar price}}
PriceSnapshot = Dict[str, Dict[str, int]]


@dataclass
class GrainInputs:
    """Everything the engine needs, loaded from the sheets once."""
    customers: List[GrainCustomer]
    matrix: dict
    delivered_distances: dict
    pref_order: dict
    origin_prices: dict
    origin_distances: dict
    freight_adj: dict

    def by_id(self) -> Dict[str, GrainCustomer]:
        return {c.customer_id: c for c in self.customers}


def load_inputs(gc=None) -> GrainInputs:
    """Load all sheets. `gc` is a pygsheets client; authorizes from env if omitted."""
    gc = gc or authorize()
    return GrainInputs(
        customers=load_customers(gc),
        matrix=load_delivered_matrix(gc),
        delivered_distances=load_delivered_distances(gc),
        pref_order=load_pref_order(gc),
        origin_prices=load_origin_prices(gc),
        origin_distances=load_origin_distances(gc),
        freight_adj=load_origin_freight_adj(gc),
    )


def default_run_date(d: Optional[_date] = None) -> str:
    """The date line as the text sheet writes it, e.g. '9-Dec-26' (no leading zero)."""
    d = d or _date.today()
    return f"{d.day}-{d.strftime('%b')}-{d.strftime('%y')}"


def build_customer(inputs: GrainInputs, cust: GrainCustomer,
                   prev_prices: Optional[Dict[str, int]] = None,
                   run_date: str = "") -> CustomerText:
    return build_customer_text(
        cust, inputs.matrix, inputs.delivered_distances, inputs.pref_order,
        origin_prices=inputs.origin_prices, origin_distances=inputs.origin_distances,
        freight_adj_by_shire=inputs.freight_adj, prev_prices=prev_prices, date=run_date,
    )


def build_all(inputs: GrainInputs, prev: Optional[PriceSnapshot] = None,
              run_date: str = "", errors: Optional[list] = None) -> List[CustomerText]:
    """Every customer's text block, in text-sheet order.

    Per-customer error isolation: a customer that fails to build (missing shire/distance
    row, absent grade, bad DNL, zero shire price) is SKIPPED rather than aborting the whole
    run, so one bad record among 600+ can't 500 a full generation. Pass `errors` (a list) to
    collect {customer_id, name, error} for each skipped customer; omit it to just skip.
    """
    prev = prev or {}
    out: List[CustomerText] = []
    for c in inputs.customers:
        try:
            out.append(build_customer(inputs, c, prev.get(c.customer_id), run_date))
        except Exception as e:  # noqa: BLE001 - isolate one bad record, keep the run going
            if errors is not None:
                errors.append({"customer_id": c.customer_id, "name": c.name,
                               "error": f"{type(e).__name__}: {e}"})
    return out


def build_one(inputs: GrainInputs, customer_id: str,
              prev: Optional[PriceSnapshot] = None, run_date: str = "") -> CustomerText:
    cust = inputs.by_id().get(customer_id)
    if cust is None:
        raise KeyError(f"unknown customer_id {customer_id!r}")
    prev = prev or {}
    return build_customer(inputs, cust, prev.get(customer_id), run_date)


# --- extraction / rendering -------------------------------------------------

def prices_of(ct: CustomerText) -> Dict[str, int]:
    """{grade -> price} for a built block — the snapshot row for this customer."""
    out: Dict[str, int] = {}
    for g in ct.groups:
        for sub in g.subs:
            for line in sub.lines:
                if line.price is not None:
                    out[line.grade] = line.price
    return out


def snapshot(customer_texts: List[CustomerText], inputs: GrainInputs) -> PriceSnapshot:
    by_sf = {c.sf_id: c.customer_id for c in inputs.customers}
    return {by_sf.get(ct.sf_id, ct.sf_id): prices_of(ct) for ct in customer_texts}


def render_text(customer_texts: List[CustomerText], note: Optional[str] = None) -> str:
    """The full SMS text sheet (CRLF, no trailing newline) — byte-for-byte the VBA format
    unless `note` adds a one-off line above the opt-out."""
    return render_text_sheet(customer_texts, note)


def email_payload(ct: CustomerText) -> dict:
    """Structured email data for one customer — the stable contract an email template
    (to be finalised) or an edge function consumes. Generation only; does not send."""
    return {
        "customer": {"sf_id": ct.sf_id, "name": ct.name, "phone": ct.phone,
                     "address": ct.address, "record_type": ct.record_type,
                     "taster": ct.taster, "date": ct.date},
        "sections": [
            {"heading": g.heading, "taster_note": g.taster_note,
             "sub_sections": [
                 {"basis": s.basis,
                  "lines": [{"grade": l.grade,
                             "price": l.price,     # None => POA
                             "diff": l.diff}       # "" / "+N" / "-N"
                            for l in s.lines]}
                 for s in g.subs]}
            for g in ct.groups],
    }
