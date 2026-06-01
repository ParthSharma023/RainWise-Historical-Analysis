"""
build_data.py — RainWise daily rainfall data packer

Reads:  data/rain_YYYY.js  (2002–2026)
        data/dims.js        (gage dimension)

Writes: data/daily_packed.js

Format mirrors Rohan's dashboard — base64-encoded TypedArrays so the browser
decodes once and filters with integer index lookups instead of JSON object scans.

Run:  python build_data.py
"""

import json, re, struct, base64, math
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"

# ── helpers ──────────────────────────────────────────────────────────────────

def rain_category(r):
    if r == 0:    return "Zero Rain"
    if r < 0.3:   return "<0.3 in"
    if r < 1.0:   return "0.3-1.0 in"
    if r < 3.0:   return "1.0-3.0 in"
    if r < 5.0:   return "3.0-5.0 in"
    return "Over 5.0 in"

def date_corrected(d: date) -> date:
    return d - timedelta(days=1)

def iso_week(d: date) -> str:
    return f"{d.isocalendar()[0]}-{d.isocalendar()[1]:02d}"

def to_b64(typed_bytes: bytes) -> str:
    return base64.b64encode(typed_bytes).decode()

def pack_uint16(arr):
    return struct.pack(f"<{len(arr)}H", *arr)

def pack_float32(arr):
    return struct.pack(f"<{len(arr)}f", *arr)

def pack_uint8(arr):
    return bytes(arr)

# ── load dims (gages) ────────────────────────────────────────────────────────

dims_text = (DATA / "dims.js").read_text(encoding="utf-8")
dims_json = re.search(r"window\.DIMS\s*=\s*(\{.*)", dims_text, re.DOTALL).group(1).rstrip(";")
dims = json.loads(dims_json)
gages_raw = dims["RainGauge_HCFCD"]

gage_ids   = [g["Raingage"] for g in gages_raw]
gage_index = {g: i for i, g in enumerate(gage_ids)}  # gage id → column index

# ── load year chunks ─────────────────────────────────────────────────────────

YEARS = list(range(2002, 2027))
CATS  = ["Zero Rain", "<0.3 in", "0.3-1.0 in", "1.0-3.0 in", "3.0-5.0 in", "Over 5.0 in"]
cat_index = {c: i for i, c in enumerate(CATS)}

rows = []  # (date_str, gage_id, rain, prev_day, sso_prev)

for yr in YEARS:
    f = DATA / f"rain_{yr}.js"
    if not f.exists():
        continue
    text = f.read_text(encoding="utf-8")
    m = re.search(r"window\.RAIN_\d+\s*=\s*(\[.*?\]);", text, re.DOTALL)
    if not m:
        continue
    chunk = json.loads(m.group(1))
    rows.extend(chunk)
    print(f"  {yr}: {len(chunk):,} rows")

print(f"Total rows: {len(rows):,}")

# ── build index arrays ────────────────────────────────────────────────────────

# Collect unique dates (sorted descending — most recent first, like Rohan)
unique_dates = sorted({r[0] for r in rows}, reverse=True)
date_index   = {d: i for i, d in enumerate(unique_dates)}

# Collect unique Year-Mon values (descending)
ym_set = set()
for r in rows:
    d = date.fromisoformat(r[0])
    dc = date_corrected(d)
    ym_set.add(dc.strftime("%Y-%m"))
unique_yms = sorted(ym_set, reverse=True)
ym_index = {ym: i for i, ym in enumerate(unique_yms)}

# Collect unique years (descending)
yr_set = set()
for ym in unique_yms:
    yr_set.add(ym[:4])
unique_years = sorted(yr_set, reverse=True)

n = len(rows)
di   = []  # date index      → Uint16
gi   = []  # gage index      → Uint16
ri   = []  # rain * 1000     → Uint16  (0.000–65.535 in, enough headroom)
ci   = []  # category index  → Uint8
ymi  = []  # year-mon index  → Uint16
yri  = []  # year index      → Uint8

year_index = {y: i for i, y in enumerate(unique_years)}

skipped = 0
for r in rows:
    date_str = r[0]
    gage_id  = r[1]
    rain     = float(r[2])

    if gage_id not in gage_index:
        skipped += 1
        continue

    d  = date.fromisoformat(date_str)
    dc = date_corrected(d)
    ym = dc.strftime("%Y-%m")
    yr = dc.strftime("%Y")
    cat = rain_category(rain)

    di.append(date_index[date_str])
    gi.append(gage_index[gage_id])
    ri.append(min(65535, round(rain * 1000)))
    ci.append(cat_index[cat])
    ymi.append(ym_index[ym])
    yri.append(year_index[yr])

if skipped:
    print(f"  Skipped {skipped} rows (gage not in dims)")

print(f"Packed {len(di):,} records")

# ── encode ────────────────────────────────────────────────────────────────────

b64_di  = to_b64(pack_uint16(di))
b64_gi  = to_b64(pack_uint16(gi))
b64_ri  = to_b64(pack_uint16(ri))
b64_ci  = to_b64(pack_uint8(ci))
b64_ymi = to_b64(pack_uint16(ymi))
b64_yri = to_b64(pack_uint8(yri))

meta = {
    "n":        len(di),
    "dates":    unique_dates,
    "gages":    gage_ids,
    "cats":     CATS,
    "yearMons": unique_yms,
    "years":    unique_years,
}

# ── write output ──────────────────────────────────────────────────────────────

out = DATA / "daily_packed.js"
with out.open("w", encoding="utf-8") as f:
    f.write(f"const DAILY_META={json.dumps(meta, separators=(',',':'))};\n")
    f.write(f"const DAILY_DI='{b64_di}';\n")
    f.write(f"const DAILY_GI='{b64_gi}';\n")
    f.write(f"const DAILY_RI='{b64_ri}';\n")
    f.write(f"const DAILY_CI='{b64_ci}';\n")
    f.write(f"const DAILY_YMI='{b64_ymi}';\n")
    f.write(f"const DAILY_YRI='{b64_yri}';\n")

size_kb = out.stat().st_size / 1024
print(f"Written: {out}  ({size_kb:.0f} KB)")
