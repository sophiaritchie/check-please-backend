"""Freight cost, ported from the grain VBA `Create_Origin_Text_Data`.

Grain stores a per-shire distance-band rate matrix (sheet 'Delivered Commodity
Prices'). Within the band matching the distance, a rate <= 1 is a $/tonne-per-km
rate (multiplied by distance) and a rate > 1 is a flat $/tonne band cost; the result
is then multiplied by a per-shire x per-commodity adjustment (`freightAdj`). See VBA
lines 1911-1942.

Hay v1 collapses this to a single flat per-km rate with the listing's `Freight %` as
the adjustment — `flat_freight`. All figures are $/tonne.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

# a band is (low_km, high_km_or_None, rate); high None == open-ended ("1000+")
Band = Tuple[float, Optional[float], float]


def normalise_whole_truck_rate(rate_per_km_whole_truck: float, tonnes_per_load: float) -> float:
    """Convert a whole-truck $/km (e.g. the hay sheet's $7.50/km) to $/tonne/km.

    The engine works in $/tonne (grain's column is 'Freight Rate (per km/Tonne)'),
    so a whole-truck figure must be divided by the tonnes carried per load.
    """
    if tonnes_per_load <= 0:
        raise ValueError("tonnes_per_load must be > 0")
    return rate_per_km_whole_truck / tonnes_per_load


def flat_freight(distance_km: float, rate_per_tonne_km: float, freight_pct: float = 1.0) -> float:
    """Hay v1: freight $/t = distance * per-tonne-km rate * freight adjustment."""
    if distance_km < 0:
        raise ValueError("distance_km must be >= 0")
    return distance_km * rate_per_tonne_km * freight_pct


def banded_freight(distance_km: float, bands: List[Band], freight_adj: float = 1.0) -> float:
    """Grain model: pick the band matching the distance, apply the <=1 (per-km) vs
    >1 (flat) rule, then multiply by `freight_adj`. Faithful to VBA lines 1911-1942.
    """
    if distance_km < 0:
        raise ValueError("distance_km must be >= 0")
    for low, high, rate in bands:
        if distance_km >= low and (high is None or distance_km < high):
            # Open-ended ("1000+") band: the VBA always multiplies by distance, even
            # when rate > 1 (`If FreightDistanceRangeArray(0) = "1000+" ... rate * dist`).
            # Finite bands keep the <=1 (per-km) vs >1 (flat $/t) rule.
            if high is None:
                cost = rate * distance_km
            else:
                cost = rate * distance_km if rate <= 1 else rate
            return cost * freight_adj
    raise ValueError(f"no freight band matched distance {distance_km}")


def directional_freight_add(
    dnl_value: float, dnl_adj: float, control_rate: float, freight_adj: float = 1.0
) -> int:
    """Delivered BUY-leg freight add — the grain VBA `Final_Freight_Add`.

    Unlike origin/SELL freight this is **not** distance-banded: it is
    ``Round(Shire_DNL * DNL_Adj * Freight_rate * Freight_Adj)`` where ``Shire_DNL`` is
    the customer's directional value (their N/S/E/… DNL, picked by the shire×grade
    direction letter), ``Freight_rate`` is the shire's Control Rate (0 < rate <= 1), and
    the two adjustments are per shire×grade. ``Round`` is banker's rounding
    (half-to-even), which Python's built-in ``round`` matches.
    """
    return round(dnl_value * dnl_adj * control_rate * freight_adj)
