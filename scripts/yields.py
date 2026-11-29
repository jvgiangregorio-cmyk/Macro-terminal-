"""Daily government bond yields for the eight major currencies (the Yield curves tab).

Every source is the central bank's or finance ministry's own free data:
  USD  US Treasury yields from FRED (needs FRED_API_KEY)             3m to 30y
  GBP  Bank of England nominal gilt spot curve (spreadsheets in a zip) 1y to 30y
  EUR  Bundesbank German government (Bund) curve, the euro benchmark  1y to 30y
  JPY  Japan's Ministry of Finance JGB yields                        1y to 40y
  CHF  Swiss National Bank. Its daily 1y-30y curve stopped in July 2025, so
       after that only the daily 10-year yield is published.
  CAD  Bank of Canada benchmark bond yields (Valet API)               2y to long
  AUD  Reserve Bank of Australia table F2                             2y to 10y
  NZD  The Reserve Bank of New Zealand blocks automatic downloads, so only the
       OECD's monthly 10-year yield (through FRED) is available.

Most of these publish a day or two after the market date. The big history
files (Bank of England archive, old Swiss curve, Japan's full history) are
downloaded only when the saved file doesn't have that history yet; normal runs
fetch just the recent data and add it to what is already saved.

Output: docs/data/yields.json
  {"updated", "start", "currencies": {CUR: {name, src, note, freq, tenors: [...],
   dates: [...], values: {tenor: [value or null, ...]}}}, "errors": [...]}
"""

import csv
import datetime as dt
import io
import json
import re
import urllib.parse
import zipfile

from fundamentals import _get, _num

YEARS = 10   # years of daily history kept

NAMES = {"USD": "United States", "EUR": "Euro area (Germany)", "GBP": "United Kingdom", "JPY": "Japan",
         "CHF": "Switzerland", "CAD": "Canada", "AUD": "Australia", "NZD": "New Zealand"}
ORDER = ["USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD"]

FRED_US = {"1M": "DGS1MO", "3M": "DGS3MO", "6M": "DGS6MO", "1Y": "DGS1", "2Y": "DGS2", "3Y": "DGS3", "5Y": "DGS5", "7Y": "DGS7",
           "10Y": "DGS10", "20Y": "DGS20", "30Y": "DGS30"}
BOE_TENORS = {"1Y": 1, "2Y": 2, "3Y": 3, "5Y": 5, "7Y": 7, "10Y": 10, "20Y": 20, "30Y": 30}
BOE_LATEST = "https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/latest-yield-curve-data.zip"
BOE_ARCHIVE = "https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/glcnominalddata.zip"
BUBA_TENORS = {"1Y": 1, "2Y": 2, "3Y": 3, "5Y": 5, "7Y": 7, "10Y": 10, "15Y": 15, "20Y": 20, "30Y": 30}
BUBA_URL = "https://api.statistiken.bundesbank.de/rest/download/BBSIS/D.I.ZST.ZI.EUR.S1311.B.A604.R{:02d}XX.R.A.A._Z._Z.A?format=csv&lang=en"
MOF_TENORS = ["1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y", "40Y"]
MOF_RECENT = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv"
MOF_ALL = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/historical/jgbcme_all.csv"
SNB_TENORS = {"1Y": "1J", "2Y": "2J", "3Y": "3J", "5Y": "5J", "7Y": "7J", "10Y": "10J0", "15Y": "15J", "20Y": "20J", "30Y": "30J"}
SNB_CURVE_END = "2025-07-31"   # last day of the SNB's discontinued daily curve
BOC_TENORS = {"2Y": "BD.CDN.2YR.DQ.YLD", "3Y": "BD.CDN.3YR.DQ.YLD", "5Y": "BD.CDN.5YR.DQ.YLD",
              "7Y": "BD.CDN.7YR.DQ.YLD", "10Y": "BD.CDN.10YR.DQ.YLD", "Long": "BD.CDN.LONG.DQ.YLD"}
RBA_TENORS = {"2Y": "FCMYGBAG2D", "3Y": "FCMYGBAG3D", "5Y": "FCMYGBAG5D", "10Y": "FCMYGBAG10D"}

