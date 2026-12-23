"""Grain customer + preference loader, from the grain master sheet (the same tabs the
Excel sync read). Produces `GrainCustomer` rows in the exact order the text sheet uses.

The order matters for byte parity: the legacy pipeline sorts Customer Information by
Sf Object type ascending (Contact < Farm < Lead) then Account descending (SUB < FREE),
preserving sheet order within a group, and the VBA emits customers in that order.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Tuple

import pygsheets

from pricing import Band

GRAIN_MASTER_KEY = "1KNKErbLsuigBD8grNXZKQEVjGMVRgJu6IlxcFO1EMbo"
PRICING_DB_KEY = "1R1TTMws1JA6B63Hq_z_QWOUyxJ5rNNjHcX_mbPIn1aQ"

# Customer Information columns (first 5 rows are headers; data starts at row index 5).
CI_SFID, CI_CUSTID, CI_NAME, CI_PHONE, CI_ADDR = 0, 1, 2, 3, 4
CI_ACCOUNT, CI_SHIRE = 6, 7
CI_SFTYPE, CI_PRODUCTION = 16, 17
# 8 directional DNL columns, keyed by direction letter.
DNL_COLS = {"N": 8, "E": 9, "S": 10, "W": 11, "NW": 12, "NE": 13, "SE": 14, "SW": 15}


def authorize():
    """pygsheets client from the service account (same creds as the other scripts)."""
    path = os.getenv("GOOGLE_SHEETS_CREDENTIALS_PATH")
    if path:
        return pygsheets.authorize(service_file=path)
    return pygsheets.authorize(service_account_env_var="SERVICE_ACCOUNT_JSON")


@dataclass(frozen=True)
class GrainCustomer:
    sf_id: str
    customer_id: str
    name: str
    phone: str
    address: str
    account: str                    # SUB / FREE
    shire: str
    sf_type: str                    # Contact / Lead / Farm
    production: str
    dnl: Dict[str, float]           # {"N": .., "E": .., ...} directional values
    buy: FrozenSet[str]             # grades marked x in Preferences - Buy
    sell: FrozenSet[str]            # Preferences - Sell (fixed)
    var_sell: FrozenSet[str]        # Variable Preferences - Sell (COTW / Current Opportunities)

    @property
    def taster(self) -> bool:
        """Market Taster (the taster line + 'upgrade' upsell + a single commodity)."""
        return self.account.strip().upper() == "FREE"

    @property
    def record_type(self) -> str:
        return self.sf_type


def _num(v) -> float:
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def _account_order(a: str) -> str:
    return {"SUB": "0", "FREE": "1"}.get(a.strip().upper(), "2")


def _pct(v, default: float = 1.0) -> float:
    s = str(v).replace("%", "").strip()
    try:
        return float(s) / 100.0 if s else default
    except ValueError:
        return default


def _parse_band_label(lbl: str) -> Optional[Tuple[float, Optional[float]]]:
    lbl = str(lbl).strip()
    m = re.match(r"^(\d+)\s*-\s*(\d+)$", lbl)
    if m:
        return float(m.group(1)), float(m.group(2))
    m = re.match(r"^(\d+)\s*\+$", lbl)
    if m:
        return float(m.group(1)), None
    return None


def _load_prefs(sh, title: str) -> Dict[str, FrozenSet[str]]:
    """{customer_id -> {grade names marked 'x'}} from a preferences tab.

    Row index 1 is the header: col 0 ID, col 1 Name, cols 2.. grade names. Data from row 2.
    """
    ws = sh.worksheet_by_title(title)
    v = ws.get_all_values(include_tailing_empty=True, include_tailing_empty_rows=False)
    header = v[1]
    grade_cols = {ci: header[ci].strip() for ci in range(2, len(header)) if header[ci].strip()}
    out: Dict[str, FrozenSet[str]] = {}
    for row in v[2:]:
        cid = (row[0] if row else "").strip()
        if not cid:
            continue
        marked = {
            grade_cols[ci]
            for ci in grade_cols
            if ci < len(row) and row[ci].strip().lower() == "x"
        }
        out[cid] = frozenset(marked)
    return out


def load_pref_order(gc) -> Dict[str, List[str]]:
    """{'buy'|'sell'|'var_sell' -> [grade names in sheet column order]}.

    The text output emits grades in each preference sheet's left-to-right column order
    (VBA iterates ``UsedRange.Columns``), so order matters for byte parity.
    """
    sh = gc.open_by_key(GRAIN_MASTER_KEY)
    out = {}
    for key, title in (("buy", "Preferences - Buy"), ("sell", "Preferences - Sell"),
                       ("var_sell", "Variable Preferences - Sell")):
        ws = sh.worksheet_by_title(title)
        header = ws.get_row(2, include_tailing_empty=False)   # row index 1 (1-based row 2)
        out[key] = [h.strip() for h in header[2:] if h.strip()]
    return out


def load_customers(gc) -> List[GrainCustomer]:
    """All grain customers, in text-sheet order (see module docstring)."""
    sh = gc.open_by_key(GRAIN_MASTER_KEY)
    ws = sh.worksheet_by_title("Customer Information")
    v = ws.get_all_values(include_tailing_empty=True, include_tailing_empty_rows=False)
    buy = _load_prefs(sh, "Preferences - Buy")
    sell = _load_prefs(sh, "Preferences - Sell")
    var = _load_prefs(sh, "Variable Preferences - Sell")

    rows = v[5:]
    rows.sort(key=lambda r: (
        (r[CI_SFTYPE].strip() if len(r) > CI_SFTYPE else ""),
        _account_order(r[CI_ACCOUNT] if len(r) > CI_ACCOUNT else ""),
    ))

    out: List[GrainCustomer] = []
    for r in rows:
        cid = (r[CI_CUSTID] if len(r) > CI_CUSTID else "").strip()
        if not cid:
            continue
        dnl = {d: _num(r[c]) for d, c in DNL_COLS.items() if len(r) > c}
        out.append(GrainCustomer(
            sf_id=(r[CI_SFID] if len(r) > CI_SFID else "").strip(),
            customer_id=cid,
            name=(r[CI_NAME] if len(r) > CI_NAME else "").strip(),
            phone=(r[CI_PHONE] if len(r) > CI_PHONE else "").strip(),
            address=(r[CI_ADDR] if len(r) > CI_ADDR else "").strip(),
            account=(r[CI_ACCOUNT] if len(r) > CI_ACCOUNT else "").strip(),
            shire=(r[CI_SHIRE] if len(r) > CI_SHIRE else "").strip(),
            sf_type=(r[CI_SFTYPE] if len(r) > CI_SFTYPE else "").strip(),
            production=(r[CI_PRODUCTION] if len(r) > CI_PRODUCTION else "").strip(),
            dnl=dnl,
            buy=buy.get(cid, frozenset()),
            sell=sell.get(cid, frozenset()),
            var_sell=var.get(cid, frozenset()),
        ))
    return out


# --- Delivered Grade Prices matrix -----------------------------------------
# Grade blocks stride 10 from col 7 (grade price); within a block, relative to the
# price col g: g=price, g+2=DNL direction, g+3=DNL adj %, g+4=freight adj %, g+5=COTW,
# g+7=sell brokerage, g+8=buy brokerage. Shared per pricing-point: a "Control Rate" column
# and distance-band columns (0-25 … 1000+). Pricing-point rows start at index 3
# (col 1 point, col 4 suburb, col 5 address). NOTE: fertiliser lives in its own region
# (~cols 258-263) and is loaded separately — TODO.
GRADE_COL_START = 7
GRADE_COL_STRIDE = 10


@dataclass(frozen=True)
class DeliveredGradeCell:
    price: Optional[float]      # Grade ($/mt) base price at this point (col g); None if blank
    poa: str                    # Visibility (col g+1): SHOW BOTH / POA BOTH / SHOW - BUYERS / ...
    dnl_dir: str                # direction letter (N/E/S/...) selecting the customer's DNL
    dnl_adj: float              # fraction (col g+3)
    freight_adj: float          # fraction (col g+4)
    cotw: str                   # COTW (col g+5): OFF / SELLERS / BUYERS / BOTH
    active_market: bool         # Active Market (col g+6) non-empty -> this point sells this grade
    sell_brokerage: float       # col g+7
    buy_brokerage: float        # col g+8


@dataclass(frozen=True)
class DeliveredPoint:
    shire: str                  # column A key (bare, e.g. "Towong") - matches Customer.shire
    name: str                   # column B display name (e.g. "Towong Shire")
    suburb: str
    address: str
    control_rate: float
    bands: Tuple[Band, ...]
    grades: Dict[str, DeliveredGradeCell]


def _num_or_none(v) -> Optional[float]:
    s = str(v).replace("$", "").replace(",", "").strip()
    if not s or s.upper() in ("POA", "NP"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load_delivered_matrix(gc):
    """{normalised point name -> DeliveredPoint} from Delivered Grade Prices."""
    sh = gc.open_by_key(PRICING_DB_KEY)
    ws = sh.worksheet_by_title("Delivered Grade Prices")
    v = ws.get_all_values(include_tailing_empty=True, include_tailing_empty_rows=False)
    name_row, label_row, marker_row = v[0], v[1], v[2]

    # control rate + distance-band columns (shared across grades, per point)
    control_col = next((ci for ci, lbl in enumerate(label_row)
                        if str(lbl).strip().lower() == "control rate"), None)
    band_cols: List[Tuple[int, float, Optional[float]]] = []
    for ci, lbl in enumerate(label_row):
        rng = _parse_band_label(lbl)
        if rng is not None:
            band_cols.append((ci, rng[0], rng[1]))
    band_cols.sort(key=lambda x: x[1])
    first_shared = min([c for c, _, _ in band_cols] + ([control_col] if control_col else [])
                       or [len(name_row)])

    # grade price columns: stride-10 blocks whose row-2 label is "Grade ($/mt)" — the
    # exact marker the VBA uses to build Delivered_Grade_Array (origin commodities and
    # the band/fertiliser region carry other labels and are excluded).
    grade_cols: Dict[int, str] = {}
    ci = GRADE_COL_START
    while ci < first_shared and ci < len(name_row):
        nm = name_row[ci].strip()
        if nm and ci < len(marker_row) and marker_row[ci].strip() == "Grade ($/mt)":
            grade_cols[ci] = nm
        ci += GRADE_COL_STRIDE

    out: Dict[str, DeliveredPoint] = {}
    for row in v[3:]:
        shire = (row[0] if row else "").strip()      # column A: the key Customer.shire matches
        if not shire:
            continue
        bands = [(lo, hi, _num_or_none(row[c]))
                 for c, lo, hi in band_cols if len(row) > c and _num_or_none(row[c]) is not None]
        grades = {}
        for g, gname in grade_cols.items():
            if len(row) <= g:
                continue
            grades[gname] = DeliveredGradeCell(
                price=_num_or_none(row[g]),
                poa=(row[g + 1] if len(row) > g + 1 else "").strip(),
                dnl_dir=(row[g + 2] if len(row) > g + 2 else "").strip(),
                dnl_adj=_pct(row[g + 3] if len(row) > g + 3 else ""),
                freight_adj=_pct(row[g + 4] if len(row) > g + 4 else ""),
                cotw=(row[g + 5] if len(row) > g + 5 else "").strip(),
                active_market=bool((row[g + 6] if len(row) > g + 6 else "").strip()),
                sell_brokerage=_num_or_none(row[g + 7] if len(row) > g + 7 else "") or 0.0,
                buy_brokerage=_num_or_none(row[g + 8] if len(row) > g + 8 else "") or 0.0,
            )
        out[shire] = DeliveredPoint(
            shire=shire,
            name=(row[1] if len(row) > 1 else "").strip(),
            suburb=(row[4] if len(row) > 4 else "").strip(),
            address=(row[5] if len(row) > 5 else "").strip(),
            control_rate=_num_or_none(row[control_col]) or 0.0 if control_col is not None else 0.0,
            bands=tuple(bands),
            grades=grades,
        )
    return out


# --- Fixed Grade Origin Prices (the live origin source) --------------------
# The authoritative origin sheet. Grade names in row 0 at cols 3,5,7,… as 2-col blocks
# (Price, Active Market); sub-headers row 3; data from row 4 (col 0 Origin, col 1
# Corresponding Shire, col 2 address). A cell is a $ number, "NP" (not priced) or "POA".
# "POA" also appears in a grade's Active-Market column — the live, data-driven form of
# the VBA's hard-coded MOP/SOP = POA.


@dataclass(frozen=True)
class OriginCell:
    price: Optional[float]      # ex-farm $/t at this origin, or None (NP / POA / blank)
    active: bool                # Active Market ✓ (a real numeric seller)
    poa: bool                   # offered but price-on-application (POA in price or AM cell)


@dataclass(frozen=True)
class OriginGrade:
    name: str
    cells: Dict[str, OriginCell]    # origin name -> cell
    shire_of: Dict[str, str]        # origin name -> corresponding shire


def load_origin_prices(gc) -> Dict[str, OriginGrade]:
    """{commodity -> OriginGrade} from Fixed Grade Origin Prices."""
    sh = gc.open_by_key(PRICING_DB_KEY)
    ws = sh.worksheet_by_title("Fixed Grade Origin Prices")
    v = ws.get_all_values(include_tailing_empty=True, include_tailing_empty_rows=False)
    name_row = v[0]
    grade_cols = {ci: name_row[ci].strip() for ci in range(3, len(name_row), 2)
                  if name_row[ci].strip()}
    out: Dict[str, OriginGrade] = {}
    for ci, gname in grade_cols.items():
        cells: Dict[str, OriginCell] = {}
        shire_of: Dict[str, str] = {}
        for row in v[4:]:
            origin = (row[0] if row else "").strip()
            if not origin:
                continue
            pv = (row[ci] if len(row) > ci else "").strip()
            av = (row[ci + 1] if len(row) > ci + 1 else "").strip()
            poa = "POA" in pv.upper() or "POA" in av.upper()
            price = _num_or_none(pv)
            active = ("✓" in av) or ("x" in av.lower()) or poa
            if pv == "" and av == "":
                continue
            cells[origin] = OriginCell(price=price, active=active, poa=poa)
            shire_of[origin] = (row[1] if len(row) > 1 else "").strip()
        out[gname] = OriginGrade(name=gname, cells=cells, shire_of=shire_of)
    return out


# Delivered-sheet freight-adjustment column name -> origin commodity grade name.
# The delivered sheet labels origin-commodity freight-adj columns with display names
# that differ from the grade names; the 8 "Fertiliser" columns map in grade order.
_ORIGIN_FADJ_NAME = {
    "Canola Meal": "Canola - MEAL",
    "Dry Distillers Grain": "DDG - PELLETS",
    "Loose Dry Distillers Grain": "DDG - LOOSE",
    "Cottonseed": "Cottonseed",
    "Palm Kernel": "Palm Kernel",
    "Soybean - MEAL": "Soybean - MEAL",
}
_FERT_ORDER = ["Fertiliser - UREA", "Fertiliser - LIME", "Fertiliser - MAP",
               "Fertiliser - DAP", "Fertiliser - SSP", "Fertiliser - SOA",
               "Fertiliser - MOP", "Fertiliser - SOP"]
_ALMOND_ORDER = ["Almond Hulls - MILLED", "Almond Hulls - UNMILLED"]


def load_origin_freight_adj(gc) -> Dict[str, Dict[str, float]]:
    """{shire -> {commodity -> freight_adj fraction}} from the delivered sheet's
    origin-commodity 'Freight Adjustment' columns (past the delivered-grade blocks)."""
    sh = gc.open_by_key(PRICING_DB_KEY)
    v = sh.worksheet_by_title("Delivered Grade Prices").get_all_values(
        include_tailing_empty=True, include_tailing_empty_rows=False)
    name_row, label_row = v[0], v[2]
    # map each freight-adjustment column (past col 210) to a commodity name
    col_commodity: Dict[int, str] = {}
    fert_i = almond_i = 0
    for c in range(211, len(name_row)):
        if label_row[c].strip() != "Freight Adjustment":
            continue
        nm = name_row[c].strip()
        if nm == "Fertiliser":
            if fert_i < len(_FERT_ORDER):
                col_commodity[c] = _FERT_ORDER[fert_i]
            fert_i += 1
        elif nm == "Almond Hulls":
            if almond_i < len(_ALMOND_ORDER):
                col_commodity[c] = _ALMOND_ORDER[almond_i]
            almond_i += 1
        elif nm in _ORIGIN_FADJ_NAME:
            col_commodity[c] = _ORIGIN_FADJ_NAME[nm]
    out: Dict[str, Dict[str, float]] = {}
    for row in v[3:]:
        shire = (row[0] if row else "").strip()
        if not shire:
            continue
        out[shire] = {com: _pct(row[c]) for c, com in col_commodity.items() if len(row) > c}
    return out


# --- distances -------------------------------------------------------------

def _load_distance_tab(sh, title: str) -> Dict[str, Dict[str, float]]:
    ws = sh.worksheet_by_title(title)
    v = ws.get_all_values(include_tailing_empty=True, include_tailing_empty_rows=False)
    header = v[0]                     # col 0 blank/id, cols 1.. = point names
    points = {ci: header[ci].strip() for ci in range(1, len(header)) if header[ci].strip()}
    out: Dict[str, Dict[str, float]] = {}
    for row in v[1:]:
        cid = (row[0] if row else "").strip()
        if not cid:
            continue
        out[cid] = {points[ci]: float(row[ci]) for ci in points
                    if ci < len(row) and str(row[ci]).strip().replace(".", "").isdigit()}
    return out


def load_delivered_distances(gc) -> Dict[str, Dict[str, float]]:
    """{customer_id -> {pricing point -> km}} (Delivered Commodity Distances)."""
    return _load_distance_tab(gc.open_by_key(GRAIN_MASTER_KEY), "Delivered Commodity Distances")


def load_origin_distances(gc) -> Dict[str, Dict[str, float]]:
    """{customer_id -> {"<origin>-<commodity>" -> km}} (Origin Commodity Distances).

    Header is row index 4; each column is keyed "<origin>-<commodity>" (e.g.
    "Newcastle Port-Fertiliser - UREA"); data from row 5, col 0 = Customer ID.
    """
    ws = gc.open_by_key(GRAIN_MASTER_KEY).worksheet_by_title("Origin Commodity Distances")
    v = ws.get_all_values(include_tailing_empty=True, include_tailing_empty_rows=False)
    header = v[4]
    keys = {ci: header[ci].strip() for ci in range(1, len(header)) if header[ci].strip()}
    out: Dict[str, Dict[str, float]] = {}
    for row in v[5:]:
        cid = (row[0] if row else "").strip()
        if not cid:
            continue
        out[cid] = {keys[ci]: float(row[ci]) for ci in keys
                    if ci < len(row) and str(row[ci]).strip().replace(".", "").isdigit()}
    return out
