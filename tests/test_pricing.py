"""Unit tests for the pricing library — they lock the arithmetic of the decoded
grain VBA and the hay v1 simplifications. Workbook-parity golden tests (asserting
against real grain sheet values) come in Phase 2, once the engine reads the sheets.
"""
import math

import pytest

from pricing import (
    Listing, Recipient, quote_listing, delivered_price,
    flat_freight, banded_freight, normalise_whole_truck_rate,
    dollars_per_kg_protein, cents_per_mj_energy,
    rank_by_delivered, cheapest_per_type, region_allows, price_diff,
)


def approx(a, b, tol=0.01):
    return math.isclose(a, b, abs_tol=tol)


# --- freight ---------------------------------------------------------------

def test_normalise_whole_truck_rate():
    # $7.50/km whole-truck over a 30 t load -> $0.25/t/km
    assert approx(normalise_whole_truck_rate(7.50, 30), 0.25)


def test_normalise_rejects_zero_load():
    with pytest.raises(ValueError):
        normalise_whole_truck_rate(7.50, 0)


def test_flat_freight():
    assert approx(flat_freight(140, 0.25), 35.0)        # 140 km * $0.25/t/km
    assert approx(flat_freight(140, 0.25, 0.5), 17.5)   # Freight % = 50%


def test_banded_per_km_rate():
    # rate <= 1 -> rate * distance
    bands = [(0, 100, 0.30), (100, 200, 0.25), (1000, None, 0.20)]
    assert approx(banded_freight(150, bands), 0.25 * 150)


def test_banded_flat_rate():
    # rate > 1 -> flat band cost (not multiplied by distance)
    assert approx(banded_freight(150, [(100, 200, 50.0)]), 50.0)


def test_banded_open_ended():
    bands = [(0, 1000, 0.30), (1000, None, 0.20)]
    assert approx(banded_freight(1200, bands), 0.20 * 1200)


def test_banded_with_adj():
    assert approx(banded_freight(150, [(100, 200, 0.25)], freight_adj=0.8), 0.25 * 150 * 0.8)


def test_banded_no_match_raises():
    with pytest.raises(ValueError):
        banded_freight(50, [(100, 200, 0.25)])


# --- delivered / quote -----------------------------------------------------

def test_delivered_price_with_brokerage():
    assert approx(delivered_price(250, 35, 5), 290)


def test_quote_listing_flat():
    lot = Listing("1", "OATEN", "Loddon", "Serpentine VIC", ex_farm_price=250)
    q = quote_listing(lot, 140, rate_per_tonne_km=0.25)
    assert approx(q.freight, 35)
    assert approx(q.delivered, 285)     # 250 + 35
    assert q.ex_farm == 250


def test_quote_listing_poa_returns_none():
    poa = Listing("5", "OATEN", "Loddon", "Serpentine VIC", ex_farm_price=None)
    assert quote_listing(poa, 140, rate_per_tonne_km=0.25) is None


def test_quote_listing_brokerage():
    lot = Listing("1", "OATEN", "Loddon", "Serpentine VIC", ex_farm_price=250)
    q = quote_listing(lot, 140, rate_per_tonne_km=0.25, buyer_brokerage=10)
    assert approx(q.delivered, 295)


def test_quote_listing_requires_a_rate():
    lot = Listing("1", "OATEN", "Loddon", "Serpentine VIC", ex_farm_price=250)
    with pytest.raises(ValueError):
        quote_listing(lot, 140)


# --- value metrics ---------------------------------------------------------

def test_dollars_per_kg_protein():
    assert approx(dollars_per_kg_protein(285, 9.6), 2.97)


def test_cents_per_mj_energy():
    assert approx(cents_per_mj_energy(285, 10.49), 2.72, tol=0.02)


def test_quote_value_properties():
    lot = Listing("1", "OATEN", "Loddon", "Serpentine VIC", ex_farm_price=250, cp=9.6, me=10.49)
    q = quote_listing(lot, 140, rate_per_tonne_km=0.25)
    assert approx(q.dollars_per_kg_protein, 2.97)
    assert approx(q.cents_per_mj_energy, 2.72, tol=0.02)


# --- select ----------------------------------------------------------------

def _q(hay_type, delivered):
    """A quote with zero freight so delivered == the number passed."""
    lot = Listing("x", hay_type, "Loddon", "addr", ex_farm_price=delivered)
    return quote_listing(lot, 0, rate_per_tonne_km=0)


def test_rank_by_delivered():
    qs = [_q("OATEN", 285), _q("VETCH", 235), _q("OATEN", 155)]
    assert [q.delivered for q in rank_by_delivered(qs)] == [155, 235, 285]


def test_cheapest_per_type():
    best = cheapest_per_type([_q("OATEN", 285), _q("OATEN", 155), _q("VETCH", 235)])
    assert approx(best["OATEN"].delivered, 155)
    assert approx(best["VETCH"].delivered, 235)


def test_region_gate_v1_allows_all():
    lot = Listing("1", "OATEN", "Loddon", "addr", ex_farm_price=250, region="South East")
    assert region_allows(lot, Recipient("c1", "Test", "addr")) is True


def test_region_gate_future_culls():
    lot = Listing("1", "OATEN", "Loddon", "addr", ex_farm_price=250, region="South East")
    out = Recipient("c1", "Test", "addr", subscribed_regions=frozenset({"North West"}))
    inside = Recipient("c2", "Test", "addr", subscribed_regions=frozenset({"South East"}))
    assert region_allows(lot, out) is False
    assert region_allows(lot, inside) is True


# --- diff ------------------------------------------------------------------

def test_price_diff():
    assert price_diff(285, 270) == "+15"
    assert price_diff(250, 270) == "-20"
    assert price_diff(285, None) == ""
    assert price_diff(270, 270) == "+0"
