"""Grain pricing engine — the orchestration ported from the workbook VBA
(`Create_Delivered_Text_Data` + `Create_Text_Message` in Module1.bas).

Two layers:
  * `delivered_value` — per customer×grade BUY delivered price or SELL best-net-back,
    faithful to `Create_Delivered_Text_Data` (and the Phase-1 arithmetic in `pricing`).
  * `build_customer_text` — assembles a `render.CustomerText` with the Current
    Opportunities / ex-farm / delivered sections in preference-sheet column order,
    faithful to `Create_Text_Message`.

Origin commodities (Canola MEAL, Cottonseed, Fertiliser sub-grades, …) come from a
separate origin calc and are passed in via `origin_prices` (see `origin_value`).

The week-over-week diff column is NOT produced here: it needs the previous run's
Data-Delivered / Data-Origin snapshot, which the legacy pipeline read from stored
weekly xlsx files. Lines render with no diff (matching the golden's no-diff style)
until a snapshot store exists.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from pricing import banded_freight, best_selling_point, directional_freight_add, resolve_side
from pricing.render import (
    BASIS_DELIVERED, BASIS_EX_FARM, HEADING_CURRENT_OPP, HEADING_PRIMARY,
    CustomerText, PriceGroup, PriceLine, PriceSub,
)

# POA visibility values (Delivered Grade Prices, col g+1) that force a "POA" line.
POA_SELL_SIDE = {"POA BOTH", "SHOW - BUYERS"}   # ex-farm/sell section shows POA
POA_BUY_SIDE = {"POA BOTH", "SHOW - SELLERS"}   # delivered/buy section shows POA
COTW_SELL = {"SELLERS", "BOTH"}                 # grade is a Current-Opportunity sell


def delivered_detail(cust, grade, matrix, delivered_distances
                     ) -> Tuple[str, Optional[int], str]:
    """Return (side, value, selling_shire) for one customer×grade from the delivered matrix.

    `side` is BUY / SELL / SKIP (SKIP -> value None). For SELL, value is None when the best
    net-back rounds to 0 (the VBA leaves the cell blank) and `selling_shire` is the winning
    point (blank for BUY/SKIP/blank). This is the per-grade detail the Data-Delivered QA
    sheet needs; `delivered_value` is the (value, side) view the text sheet uses.
    Ported from `Create_Delivered_Text_Data`.
    """
    point = matrix.get(cust.shire)
    if point is None:
        raise KeyError(f"shire {cust.shire!r} not in delivered matrix (customer {cust.customer_id})")
    cell = point.grades.get(grade)
    if cell is None:
        raise KeyError(f"grade {grade!r} not in delivered matrix")

    side = resolve_side(grade in cust.buy, grade in cust.sell, grade in cust.var_sell)
    if side == "SKIP":
        return ("SKIP", None, "")
    if cell.price in (None, 0):
        raise ValueError(f"no shire price for {cust.shire}_{grade}")

    if side == "BUY":
        dnl_val = cust.dnl.get(cell.dnl_dir)
        if dnl_val is None:
            raise ValueError(f"no DNL direction {cell.dnl_dir!r} for customer {cust.customer_id}")
        add = directional_freight_add(dnl_val, cell.dnl_adj, point.control_rate, cell.freight_adj)
        return ("BUY", int(round(cell.price + add + cell.buy_brokerage)), "")

    # SELL: best net-back over every point that is an active market for this grade.
    netbacks: List[Tuple[str, float]] = []
    for p in matrix.values():
        pc = p.grades.get(grade)
        if pc is None or not pc.active_market or pc.price is None:
            continue
        dist = delivered_distances.get(cust.customer_id, {}).get(p.shire)
        if dist is None:
            continue  # VBA errors; we skip (incomplete distance sheet) and note upstream
        freight = banded_freight(dist, list(p.bands), cell.freight_adj)  # customer's freight_adj
        netbacks.append((p.shire, pc.price - freight))
    value, shire = best_selling_point(netbacks, cell.sell_brokerage)
    return ("SELL", value, shire or "")


def delivered_value(cust, grade, matrix, delivered_distances) -> Tuple[Optional[int], str]:
    """(value, side) view used by the text sheet. See `delivered_detail`."""
    side, value, _shire = delivered_detail(cust, grade, matrix, delivered_distances)
    return (value, side)


def origin_detail(cust, commodity, origin_prices, origin_distances, matrix,
                  freight_adj_by_shire, brokerage: float = 0.0
                  ) -> Tuple[object, str]:
    """Return (price|"POA"|None, origin) for an origin commodity.

    delivered = origin ex-farm price + banded_freight(origin->customer, customer-shire
    bands, per-shire×commodity freight adj); cheapest active origin wins, + brokerage.
    `origin` is the winning source (blank for POA/None). POA when the only active sources
    are POA-marked (the live form of VBA MOP/SOP=POA). This is the per-commodity detail the
    Data-Origin QA sheet needs; `origin_value` is the price-only view the text sheet uses.
    Ported from `Create_Origin_Text_Data` against the live Fixed Grade Origin Prices.
    """
    og = origin_prices.get(commodity)
    if og is None:
        return (None, "")
    point = matrix.get(cust.shire)
    bands = list(point.bands) if point else []
    fadj = freight_adj_by_shire.get(cust.shire, {}).get(commodity, 1.0)
    dists = origin_distances.get(cust.customer_id, {})
    best: Optional[float] = None
    best_origin = ""
    any_poa = False
    for origin, cell in og.cells.items():
        if not cell.active:
            continue
        if cell.poa or cell.price is None:
            any_poa = any_poa or cell.poa
            continue
        dist = dists.get(f"{origin}-{commodity}")
        if dist is None:
            continue
        delivered = cell.price + banded_freight(dist, bands, fadj)
        if best is None or delivered < best:
            best = delivered
            best_origin = origin
    if best is not None:
        return (best + brokerage, best_origin)   # UNROUNDED (the Data-Origin sheet shows the float)
    return ("POA", "") if any_poa else (None, "")


def origin_value(cust, commodity, origin_prices, origin_distances, matrix,
                 freight_adj_by_shire, brokerage: float = 0.0):
    """Lowest delivered-in price for an origin commodity, or "POA", or None.
    Price-only (ROUNDED) view used by the text sheet. See `origin_detail`."""
    price, _origin = origin_detail(cust, commodity, origin_prices, origin_distances, matrix,
                                   freight_adj_by_shire, brokerage)
    return int(round(price)) if isinstance(price, (int, float)) else price


def _line(grade: str, price: Optional[int], poa: bool) -> PriceLine:
    return PriceLine(grade=grade, price=None if poa else price, diff="")


def week_diff(current: Optional[int], previous: Optional[int]) -> str:
    """Week-over-week change string, port of the VBA `CalculatePriceDiff` / origin diff.

    "" when there is no comparable previous price (missing, or a previous of 0, which the
    VBA treats as no past price); otherwise "+N" / "-N" versus last run's price. Feeding
    the previous run's snapshot (see grain_store) reproduces the golden's " / +N" column.
    """
    if current is None or previous in (None, 0):
        return ""
    d = current - previous
    return f"+{d}" if d >= 0 else f"{d}"


def build_customer_text(cust, matrix, delivered_distances, pref_order,
                        origin_prices=None, origin_distances=None,
                        freight_adj_by_shire=None, origin_brokerage: float = 0.0,
                        prev_prices=None, date: str = "") -> CustomerText:
    """Assemble the per-customer text block (sections + grade order), per
    `Create_Text_Message`. Origin commodities in the buy section are priced via
    `origin_value` from the live Fixed Grade Origin Prices (Phase B).

    `prev_prices` is an optional {grade -> last-run price} for this customer; when given,
    each line carries its week-over-week diff (" / +N"). Omit it (default) for a run with
    no prior snapshot — lines render with no diff.
    """
    origin_prices = origin_prices or {}
    origin_distances = origin_distances or {}
    freight_adj_by_shire = freight_adj_by_shire or {}
    pv = prev_prices or {}
    shire = cust.shire
    point = matrix.get(shire)
    groups: List[PriceGroup] = []

    def L(grade: str, price: Optional[int]) -> PriceLine:
        return PriceLine(grade, price, diff=week_diff(price, pv.get(grade)))

    def grade_cotw(g):
        return point.grades[g].cotw if point and g in point.grades else ""

    def grade_poa(g):
        return point.grades[g].poa if point and g in point.grades else ""

    # 1. Current Opportunities (variable sell, ex-farm) — runs for SUB *and* FREE.
    # A var-sell grade shows when COTW at this shire is SELLERS/BOTH and either it is not
    # already a fixed sell, or (FREE only) it is not the taster's own Wheat - SFW1.
    # Faithful to the VBA condition before the SUB/FREE split.
    var_lines: List[PriceLine] = []
    for g in pref_order.get("var_sell", []):
        if g not in cust.var_sell or g not in point.grades:
            continue
        if grade_cotw(g) not in COTW_SELL:
            continue
        include = (g not in cust.sell) or (cust.taster and g != "Wheat - SFW1")
        if not include:
            continue
        val, _ = delivered_value(cust, g, matrix, delivered_distances)
        if val is not None and val > 0:
            var_lines.append(L(g, val))
    if var_lines:
        groups.append(PriceGroup(HEADING_CURRENT_OPP, [PriceSub(BASIS_EX_FARM, var_lines)]))

    if cust.taster:   # FREE: taster line + a single Wheat - SFW1 (ex-farm if a sell net-back)
        val, side = delivered_value(cust, "Wheat - SFW1", matrix, delivered_distances)
        basis = BASIS_EX_FARM if side == "SELL" and val is not None else BASIS_DELIVERED
        groups.append(PriceGroup(
            heading=HEADING_PRIMARY if var_lines else None, taster_note=True,
            subs=[PriceSub(basis, [L("Wheat - SFW1", val)])],
        ))
        return CustomerText(phone=cust.phone, sf_id=cust.sf_id, record_type=cust.record_type,
                            name=cust.name, address=cust.address, date=date,
                            groups=groups, taster=True)

    # 2. Primary Commodity Update — fixed sell (ex-farm) then fixed buy (delivered).
    primary_subs: List[PriceSub] = []

    sell_lines: List[PriceLine] = []
    for g in pref_order.get("sell", []):
        if g not in cust.sell:
            continue
        if grade_poa(g) in POA_SELL_SIDE:
            sell_lines.append(_line(g, None, poa=True))
        elif g in point.grades:
            val, _ = delivered_value(cust, g, matrix, delivered_distances)
            sell_lines.append(L(g, val))
    if sell_lines:
        primary_subs.append(PriceSub(BASIS_EX_FARM, sell_lines))

    buy_lines: List[PriceLine] = []
    for g in pref_order.get("buy", []):
        if g not in cust.buy:
            continue
        if g in point.grades:                       # delivered-matrix grade
            if grade_poa(g) in POA_BUY_SIDE:
                buy_lines.append(_line(g, None, poa=True))
            else:
                val, _ = delivered_value(cust, g, matrix, delivered_distances)
                buy_lines.append(L(g, val))
        elif g in origin_prices:                     # origin commodity (Products)
            ov = origin_value(cust, g, origin_prices, origin_distances, matrix,
                              freight_adj_by_shire, origin_brokerage)
            if ov == "POA":
                buy_lines.append(_line(g, None, poa=True))
            elif ov is not None:
                buy_lines.append(L(g, ov))
    if buy_lines:
        primary_subs.append(PriceSub(BASIS_DELIVERED, buy_lines))

    heading = HEADING_PRIMARY if var_lines else None
    if primary_subs:
        groups.append(PriceGroup(heading, primary_subs))

    return CustomerText(phone=cust.phone, sf_id=cust.sf_id, record_type=cust.record_type,
                        name=cust.name, address=cust.address, date=date,
                        groups=groups, taster=False)