SOURCES = {
    "USD": ("US Treasury (history via FRED)", "daily", "US Treasury par yields. The latest days come straight from the Treasury's own "
            "daily curve, published the same evening; FRED, which supplies the history, is usually a business day later."),
    "EUR": ("Bundesbank", "daily", "German government (Bund) yields, the usual euro benchmark, from the Bundesbank's fitted curve."),
    "GBP": ("Bank of England", "daily", "Gilt spot (zero-coupon) yields from the Bank of England's fitted curve, usually 1-2 days behind."),
    "JPY": ("Japan Ministry of Finance", "daily", "JGB yields published by Japan's Ministry of Finance, 1 day behind."),
    "CHF": ("Swiss National Bank", "daily", "The SNB stopped publishing its daily 1-30 year curve in July 2025. Since then only the daily "
            "10-year yield is published, so the other maturities end on 31 Jul 2025. Where daily 10-year figures are missing "
            "(Aug 2025 until the SNB's recent-rates file starts) the OECD's monthly average fills in."),
    "CAD": ("Bank of Canada", "daily", "Government of Canada benchmark bond yields. 'Long' is the long-term (about 30-year) benchmark."),
    "AUD": ("Reserve Bank of Australia", "daily", "Australian government bond yields (RBA table F2), usually 1-2 days behind."),
    "NZD": ("OECD via FRED", "monthly", "The Reserve Bank of New Zealand publishes daily yields but blocks automatic downloads, "
            "so only the OECD's monthly average 10-year yield is available for free."),
}


def start_date():
    t = dt.date.today()
    return t.replace(year=t.year - YEARS, day=1).isoformat()


def fred(key, sid, start):
    q = {"series_id": sid, "api_key": key, "file_type": "json", "observation_start": start}
    obs = json.loads(_get("https://api.stlouisfed.org/fred/series/observations?" + urllib.parse.urlencode(q)))["observations"]
    return {o["date"]: v for o in obs if (v := _num(o["value"])) is not None}


# ---------------------------------------------------------------- one function per source
# Each returns {tenor: {date: value}} (only the dates it found).

TREASURY_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
                "{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
TREASURY_COLS = {"1 Mo": "1M", "3 Mo": "3M", "6 Mo": "6M", "1 Yr": "1Y", "2 Yr": "2Y", "3 Yr": "3Y", "5 Yr": "5Y",
                 "7 Yr": "7Y", "10 Yr": "10Y", "20 Yr": "20Y", "30 Yr": "30Y"}


def treasury_recent():
    """The US Treasury's own daily par yield curve for this year (and last year in early January).
    It is published each evening, a business day before FRED has it. -> {tenor: {date: value}}"""
    today = dt.date.today()
    out = {}
    for y in ([today.year - 1] if today.month == 1 and today.day <= 10 else []) + [today.year]:
        rows = list(csv.reader(io.StringIO(_get(TREASURY_URL.format(y=y)).decode("utf-8-sig", "replace"))))
        if not rows or rows[0][0].strip() != "Date":
            raise RuntimeError("unexpected reply from the Treasury")
        idx = {TREASURY_COLS[h.strip()]: i for i, h in enumerate(rows[0]) if h.strip() in TREASURY_COLS}
        for r in rows[1:]:
            try:
                day = dt.datetime.strptime(r[0].strip(), "%m/%d/%Y").date().isoformat()
            except (ValueError, IndexError):
                continue
            for t, i in idx.items():
                v = _num(r[i]) if i < len(r) else None
                if v is not None:
                    out.setdefault(t, {})[day] = v
    return out


def get_usd(key, start, have):
    out = {}
    if key:
        since = max(start, recent(have, 40))
        try:
            out = {t: fred(key, sid, since if have.get(t) else start) for t, sid in FRED_US.items()}
        except Exception as e:  # noqa: BLE001
            print(f"  USD FRED: {e}")
    try:
        for t, pts in treasury_recent().items():
            out.setdefault(t, {}).update({d: v for d, v in pts.items() if d >= start})
    except Exception as e:  # noqa: BLE001
        if not out:
            raise
        print(f"  USD Treasury: {e}")
    if not out:
        raise RuntimeError("FRED_API_KEY is not set and the Treasury didn't answer")
    return out


def excel_day(v):
    if isinstance(v, (int, float)):
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(v))).isoformat()
    if isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    return None


def boe_sheet(blob, start):
    """Nominal spot curve sheet of one Bank of England workbook -> {tenor: {date: value}}."""
    from refresh import xlsx_rows, xlsx_sheets
    sheets = xlsx_sheets(blob)
    name = next((n for n in sheets if "spot curve" in n.lower() and "short" not in n.lower()), None)
    if not name:
        raise RuntimeError("no spot curve sheet in " + ", ".join(sheets))
    rows = xlsx_rows(sheets[name])
    years = next((r for r in rows if str(r.get(0, "")).strip().lower().startswith("years")), None)
    if not years:
        raise RuntimeError("no maturities row in the Bank of England sheet")
    cols = {}
    for t, y in BOE_TENORS.items():
        c = next((c for c, v in years.items() if c and isinstance(v, (int, float)) and abs(v - y) < 0.02), None)
        if c is not None:
            cols[t] = c
    out = {t: {} for t in cols}
    for r in rows:
        day = excel_day(r.get(0))
        if not day or day < start:
            continue
        for t, c in cols.items():
            v = _num(r.get(c))
            if v is not None:
                out[t][day] = round(v, 4)
    return out


