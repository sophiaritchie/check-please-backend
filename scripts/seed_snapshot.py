"""Seed grain_price_snapshot from a legacy text-sheet CSV, so the FIRST real run shows the
week-over-week " / +N" diff column instead of bare "$N".

Why: the engine emits a diff only when the previous ISO week's prices are already in the
store. Before any real run has persisted a snapshot, the only record of last week's prices
is the legacy Excel/VBA text sheet (e.g. the week-50 golden). This parses that sheet and
writes a snapshot under ITS ISO week, so the first real run (the following week) finds it.

DRY RUN BY DEFAULT: prints what it would write and changes nothing. Pass --commit to write.
This script never sends anything; it only writes the price-snapshot table.

Usage:
  python scripts/seed_snapshot.py "TextSheet-2026-Week50 - Text-Sheeth2026-Week50.csv" --year 2026 --week 50
  python scripts/seed_snapshot.py <csv> --year 2026 --week 50 --commit
"""
import argparse
import csv
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pricing import grain_service as svc   # noqa: E402
from pricing import grain_store             # noqa: E402

HEADER_TITLE = "Commodity Market Update"    # first cell of each block's header row
SEPARATOR_MARK = "------"
_PRICE = re.compile(r"^\$(\d+)")            # "$376 / +0" | "$405 " | "$828"  (POA -> skipped)


def parse_sheet(path):
    """{sf_id -> {grade: price:int}} from the text-sheet CSV. A grade line is any row
    immediately followed by a price row ($N...); POA / blank prices are skipped."""
    with open(path, newline="", encoding="utf-8") as fh:
        rows = [r for r in csv.reader(fh)]
    out, sf_id = {}, None
    for i, r in enumerate(rows):
        c0 = r[0] if r else ""
        if c0 == HEADER_TITLE:
            sf_id = (r[2] if len(r) > 2 else "").strip()
            continue
        if not sf_id or SEPARATOR_MARK in c0:
            continue
        nxt = rows[i + 1][0] if i + 1 < len(rows) and rows[i + 1] else ""
        m = _PRICE.match(nxt.strip())
        if m and c0.strip():                # c0 is a grade, nxt is its price
            out.setdefault(sf_id, {})[c0.strip()] = int(m.group(1))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv_path")
    ap.add_argument("--year", type=int, required=True, help="ISO year the sheet represents")
    ap.add_argument("--week", type=int, required=True, help="ISO week the sheet represents")
    ap.add_argument("--commit", action="store_true", help="actually write (default: dry run)")
    args = ap.parse_args()

    by_sf = parse_sheet(args.csv_path)
    print(f"Parsed {len(by_sf)} customers, "
          f"{sum(len(v) for v in by_sf.values())} price lines from {args.csv_path}")

    # map sf_id -> customer_id (the snapshot/diff key) via the live customer loader
    inputs = svc.load_inputs()
    sf_to_cust = {c.sf_id: c.customer_id for c in inputs.customers}
    snap, unmapped = {}, 0
    for sf_id, grades in by_sf.items():
        cid = sf_to_cust.get(sf_id)
        if cid is None:
            unmapped += 1
            continue
        snap[cid] = grades
    print(f"Mapped {len(snap)} to customer_id; {unmapped} sf_ids not found in the CRM")

    if not args.commit:
        sample = next(iter(snap.items()), None)
        print("DRY RUN — nothing written. Re-run with --commit to write.")
        if sample:
            print(f"  example: {sample[0]} -> {sample[1]}")
        return

    store = grain_store.get_store()
    n = store.save_snapshot(args.year, args.week, snap)
    print(f"Wrote {n} snapshot rows to {type(store).__name__} for {args.year} W{args.week:02d}.")


if __name__ == "__main__":
    main()
