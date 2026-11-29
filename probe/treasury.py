import json, os, sys
sys.path.insert(0, "scripts")
import refresh
key = os.environ["FRED_API_KEY"]
refresh.fetch_fred(key)
f = json.load(open("docs/data/fred.json"))["series"]
for sid in ["DGS3MO", "DGS2", "DGS10", "DGS30", "T10Y2Y"]: print(sid, f[sid]["obs"][-4:])
refresh.fetch_yields(key)
y = json.load(open("docs/data/yields.json"))["currencies"]["USD"]
print("USD tenors", y["tenors"], "dates", y["dates"][0], y["dates"][-4:])
for t in y["tenors"]: print(t, y["values"][t][-4:], sum(v is not None for v in y["values"][t]))
