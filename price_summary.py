"""Week-over-week price-change summary of a TextSheet (port of AI-output.py).

For every commodity line in the sheet, read the " / +N" on the price line under it and
report the biggest rise and fall per commodity, plus the overall max / min.

    python price_summary.py TextSheet-2026-Week52.csv

grain_weekly.py prints this at the end of dry-run, check and real-run, between the
BEGIN/END markers below, so the GitHub Action can copy it onto the run's summary page.
"""
from __future__ import annotations

import csv
import io
import re
import sys

BEGIN = "=== PRICE CHANGE SUMMARY ==="
END = "=== END PRICE CHANGE SUMMARY ==="

# "$385 / +5". The slash is required: AI-output.py's pattern let a bare "$385" match as
# price 38 with change +5.
_CHANGE = re.compile(r"^\$?(\d+)\s*/\s*([+-]?\d+)\s*$")
_BARE = re.compile(r"^\$?\d+\s*$")            # "$385" / "$405 " (no diff) -> change 0
_POA = re.compile(r"^POA$", re.IGNORECASE)

COMMODITY_KEYWORDS = ["Almond", "Barley", "Beans", "Canola", "Chickpeas", "Cottonseed", "DDG",
                      "Faba", "Fertiliser", "Hay", "Lentils", "Lupins", "Maize", "Palm", "Peas",
                      "SORGHUM", "Soybean", "Wheat"]
_KEYWORD = re.compile("|".join(map(re.escape, COMMODITY_KEYWORDS)), re.IGNORECASE)


def _signed(n: int) -> str:
    return f"+{n}" if n >= 0 else str(n)


def changes(csv_text: str) -> list[tuple[str, int]]:
    """[(commodity, change)] for every commodity/price pair in the sheet."""
    col0 = [(r[0] if r else "") for r in csv.reader(io.StringIO(csv_text))]
    lines = [c.strip() for c in col0 if c is not None and c.strip()]   # like dropna()
    out = []
    i = 0
    while i < len(lines) - 1:
        name = lines[i].split(",")[0].strip('"').strip()
        nxt = lines[i + 1]
        m = _CHANGE.match(nxt)
        if m:
            out.append((name, int(m.group(2).replace("+", ""))))
            i += 2
        elif _POA.match(nxt) or _BARE.match(nxt):
            out.append((name, 0))
            i += 2
        else:
            i += 1
    return [(c, v) for c, v in out if _KEYWORD.search(c)]


def summarize(csv_text: str, title: str = "") -> str:
    """Markdown summary, as AI-output.py printed it."""
    ch = changes(csv_text)
    head = f"### Commodity price change summary{f' ({title})' if title else ''}"
    if not ch:
        return f"{head}\n\nNo commodity price lines found."
    per: dict[str, list[int]] = {}
    for c, v in ch:
        per.setdefault(c, []).append(v)
    bullets = [f"* **{c}**: Max: {_signed(max(v))}, Min: {_signed(min(v))}"
               for c, v in sorted(per.items())]
    hi = max(v for _, v in ch)
    lo = min(v for _, v in ch)
    hi_c = ", ".join(dict.fromkeys(c for c, v in ch if v == hi))
    lo_c = ", ".join(dict.fromkeys(c for c, v in ch if v == lo))
    return "\n".join([head, "", *bullets, "",
                      "**Overall**", "",
                      f"* Max change: {_signed(hi)} ({hi_c})",
                      f"* Min change: {_signed(lo)} ({lo_c})"])


def print_summary(csv_text: str, title: str = "") -> None:
    """Print the summary between the markers. Never raises: a summary bug must not stop a run."""
    try:
        body = summarize(csv_text, title)
    except Exception as e:  # noqa: BLE001
        body = f"Price change summary failed: {e!r}"
    print(f"\n{BEGIN}\n{body}\n{END}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python price_summary.py TextSheet.csv")
    with open(sys.argv[1], encoding="utf-8-sig", newline="") as fh:
        print(summarize(fh.read(), sys.argv[1]))
