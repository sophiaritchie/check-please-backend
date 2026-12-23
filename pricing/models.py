"""Plain data models for the pricing engine. No I/O, no sheet/Excel deps."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Optional, Tuple

from .freight import Band


@dataclass(frozen=True)
class Listing:
    """One hay offer, from the Hay Listings sheet.

    `ex_farm_price` is the sheet's `Target Price ($/t)` (per tonne; None == POA).
    `freight_pct` is the sheet's `Freight %` — the hay analog of the VBA `freightAdj`.
    """
    listing_id: str                    # LOT #
    hay_type: str                      # OATEN / VETCH / BARLEY ...
    origin_shire: str
    origin_address: str
    ex_farm_price: Optional[float]     # Target Price ($/t); None == POA
    freight_pct: float = 1.0
    commodity: str = "Hay"
    season: str = ""
    volume_t: Optional[float] = None
    region: str = "ALL"
    # feed quality (passed through to the email)
    dm: Optional[float] = None
    me: Optional[float] = None         # ME (mj/kg)
    cp: Optional[float] = None
    ndf: Optional[float] = None
    notes: str = ""
    photo_url: str = ""    # direct image URL (e.g. a Webflow CDN asset) shown in the email
    include: bool = True   # the "Send in Email" tick box — the team curates the email

    @property
    def is_poa(self) -> bool:
        return self.ex_farm_price is None


@dataclass(frozen=True)
class Recipient:
    """A hay-receiving Contact/Lead (`Hay Email Receiving = TRUE`)."""
    recipient_id: str
    name: str
    address: str                       # drives the freight distance
    shire: Optional[str] = None        # not needed for v1 flat freight
    email: Optional[str] = None
    subscribed_regions: Optional[FrozenSet[str]] = None  # future CRM gate
    first_name: Optional[str] = None   # CRM FirstName; the email greets by this


@dataclass(frozen=True)
class Quote:
    """A delivered-price result for one listing to one recipient. All $/tonne."""
    listing: Listing
    distance_km: float
    freight: float
    ex_farm: float
    brokerage: float
    delivered: float

    @property
    def dollars_per_kg_protein(self) -> Optional[float]:
        from .value import dollars_per_kg_protein
        return dollars_per_kg_protein(self.delivered, self.listing.cp) if self.listing.cp else None

    @property
    def cents_per_mj_energy(self) -> Optional[float]:
        from .value import cents_per_mj_energy
        return cents_per_mj_energy(self.delivered, self.listing.me) if self.listing.me else None


@dataclass(frozen=True)
class ShireGrade:
    """One shire×grade cell of the grain 'Delivered Commodity Prices' matrix
    (Sheets tab 'Delivered Grade Prices'). Feeds both delivered legs:
    BUY uses `price` + directional freight (`control_rate`, `dnl_adj`, `freight_adj`);
    SELL uses `price` as the net-back base at a selling point and `bands` for its freight.
    """
    shire: str
    grade: str
    price: Optional[float]             # ShireGradePrice ($/mt base); None == blank/POA
    control_rate: float = 0.0          # shire Control Rate ($/t per km, 0<r<=1) — BUY leg
    direction: str = ""                # FreightDNLShireDirectional (N/S/E/W/NE/NW/SE/SW)
    dnl_adj: float = 1.0               # DNLAdjShire
    freight_adj: float = 1.0           # FreightAdjShire
    seller_brokerage: float = 0.0      # grade block +7
    buyer_brokerage: float = 0.0       # grade block +8
    cotw: str = ""                     # ShireGradeCOTW (SELLERS / BUYERS / BOTH)
    poa: str = ""                      # GradeShirePOA flag
    is_selling_point: bool = False     # IsSellingPointShireGrade
    bands: Tuple[Band, ...] = ()       # this shire's distance-band rates (SELL freight)

    @property
    def is_poa(self) -> bool:
        return self.price is None


@dataclass(frozen=True)
class Customer:
    """A grain customer (CRM: Salesforce Contact → Farmer DB). Carries everything the
    delivered + origin calc needs per person — no Excel/grain-master-sheet dependency."""
    customer_id: str
    name: str
    address: str                       # drives distances
    shire: str
    account: str = ""                  # Subscription_Type__c: SUB / FREE
    farm_type: str = ""                # Primary_Farm_Production__c
    # 8 directional DNL values keyed by letter ("N","NE","E",...) — N_DNL__c … NE_DNL__c
    directional: Dict[str, float] = field(default_factory=dict)
    buy_grades: FrozenSet[str] = frozenset()       # Always_Shown_Weekly_Grades_BUY (fixed)
    sell_grades: FrozenSet[str] = frozenset()      # Always_Shown_Weekly_Grades_SELL (fixed)
    var_sell_grades: FrozenSet[str] = frozenset()  # COTW_Opt_In_Grades_SELL (variable)
