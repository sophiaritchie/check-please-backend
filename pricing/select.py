"""Gating, ranking and week-over-week diff — the parts around the core calc."""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

from .models import Listing, Quote, Recipient


def region_allows(listing: Listing, recipient: Recipient) -> bool:
    """v1: no region gate (everyone gets everything). When a recipient carries
    `subscribed_regions` (future CRM field), cull to those (listing region ALL
    always passes)."""
    if recipient.subscribed_regions is None:
        return True
    return listing.region == "ALL" or listing.region in recipient.subscribed_regions


def rank_by_delivered(quotes: Iterable[Quote]) -> List[Quote]:
    """Cheapest delivered first — the order the email table uses."""
    return sorted(quotes, key=lambda q: q.delivered)


def cheapest_per_type(quotes: Iterable[Quote]) -> Dict[str, Quote]:
    """Keep the lowest-delivered quote per hay type — the grain-faithful
    'cheapest origin' behaviour (the VBA keeps the lowest ``OC_Price_Final``)."""
    best: Dict[str, Quote] = {}
    for q in quotes:
        key = q.listing.hay_type
        if key not in best or q.delivered < best[key].delivered:
            best[key] = q
    return best


def price_diff(current: float, previous: Optional[float]) -> str:
    """Week-over-week change as '+N' / '-N' / '' — port of CalculatePriceDiff."""
    if previous is None:
        return ""
    d = current - previous
    return f"+{d:g}" if d >= 0 else f"{d:g}"


# --- delivered / sell-side selection (grain Create_Delivered_Text_Data) ------

def resolve_side(buy_x: bool, sell_x: bool, var_sell_x: bool) -> str:
    """Per customer×grade BUY / SELL / SKIP decision from the preference flags.

    Faithful to the VBA elif order (``buy_x``/``sell_x`` are the fixed Buy/Sell prefs,
    ``var_sell_x`` the Variable-Sell/COTW pref):
      - buy & not sell                 -> "BUY"
      - sell & not buy                 -> "SELL"
      - var_sell                       -> "SELL"  (checked *before* the both-fixed error)
      - sell & buy (both fixed)        -> raises  (the VBA errors here)
      - otherwise                      -> "SKIP"
    """
    if buy_x and not sell_x:
        return "BUY"
    if sell_x and not buy_x:
        return "SELL"
    if var_sell_x:
        return "SELL"
    if sell_x and buy_x:
        raise ValueError("grade marked both fixed buy and fixed sell")
    return "SKIP"


def best_selling_point(
    netbacks: Iterable[Tuple[str, float]], seller_brokerage: float = 0.0
) -> Tuple[Optional[int], Optional[str]]:
    """Pick the highest net-back selling point for a SELL grade.

    ``netbacks`` is ``(shire, netback_price)`` pairs (one per selling point, each from
    :func:`pricing.core.sell_netback`). Returns ``(final_price, shire)`` where
    ``final_price = round(best_netback) + round(seller_brokerage)``, or ``(None, None)``
    when no point beats 0 or the best rounds to 0 — the VBA leaves that cell blank.

    Faithful to the VBA: ``Highest_Price`` starts at 0 and a point wins only if
    ``CalcPrice > Highest_Price`` (so a non-positive net-back never wins), then
    ``If CInt(Highest_Price) = 0 Then blank Else CInt(Highest_Price) + CInt(Seller_Brokerage_Fee)``.
    Rounding is banker's (half-to-even), matching Python ``round`` and VBA ``CInt``.
    """
    best_price = 0.0          # VBA Highest_Price starts at 0
    best_shire: Optional[str] = None
    for shire, nb in netbacks:
        if nb > best_price:
            best_price = nb
            best_shire = shire
    rounded = round(best_price)
    if rounded == 0:
        return (None, None)
    return (rounded + round(seller_brokerage), best_shire)