def get_gbp(_key, start, have):
    out = {}
    def add(part):
        for t, pts in part.items():
            out.setdefault(t, {}).update(pts)
    if first_day(have) is None or first_day(have) > add_days(start, 60):
        print("  GBP: downloading the Bank of England archive (one-off, ~40 MB)")
        z = zipfile.ZipFile(io.BytesIO(_get(BOE_ARCHIVE, timeout=300)))
        for n in z.namelist():
            m = re.search(r"(\d{4})\s*to\s*(\d{4}|present)", n, re.I)
            if n.lower().endswith(".xlsx") and m and (m.group(2).lower() == "present" or m.group(2) >= start[:4]):
                add(boe_sheet(z.read(n), start))
    z = zipfile.ZipFile(io.BytesIO(_get(BOE_LATEST, timeout=120)))
    n = next(n for n in z.namelist() if "nominal" in n.lower() and n.lower().endswith(".xlsx"))
    add(boe_sheet(z.read(n), start))
    return out


def get_eur(_key, start, have):
    since = max(start, recent(have, 40))
    out = {}
    for t, y in BUBA_TENORS.items():
        text = _get(BUBA_URL.format(y)).decode("utf-8-sig", "replace")
        pts = {}
        for line in text.splitlines():
            parts = line.split(",")
            if len(parts) >= 2 and re.match(r"\d{4}-\d{2}-\d{2}$", parts[0]) and parts[0] >= since:
                v = _num(parts[1])
                if v is not None:
                    pts[parts[0]] = v
        out[t] = pts
    return out


def mof_csv(text, start):
    rows = list(csv.reader(io.StringIO(text)))
    head = next((r for r in rows if r and r[0].strip() == "Date"), None)
    if not head:
        raise RuntimeError("no header in the Ministry of Finance file")
    idx = {t: head.index(t) for t in MOF_TENORS if t in head}
    out = {t: {} for t in idx}
    for r in rows:
        m = re.match(r"(\d{4})/(\d{1,2})/(\d{1,2})$", r[0].strip()) if r else None
        if not m:
            continue
        day = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        if day < start:
            continue
        for t, i in idx.items():
            v = _num(r[i]) if i < len(r) else None
            if v is not None:
                out[t][day] = v
    return out


def get_jpy(_key, start, have):
    out = mof_csv(_get(MOF_RECENT).decode("utf-8", "replace"), start)
    # The full file ends at last month's close: read it on first run, and early each month
    if first_day(have) is None or first_day(have) > add_days(start, 60) or dt.date.today().day <= 5:
        full = mof_csv(_get(MOF_ALL, timeout=120).decode("utf-8", "replace"), start)
        for t, pts in full.items():
            out.setdefault(t, {}).update({d: v for d, v in pts.items() if d not in out.get(t, {})})
    return out


def get_chf(key, start, have):
    out = {}
    tenyr = have.get("10Y", {})
    # 1. the discontinued daily curve (fixed history: download once)
    if first_day(have) is None or first_day(have) > add_days(start, 60):
        text = _get(f"https://data.snb.ch/api/cube/rendoblid/data/csv/en?fromDate={start}", timeout=120).decode("utf-8-sig")
        codes = {c: t for t, c in SNB_TENORS.items()}
        for r in csv.reader(io.StringIO(text), delimiter=";"):
            if len(r) == 3 and r[1] in codes and (v := _num(r[2])) is not None and r[0] >= start:
                out.setdefault(codes[r[1]], {})[r[0]] = v
    # 2. the daily 10-year since then, from the SNB's current-rates spreadsheet
    from refresh import xlsx_rows, xlsx_sheets
    sheets = xlsx_sheets(_get("https://www.snb.ch/public/rates/interestRates.xlsx"))
    rows = xlsx_rows(next(iter(sheets.values())))
    head = next((r for r in rows if "SNBLZ" in r.values() and any(str(v).strip() == "R10" for v in r.values())), None)
    if head:
        col = next(c for c, v in head.items() if str(v).strip() == "R10")
        for r in rows:
            day, v = excel_day(r.get(0)), _num(r.get(col))
            if day and v is not None and day > SNB_CURVE_END:
                out.setdefault("10Y", {})[day] = v
    # 3. ... and today's figure from its RSS feed, in case the spreadsheet lags
    try:
        rss = _get("https://www.snb.ch/public/rss/en/interestRates").decode("utf-8", "replace")
        for item in re.findall(r"<item>(.*?)</item>", rss, re.S):
            if "<cb:rateName>R10</cb:rateName>" in item:
                v, day = re.search(r"<cb:value>([^<]+)</cb:value>", item), re.search(r"<cb:period>([\d-]+)</cb:period>", item)
                if v and day and _num(v.group(1)) is not None:
                    out.setdefault("10Y", {})[day.group(1)] = _num(v.group(1))
    except Exception as e:  # noqa: BLE001
        print(f"  CHF RSS: {e}")
    # 4. monthly OECD average for the stretch with no daily 10-year figure
    if key:
        daily = sorted(set(tenyr) | set(out.get("10Y", {})))
        after = [d for d in daily if d > SNB_CURVE_END]
        gap_end = after[0] if after else "9999"
        try:
            for d, v in fred(key, "IRLTLT01CHM156N", SNB_CURVE_END).items():
                if SNB_CURVE_END < d < gap_end and d not in tenyr:
                    out.setdefault("10Y", {})[d] = v
        except Exception as e:  # noqa: BLE001
            print(f"  CHF monthly fill: {e}")
    return out


