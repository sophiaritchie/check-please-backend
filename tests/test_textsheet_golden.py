"""Golden parity test for the grain text-sheet renderer.

Parses the real Excel/VBA output (`TextSheet-2026-Week50...csv`, 610 customer blocks) into
the renderer's structured input, renders it back, and asserts the result is **byte-identical**
to the original file. This proves `pricing.render` reproduces the legacy output exactly —
every static string, blank line, the separator, CRLF endings and the no-final-newline EOF.

The one thing this does NOT cover is whether the loaders/engine produce the same *values*
from the live sheets; that needs a networked end-to-end run (diff the generated file against
the week's golden file) and is the remaining acceptance gate.
"""
import re
from pathlib import Path

import pytest

from pricing.render import (
    CustomerText, PriceGroup, PriceSub, PriceLine, render_text_sheet, block_rows,
    HEADER_TITLE, POWERED_BY, TASTER_LINE, FOOTER_INDICATIVE,
    BASIS_DELIVERED, BASIS_EX_FARM, HEADING_CURRENT_OPP, HEADING_PRIMARY,
)

GOLDEN = Path(__file__).resolve().parent.parent / "TextSheet-2026-Week50 - Text-Sheeth2026-Week50.csv"
_PRICE = re.compile(r"^\$(\d+)(?: / (.+))?\s*$")  # "$376 / +0" | "$405 " | "$828"

# The golden holds 610 customers' names/phones/addresses, so it is git-ignored (see
# .gitignore). Keep a copy locally to run this parity test; skip cleanly when it is absent.
pytestmark = pytest.mark.skipif(
    not GOLDEN.exists(), reason="golden text sheet (customer PII, git-ignored) not present")


def _read_rows():
    import csv
    with open(GOLDEN, newline="", encoding="utf-8") as fh:
        return list(csv.reader(fh))


def _split_blocks(rows):
    hdr = [i for i, r in enumerate(rows) if r and r[0] == HEADER_TITLE]
    bounds = hdr + [len(rows)]
    return [rows[a:b] for a, b in zip(hdr, bounds[1:])]


def _parse_block(b) -> CustomerText:
    phone, sf_id, record_type = b[0][1], b[0][2], b[0][3]
    assert b[1][0] == POWERED_BY
    name = b[2][0][len("For "):]
    address = b[3][0][len("Price Location: "):]
    date = b[4][0]
    assert b[5][0] == ""
    i = 6
    taster = False

    # count blank lines immediately before the footer (normally 1; 2 for the
    # ex-farm-only / empty-delivered edge case)
    fi = next(k for k, r in enumerate(b) if r[0] == FOOTER_INDICATIVE)
    pre_footer_blanks = 0
    k = fi - 1
    while k >= 0 and b[k][0] == "":
        pre_footer_blanks += 1
        k -= 1
    extra_footer_blank = pre_footer_blanks >= 2

    groups = []
    cur = None
    while b[i][0] != FOOTER_INDICATIVE:
        line = b[i][0]
        if line in (HEADING_CURRENT_OPP, HEADING_PRIMARY):
            cur = PriceGroup(line, [])
            groups.append(cur)
            assert b[i + 1][0] == ""
            i += 2
        elif line == TASTER_LINE:
            taster = True
            if cur is None:
                cur = PriceGroup(None, [], taster_note=True)
                groups.append(cur)
            else:  # attach to the current (primary) group; it has no subs yet
                cur = PriceGroup(cur.heading, cur.subs, taster_note=True)
                groups[-1] = cur
            assert b[i + 1][0] == ""
            i += 2
        elif line in (BASIS_DELIVERED, BASIS_EX_FARM):
            if cur is None:
                cur = PriceGroup(None, [])
                groups.append(cur)
            sub = PriceSub(line, [])
            cur.subs.append(sub)
            i += 1
            while b[i][0] != "":
                grade, price_text = b[i][0], b[i + 1][0]
                if price_text == "POA":
                    sub.lines.append(PriceLine(grade, None, ""))
                else:
                    m = _PRICE.match(price_text)
                    assert m, f"bad price line {price_text!r}"
                    sub.lines.append(PriceLine(grade, int(m.group(1)), m.group(2) or ""))
                i += 2
            i += 1  # skip the blank after the basis block
        elif line == "":
            i += 1
        else:
            raise AssertionError(f"unexpected body line {line!r} for {name}")

    return CustomerText(phone, sf_id, record_type, name, address, date, groups,
                        taster, extra_footer_blank)


@pytest.mark.skipif(not GOLDEN.exists(), reason="golden text sheet not present")
def test_full_file_byte_parity():
    rows = _read_rows()
    blocks = _split_blocks(rows)
    assert len(blocks) == 610
    customers = [_parse_block(b) for b in blocks]

    rendered = render_text_sheet(customers)
    golden = GOLDEN.read_text(encoding="utf-8", newline="")

    assert rendered == golden, "rendered text sheet is not byte-identical to the golden file"


@pytest.mark.skipif(not GOLDEN.exists(), reason="golden text sheet not present")
def test_block_count_and_record_types():
    customers = [_parse_block(b) for b in _split_blocks(_read_rows())]
    kinds = {}
    for c in customers:
        kinds[c.record_type] = kinds.get(c.record_type, 0) + 1
    assert kinds == {"Contact": 155, "Lead": 414, "Farm": 41}
    assert sum(1 for c in customers if c.taster) == 347


# --- small hand-built sanity cases (independent of the parser) --------------

def test_buy_only_block_shape():
    ct = CustomerText(
        phone="414520326", sf_id="X", record_type="Contact", name="Jo Farmer",
        address="1 Farm Rd, Townsville, QLD, 4810", date="9-Dec-26",
        groups=[PriceGroup(None, [PriceSub(BASIS_DELIVERED, [
            PriceLine("Wheat - SFW1", 376, "+0"),
            PriceLine("Faba Beans - FIESTA", None, ""),
        ])])],
    )
    rows = block_rows(ct)
    assert rows[0] == ["Commodity Market Update", "414520326", "X", "Contact"]
    cola = [r[0] for r in rows]
    assert "Spot price delivered (excl. GST):" in cola
    assert "$376 / +0" in cola
    assert "POA" in cola
    assert rows[-1][0] == "-" * 109


def test_taster_uses_upgrade_upsell():
    from pricing.render import UPSELL_UPGRADE, UPSELL_SPEAK
    ct = CustomerText("1", "Y", "Contact", "Taster Person", "addr", "9-Dec-26",
                      groups=[PriceGroup(None, [PriceSub(BASIS_DELIVERED,
                              [PriceLine("Wheat - SFW1", 321, "+0")])], taster_note=True)],
                      taster=True)
    cola = [r[0] for r in block_rows(ct)]
    assert TASTER_LINE in cola
    assert UPSELL_UPGRADE in cola and UPSELL_SPEAK not in cola
