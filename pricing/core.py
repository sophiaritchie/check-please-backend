"""Delivered price + quoting. Ports the arithmetic of `Create_Origin_Text_Data`."""
from __future__ import annotations

from typing import List, Optional

from .freight import Band, banded_freight, flat_freight
from .models import Listing, Quote


def delivered_price(ex_farm: float, freight: float, buyer_brokerage: float = 0.0) -> float:
    """delivered = ex-farm origin price + freight + buyer brokerage (all $/tonne).

    Matches the VBA: ``OC_Price_Final = OC_Price + OCD_DCost`` stored as
    ``OC_Price_Final + Buyer_Brokerage_Fee``. This is the **origin / buy-side** price —
    the cheapest origin delivered in to a customer.
    """
    return ex_farm + freight + buyer_brokerage


def delivered_buy(shire_price: float, freight_add: float, buyer_brokerage: float = 0.0) -> float:
    """Delivered **BUY** price (grain sell-side sheet, BUY branch): the customer's own
    shire×grade base price + the directional freight add + per-shire×grade buyer
    brokerage. All $/tonne.

    VBA: ``ShireGradePrice(shire_grade) + Final_Freight_Add + Buyer_Brokerage_Fee``.
    """
    return shire_price + freight_add + buyer_brokerage


def sell_netback(shire_price_at_point: float, freight: float, freight_adj: float = 1.0) -> float:
    """Sell-side **net-back** at one selling point (grain sell-side sheet, SELL branch):
    the buyer price at that selling point minus the freight to get there.

    VBA: ``CalcPrice = ShireCost - OCD_DCost * Freight_Adj`` where ``OCD_DCost`` is
    ``banded_freight(distance customer→point, bands of that point)`` and ``Freight_Adj``
    is the **customer's** shire×grade adjustment (not the selling point's).
    """
    return shire_price_at_point - freight * freight_adj


def quote_listing(
    listing: Listing,
    distance_km: float,
    *,
    rate_per_tonne_km: Optional[float] = None,
    bands: Optional[List[Band]] = None,
    buyer_brokerage: float = 0.0,
) -> Optional[Quote]:
    """Quote one listing at ``distance_km``. Returns None for a POA listing.

    Pass ``bands`` for the grain banded model, or ``rate_per_tonne_km`` for the hay
    v1 flat model. The listing's ``freight_pct`` is the freight adjustment.
    """
    if listing.ex_farm_price is None:
        return None
    if bands is not None:
        freight = banded_freight(distance_km, bands, listing.freight_pct)
    elif rate_per_tonne_km is not None:
        freight = flat_freight(distance_km, rate_per_tonne_km, listing.freight_pct)
    else:
        raise ValueError("provide either bands or rate_per_tonne_km")
    delivered = delivered_price(listing.ex_farm_price, freight, buyer_brokerage)
    return Quote(
        listing=listing,
        distance_km=distance_km,
        freight=freight,
        ex_farm=listing.ex_farm_price,
        brokerage=buyer_brokerage,
        delivered=delivered,
    )
