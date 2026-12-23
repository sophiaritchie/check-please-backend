"""Render the weekly grain **text sheet** — the CSV the team reviews before sending and
that `weekly-texts-script.py` turns into `messages` rows.

This reproduces, byte-for-byte, the file the Excel/VBA `Create_Text_Message` macro produced
(golden: `TextSheet-2026-Week50 - Text-Sheeth2026-Week50.csv`). Every static string, the
blank-line pattern, the 109-dash separator, CRLF endings and the no-final-newline EOF are
matched so the new engine is a drop-in replacement. Pure: no I/O — callers write the
returned string to disk / a Sheet.

Column layout: col A is the message, one line per row; the block's first row also carries
the phone (B), Salesforce id (C) and record type (D: Contact / Lead / Farm). CSV quoting is
Python's QUOTE_MINIMAL, which matches the Google-Sheets export (a field is quoted iff it
contains a comma).
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from typing import List, Optional

# --- verbatim template strings (lifted from the golden text sheet) ----------

HEADER_TITLE = "Commodity Market Update"
POWERED_BY = "Powered by Check Please"

BASIS_DELIVERED = "Spot price delivered (excl. GST):"
BASIS_EX_FARM = "Spot price ex farm (excl. GST):"
HEADING_CURRENT_OPP = "Current Opportunities"
HEADING_PRIMARY = "Primary Commodity Update"

TASTER_LINE = (
    "You are currently subscribed to our Market Taster Service which gives you 1 commodity "
    "price as a market indication. If you would like to see more prices please give us a call."
)
FOOTER_INDICATIVE = (
    "Prices are indicative and subject to credit approval. The team will always aim to find "
    "the best possible price. Prices incl brokerage, discounts may apply for larger tonnages"
)
FOOTER_DIFFICULT = "Difficult to find any of these products at the quoted price?"
UPSELL_SPEAK = (
    "Something not here that you want to see? Speak to us, we can personalise the pricing "
    "and add more commodities."
)
UPSELL_UPGRADE = (
    "Something not here that you want to see? To upgrade and see all commodity prices, "
    "please contact us."
)
CONTACT_TO_ORDER = "Contact Check Please to Order"
BROKERING_TEAM = "Brokering team: 0489 943 304"
OPT_OUT = "Please reply STOP to opt out"
SEPARATOR = "-" * 109


# --- data model (what the engine hands the renderer) ------------------------

@dataclass(frozen=True)
class PriceLine:
    grade: str                 # e.g. "Wheat - SFW1"
    price: Optional[int]       # whole $/t; None renders as "POA"
    diff: str = "+0"           # grade-level week-over-week change: "+0" / "+5" / "-40"


@dataclass(frozen=True)
class PriceSub:
    """One price basis + its grade lines, e.g. all the 'delivered' grades."""
    basis: str                 # BASIS_DELIVERED or BASIS_EX_FARM
    lines: List[PriceLine]


@dataclass(frozen=True)
class PriceGroup:
    """An optional heading ('Current Opportunities' / 'Primary Commodity Update') and the
    price sub-blocks under it. A plain buy-only customer has one group with heading None.

    `taster_note` renders the Market Taster line just before this group's price blocks
    (after the heading if there is one) — it attaches to the main/primary group."""
    heading: Optional[str]
    subs: List[PriceSub]
    taster_note: bool = False


@dataclass(frozen=True)
class CustomerText:
    phone: str                 # local number as stored (no country code), e.g. "414520326"
    sf_id: str                 # Salesforce id
    record_type: str           # "Contact" / "Lead" / "Farm"
    name: str                  # "Michael Galea"
    address: str               # unquoted; the renderer re-quotes if it has commas
    date: str                  # "9-Dec-26"
    groups: List[PriceGroup]
    taster: bool = False       # Market Taster: footer uses the "upgrade" upsell variant
                               # (the in-body taster line is PriceGroup.taster_note)
    extra_footer_blank: bool = False
    # One extra blank line before the footer. In the legacy output a non-taster, no-heading,
    # SELL-only (ex-farm) customer gets two blanks before the footer — the VBA emits a
    # trailing blank for the delivered (buy) section even when that section is empty. The
    # engine must set this for an ex-farm-only / empty-delivered customer to match exactly.


# --- rendering --------------------------------------------------------------

def _price_text(pl: PriceLine, basis: str) -> str:
    """The price line. Three legacy forms (two VBA code paths):
      - diff present (either basis):     '$376 / +0'
      - no diff, ex-farm/sell basis:     '$405 '   (keeps a trailing space)
      - no diff, delivered basis:        '$828'    (no trailing space)
    POA when there is no price.
    """
    if pl.price is None:
        return "POA"
    if pl.diff:
        return f"${pl.price} / {pl.diff}"
    return f"${pl.price} " if basis == BASIS_EX_FARM else f"${pl.price}"


def block_rows(ct: CustomerText, note: Optional[str] = None) -> List[List[str]]:
    """The 4-column CSV rows for one customer, ending with the separator row.

    `note` is an optional one-off line (e.g. a Christmas message) put just above the
    opt-out line. Without it the block is byte-for-byte the VBA format."""
    rows: List[List[str]] = []
    rows.append([HEADER_TITLE, ct.phone, ct.sf_id, ct.record_type])

    def line(text: str) -> None:
        rows.append([text, "", "", ""])

    line(POWERED_BY)
    line(f"For {ct.name}")
    line(f"Price Location: {ct.address}")
    line(ct.date)
    line("")

    for group in ct.groups:
        if group.heading:
            line(group.heading)
            line("")
        if group.taster_note:
            line(TASTER_LINE)
            line("")
        for sub in group.subs:
            line(sub.basis)
            for pl in sub.lines:
                line(pl.grade)
                line(_price_text(pl, sub.basis))
            line("")                       # one blank after each basis block

    if ct.extra_footer_blank:
        line("")

    # footer (constant but for the upsell variant)
    line(FOOTER_INDICATIVE)
    line("")
    line(FOOTER_DIFFICULT)
    line("")
    line(UPSELL_UPGRADE if ct.taster else UPSELL_SPEAK)
    line("")
    line(CONTACT_TO_ORDER)
    line(BROKERING_TEAM)
    line("")
    if note:
        line(note)
        line("")
    line(OPT_OUT)
    line("")
    line(SEPARATOR)
    return rows


def render_text_sheet(customers: List[CustomerText], note: Optional[str] = None) -> str:
    """The full text-sheet CSV as a string, byte-identical to the Excel/VBA export:
    blocks separated by the 109-dash line then one blank row, CRLF endings, and **no**
    trailing newline (the file ends exactly at the last separator)."""
    all_rows: List[List[str]] = []
    for ct in customers:
        all_rows.extend(block_rows(ct, note))
        all_rows.append(["", "", "", ""])   # blank row between blocks
    if all_rows:
        all_rows.pop()                       # ...but not after the last block

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerows(all_rows)
    data = buf.getvalue()
    if data.endswith("\r\n"):                # drop the final terminator — golden has none
        data = data[:-2]
    return data