def get_cad(_key, start, have):
    since = max(start, recent(have, 40))
    doc = json.loads(_get(f"https://www.bankofcanada.ca/valet/observations/group/bond_yields_benchmark/json?start_date={since}"))
    out = {t: {} for t in BOC_TENORS}
    for o in doc.get("observations", []):
        for t, sid in BOC_TENORS.items():
            v = _num((o.get(sid) or {}).get("v"))
            if v is not None:
                out[t][o["d"]] = v
    return out


def get_aud(_key, start, have):
    text = _get("https://www.rba.gov.au/statistics/tables/csv/f2-data.csv").decode("utf-8-sig", "replace")
    rows = list(csv.reader(io.StringIO(text)))
    ids = next((r for r in rows if r and r[0].strip() == "Series ID"), None)
    if not ids:
        raise RuntimeError("no Series ID row in RBA table F2")
    idx = {t: ids.index(s) for t, s in RBA_TENORS.items() if s in ids}
    out = {t: {} for t in idx}
    for r in rows:
        try:
            day = dt.datetime.strptime(r[0].strip(), "%d-%b-%Y").date().isoformat()
        except (ValueError, IndexError):
            continue
        if day < start:
            continue
        for t, i in idx.items():
            v = _num(r[i]) if i < len(r) else None
            if v is not None:
                out[t][day] = v
    return out


def get_nzd(key, start, have):
    if not key:
        raise RuntimeError("FRED_API_KEY is not set")
    return {"10Y": fred(key, "IRLTLT01NZM156N", start)}


FETCH = {"USD": get_usd, "EUR": get_eur, "GBP": get_gbp, "JPY": get_jpy, "CHF": get_chf,
         "CAD": get_cad, "AUD": get_aud, "NZD": get_nzd}
TENOR_ORDER = ["1M", "3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "15Y", "20Y", "30Y", "40Y", "Long"]


# ---------------------------------------------------------------- helpers

def add_days(day, n):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


def first_day(have):
    days = [min(p) for p in have.values() if p]
    return min(days) if days else None


def recent(have, days):
    """Fetch from `days` before the newest saved date (so revisions are picked up), or everything."""
    last = [max(p) for p in have.values() if p]
    return add_days(max(last), -days) if last else "0000"


def unpack(cur):
    """Saved aligned arrays -> {tenor: {date: value}}."""
    if not cur:
        return {}
    return {t: {d: v for d, v in zip(cur["dates"], vals) if v is not None} for t, vals in cur.get("values", {}).items()}


def pack(code, series):
    tenors = [t for t in TENOR_ORDER if series.get(t)]
    dates = sorted(set().union(*(series[t].keys() for t in tenors))) if tenors else []
    src, freq, note = SOURCES[code]
    return {"name": NAMES[code], "src": src, "freq": freq, "note": note, "tenors": tenors, "dates": dates,
            "values": {t: [series[t].get(d) for d in dates] for t in tenors}}


def fetch_all(fred_key, old=None):
    """Return (payload, errors). A currency that fails keeps its saved data."""
    start = start_date()
    old_c = (old or {}).get("currencies", {})
    out, errors = {}, []
    for code in ORDER:
        have = {t: {d: v for d, v in pts.items() if d >= start} for t, pts in unpack(old_c.get(code)).items()}
        try:
            new = FETCH[code](fred_key, start, have)
            for t, pts in new.items():
                have.setdefault(t, {}).update({d: v for d, v in pts.items() if d >= start})
            n = sum(len(p) for p in new.values())
            print(f"  {code}: {n} new readings, latest {max((max(p) for p in have.values() if p), default='-')}")
            if not any(have.values()):
                raise RuntimeError("no data")
        except Exception as e:  # noqa: BLE001
            msg = f"{code}: {str(e)[:160]}"
            print("  " + msg)
            errors.append(msg)
        if any(have.values()):
            out[code] = pack(code, have)
    return {"start": start, "currencies": out}, errors
