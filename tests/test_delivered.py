"""Unit tests for the delivered / sell-side port (grain VBA `Create_Delivered_Text_Data`).

These lock the decoded arithmetic and the faithful-port gotchas (PRICING_ENGINE_PLAN.md
§1): the open-ended `1000+` band always multiplies by distance, banker's rounding, the
SELL freight-adjustment keyed on the *customer's* shire, the both-fixed preference error,
and the blank-when-not-positive net-back rule.

NOTE: these assert the VBA *arithmetic* with hand-derived values. True workbook-parity
golden tests (real `Delivered Grade Prices` cells, asserted to the cent) are a follow-up
that needs a live read of the sheet — see §4 "Phase-1 prerequisite".
"""
import math

import pytest

from pricing import (
    banded_freight, directional_freight_add,
    delivered_buy, sell_netback,
    resolve_side, best_selling_point,
    ShireGrade, Customer,
)


def approx(a, b, tol=0.01):
    return math.isclose(a, b, abs_tol=tol)


# --- banded_freight: the open-ended "1000+" fix ----------------------------

def test_open_ended_band_always_multiplies_even_when_rate_gt_1():
    # VBA: the "1000+" band does rate * distance regardless of rate magnitude,
    # unlike finite bands (>1 => flat). rate 1.50 over 1200 km -> 1800, not 1.50.
    bands = [(0, 1000, 0.30), (1000, None, 1.50)]
    assert approx(banded_freight(1200, bands), 1.50 * 1200)


def test_finite_band_rate_gt_1_is_still_flat():
    assert approx(banded_freight(500, [(0, 1000, 1.50)]), 1.50)


# --- directional_freight_add (delivered BUY leg) ---------------------------

def test_directional_freight_add_basic():
    # Round(dnl_value * dnl_adj * control_rate * freight_adj)
    assert directional_freight_add(120, 1.0, 0.25, 1.0) == 30


def test_directional_freight_add_with_adjustments():
    # 120 * 0.9 * 0.25 * 1.1 = 29.7 -> 30
    assert directional_freight_add(120, 0.9, 0.25, 1.1) == 30


def test_directional_freight_add_bankers_rounding():
    # VBA Round / Python round are both half-to-even:
    assert directional_freight_add(130, 1.0, 0.25, 1.0) == 32   # 32.5 -> 32 (even)
    assert directional_freight_add(134, 1.0, 0.25, 1.0) == 34   # 33.5 -> 34 (even)


# --- delivered_buy ---------------------------------------------------------

def test_delivered_buy():
    assert approx(delivered_buy(300, 30, 5), 335)


def test_delivered_buy_default_brokerage():
    assert approx(delivered_buy(300, 30), 330)


# --- sell_netback ----------------------------------------------------------

def test_sell_netback():
    # ShireCost - freight * freight_adj
    assert approx(sell_netback(400, 30, 1.0), 370)


def test_sell_netback_adj_uses_customer_shire_value():
    # freight_adj is the customer's shire x grade adj; 0.9 shrinks the freight leg.
    assert approx(sell_netback(400, 30, 0.9), 373)


def test_sell_netback_default_adj():
    assert approx(sell_netback(400, 30), 370)


# --- best_selling_point ----------------------------------------------------

def test_best_selling_point_picks_highest_and_adds_seller_brokerage():
    out = best_selling_point([("Geelong", 370.0), ("Portland", 290.0)], seller_brokerage=5)
    assert out == (375, "Geelong")


def test_best_selling_point_blank_when_no_positive_netback():
    # VBA Highest_Price starts at 0 and only a strictly-greater point wins.
    assert best_selling_point([("A", -10.0), ("B", 0.0)]) == (None, None)


def test_best_selling_point_blank_when_best_rounds_to_zero():
    # A positive net-back that CInt()s to 0 is left blank.
    assert best_selling_point([("A", 0.4)]) == (None, None)


def test_best_selling_point_bankers_rounding():
    # 12.5 is selected (>0) then rounds half-to-even to 12.
    assert best_selling_point([("A", 12.5)]) == (12, "A")


def test_best_selling_point_rounds_both_terms():
    assert best_selling_point([("A", 12.6)], seller_brokerage=3) == (16, "A")  # 13 + 3


def test_best_selling_point_preserves_negative_seller_brokerage():
    # Seller brokerage is added as stored (may be a negative fee).
    assert best_selling_point([("A", 370.0)], seller_brokerage=-4) == (366, "A")


# --- resolve_side ----------------------------------------------------------

def test_resolve_side_buy():
    assert resolve_side(buy_x=True, sell_x=False, var_sell_x=False) == "BUY"


def test_resolve_side_sell_fixed():
    assert resolve_side(buy_x=False, sell_x=True, var_sell_x=False) == "SELL"


def test_resolve_side_sell_variable():
    assert resolve_side(buy_x=False, sell_x=False, var_sell_x=True) == "SELL"


def test_resolve_side_variable_wins_over_both_fixed():
    # var_sell is checked before the both-fixed error -> SELL, no raise.
    assert resolve_side(buy_x=True, sell_x=True, var_sell_x=True) == "SELL"


def test_resolve_side_both_fixed_raises():
    with pytest.raises(ValueError):
        resolve_side(buy_x=True, sell_x=True, var_sell_x=False)


def test_resolve_side_skip():
    assert resolve_side(buy_x=False, sell_x=False, var_sell_x=False) == "SKIP"


# --- composed worked examples (mini golden cases) --------------------------

def test_buy_worked_example():
    # Loddon customer, Wheat: base 300, N_DNL 120, control 0.25, adjustments 1.0,
    # buyer brokerage 5 -> 300 + Round(120*1*0.25*1) + 5 = 335.
    add = directional_freight_add(120, 1.0, 0.25, 1.0)
    assert approx(delivered_buy(300, add, buyer_brokerage=5), 335)


def test_sell_worked_example():
    # Two selling points; keep the highest net-back, then + seller brokerage.
    f_geelong = banded_freight(100, [(0, 200, 0.30)])          # 30
    f_portland = banded_freight(300, [(0, 1000, 0.40)])        # 120
    nb_geelong = sell_netback(400, f_geelong, freight_adj=1.0)  # 370
    nb_portland = sell_netback(410, f_portland, freight_adj=1.0)  # 290
    assert best_selling_point(
        [("Geelong", nb_geelong), ("Portland", nb_portland)], seller_brokerage=5
    ) == (375, "Geelong")


# --- models ----------------------------------------------------------------

def test_shiregrade_poa():
    sg = ShireGrade("Loddon", "Wheat - SFW1", price=None)
    assert sg.is_poa is True
    assert ShireGrade("Loddon", "Wheat - SFW1", price=300).is_poa is False


def test_customer_defaults():
    c = Customer("A00001", "Joe", "1 Farm Rd", "Loddon")
    assert c.directional == {} and c.buy_grades == frozenset()
    c2 = Customer("A2", "Jo", "addr", "Loddon", directional={"N": 120.0},
                  buy_grades=frozenset({"Wheat - SFW1"}))
    assert c2.directional["N"] == 120.0
