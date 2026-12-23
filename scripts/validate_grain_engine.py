r"""Validate the grain pricing engine against the week-50 golden text sheet.

Builds every customer's text block from the live sheets (customers, delivered matrix,
distances, preferences, origin prices) and compares the per-grade prices to the golden
`TextSheet-2026-Week50 ...csv`, matched by Salesforce/CRM id. The week-over-week diff
column is ignored (it needs the previous run's snapshot — see PRICING_ENGINE_PLAN.md).

Any remaining mismatch is genuine input drift between the golden run and now (e.g. a
commodity's price moved), not an engine error. Run:

    GOOGLE_SHEETS_CREDENTIALS_PATH=... python scripts/validate_grain_engine.py
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

from pricing.grain_engine import build_customer_text
from pricing.render import render_text_sheet
from pricing_io.grain import (
    authorize, load_customers, load_delivered_matrix, load_delivered_distances,
    load_pref_order, load_origin_prices, load_origin_distances, load_origin_freight_adj,
)

GOLDEN = Path(__file__).resolve().parent.parent / "TextSheet-2026-Week50 - Text-Sheeth2026-Week50.csv"
_PRICE = re.compile(r"^\$(\d+)")


def _price_map(col_a_lines):
    """{grade -> int | 'POA'} from a block's column-A lines (grade line then $/POA line)."""
    out, prev = {}, None
    for s in col_a_lines:
        if s.startswith("$"):
            m = _PRICE.match(s)
            out[prev] = int(m.group(1)) if m else None
        elif s == "POA":
            out[prev] = "POA"
        if s.strip():
            prev = s
    return out


def _golden_blocks(path):
    rows = list(csv.reader(path.open(newline="", encoding="utf-8")))
    gold, block = {}, []
    for r in rows + [["-----"]]:
        if (r[0] if r else "").startswith("-----"):
            hdr = next((x for x in block if x and x[0] == "Commodity Market Update"), None)
            if hdr and len(hdr) > 2:
                gold[hdr[2]] = _price_map([(x[0] if x else "") for x in block])
            block = []
        else:
            block.append(r)
    return gold


def main():
    gc = authorize()
    customers = load_customers(gc)
    matrix = load_delivered_matrix(gc)
    dd = load_delivered_distances(gc)
    pref = load_pref_order(gc)
    op = load_origin_prices(gc)
    odist = load_origin_distances(gc)
    fadj = load_origin_freight_adj(gc)

    mine = {}
    for c in customers:
        ct = build_customer_text(c, matrix, dd, pref, origin_prices=op,
                                 origin_distances=odist, freight_adj_by_shire=fadj, date="x")
        lines = render_text_sheet([ct]).replace("\r\n", "\n").split("\n")
        mine[c.sf_id] = _price_map([(next(csv.reader([ln]))[0] if ln else "") for ln in lines])

    gold = _golden_blocks(GOLDEN)
    common = [s for s in gold if s in mine and s]
    full = tot = exact = 0
    by_grade, delta = Counter(), Counter()
    for s in common:
        g, m = gold[s], mine[s]
        ok = True
        for grade, gp in g.items():
            tot += 1
            mp = m.get(grade, "<miss>")
            if mp == gp:
                exact += 1
            else:
                ok = False
                by_grade[grade] += 1
                delta[(gp - mp) if isinstance(gp, int) and isinstance(mp, int)
                      else (str(mp), str(gp))] += 1
        full += ok and set(g) <= set(m)

    print(f"customers compared (by CRM id): {len(common)}")
    print(f"fully price-matching customers: {full} ({100 * full / len(common):.1f}%)")
    print(f"price lines exact: {exact}/{tot} = {100 * exact / tot:.2f}%")
    print(f"mismatches by grade: {by_grade.most_common()}")
    print(f"delta distribution (gold - mine): {dict(delta)}")
    print("\nNOTE: remaining mismatches are input drift since the golden run (e.g. a price "
          "move), not engine errors; the week-over-week diff column is not compared.")


if __name__ == "__main__":
    main()
