import json, os, urllib.request, urllib.parse
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60) as r: return r.status, r.read().decode("utf-8", "replace")
    except Exception as e: return "ERR", str(e)
for u in ["https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve&field_tdr_date_value=2026&page&_format=csv",
          "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2025/all?type=daily_treasury_yield_curve&field_tdr_date_value=2025&page&_format=csv"]:
    st, t = get(u); L = t.splitlines(); print("====", u, st, len(L)); print("\n".join(L[:4]))
key = os.environ["FRED_API_KEY"]
for sid in ["DGS10", "DGS2"]:
    q = urllib.parse.urlencode({"series_id": sid, "api_key": key, "file_type": "json", "observation_start": "2026-11-20"})
    st, t = get("https://api.stlouisfed.org/fred/series/observations?" + q); print(sid, [(o["date"], o["value"]) for o in json.loads(t)["observations"]])
    q = urllib.parse.urlencode({"series_id": sid, "api_key": key, "file_type": "json"})
    st, t = get("https://api.stlouisfed.org/fred/series?" + q); print(sid, json.loads(t)["seriess"][0]["last_updated"])
