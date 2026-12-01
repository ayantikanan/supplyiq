"""Relabel Supply_Source / Supply_Lane values with specific city names.

Region stays as its own column; only the supply plant and the lane
(origin city -> destination city) get city-level names. Numbers are untouched.

    python scripts/relabel_supply_cities.py <file-or-folder> [...]
"""
from __future__ import annotations

import sys
from pathlib import Path

from openpyxl import load_workbook

ARROW = " → "

# supply plants (Supply_Source)
SOURCE = {
    "Central Manufacturing Plant": "Indianapolis, IN — Manufacturing Plant",
    "East Coast Cold-Chain Plant": "Raleigh, NC — Cold-Chain Plant",
    "West Plant": "Reno, NV — Manufacturing Plant",
    "Basel Plant, Switzerland": "Basel, Switzerland — Manufacturing Plant",
    "Cork Plant, Ireland": "Cork, Ireland — Manufacturing Plant",
    "New Jersey Plant, USA": "Morris Plains, NJ, USA — Manufacturing Plant",
    "Hyderabad Plant, India": "Hyderabad, India — Manufacturing Plant",
    "Singapore Plant, Singapore": "Tuas, Singapore — Manufacturing Plant",
}
# lane origin (short plant label) -> city
ORIGIN = {
    "Central Plant": "Indianapolis, IN", "East Coast Plant": "Raleigh, NC",
    "West Plant": "Reno, NV", "Basel, CH": "Basel, CH", "Cork, IE": "Cork, IE",
    "New Jersey, US": "Morris Plains, NJ", "Hyderabad, IN": "Hyderabad, IN",
    "Singapore, SG": "Tuas, SG",
}
# lane destination (region) -> distribution-centre city
DEST = {
    "Central Region": "Chicago, IL", "East Region": "Newark, NJ",
    "North Region": "Minneapolis, MN", "South Region": "Dallas, TX",
    "West Region": "Los Angeles, CA",
    "North America": "Memphis, TN, US", "Europe": "Frankfurt, DE",
    "Latin America": "São Paulo, BR", "Asia-Pacific": "Sydney, AU",
    "Middle East & Africa": "Dubai, AE", "Greater China": "Shanghai, CN",
    "India": "Mumbai, IN", "Nordics": "Stockholm, SE",
}


def relabel(v):
    if not isinstance(v, str):
        return v
    s = v.strip()
    if s in SOURCE:
        return SOURCE[s]
    if ARROW.strip() in s:
        o, _, d = (p.strip() for p in s.partition(ARROW.strip()))
        if o in ORIGIN or d in DEST:
            return f"{ORIGIN.get(o, o)}{ARROW}{DEST.get(d, d)}"
    return v


def process(path: Path) -> int:
    wb = load_workbook(path)
    n = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                new = relabel(c.value)
                if new is not c.value and new != c.value:
                    c.value = new
                    n += 1
        # widen supply columns a little so city names fit
        for c in ws[1] + (ws[2] if ws.max_row > 1 else ()):
            if isinstance(c.value, str) and c.value.strip() in ("Supply_Source", "Supply_Lane", "Supply Source", "Supply Lane"):
                ws.column_dimensions[c.column_letter].width = 42
    if n:
        wb.save(path)
    return n


def main(args):
    files = []
    for a in args:
        p = Path(a)
        files += sorted(p.glob("*.xlsx")) if p.is_dir() else [p]
    for f in files:
        if f.name.startswith("~$"):
            continue
        try:
            print(f"{f}: {process(f)} cells relabelled")
        except PermissionError:
            print(f"{f}: SKIPPED (open in Excel — close it and re-run)")


if __name__ == "__main__":
    main(sys.argv[1:])
