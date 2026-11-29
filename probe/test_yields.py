"""Temporary: run the yields collector twice (first run, then a normal run) and summarise."""
import json, os, sys, time
sys.path.insert(0, "scripts")
import refresh
key = os.environ.get("FRED_API_KEY", "")
for n in (1, 2):
    t = time.time(); print(f"\n######## run {n}"); refresh.fetch_yields(key); print(f"took {time.time()-t:.0f}s")
d = json.load(open("docs/data/yields.json"))
print("size KB", os.path.getsize("docs/data/yields.json") // 1024, "start", d["start"], "errors", d["errors"])
for c, v in d["currencies"].items():
    print(f"\n{c} {v['name']} {v['src']} {v['freq']} dates={len(v['dates'])} {v['dates'][0] if v['dates'] else ''}..{v['dates'][-1] if v['dates'] else ''}")
    for t in v["tenors"]:
        vals = v["values"][t]; ok = [(dd, x) for dd, x in zip(v["dates"], vals) if x is not None]
        print(f"   {t:>4} n={len(ok):5} first={ok[0]} last3={ok[-3:]}")
