#!/usr/bin/env python3
"""Validate data/latest.json structure. Run: python3 tests/test_data.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
data = json.loads((ROOT / "data" / "latest.json").read_text(encoding="utf-8"))
watchlist = json.loads((ROOT / "config" / "watchlist.json").read_text(encoding="utf-8"))["watchlist"]

errors = []
meta, market, stocks = data["meta"], data["market"], data["stocks"]
if not meta.get("data_date"):
    errors.append("meta.data_date missing")
if len(stocks) < 500:
    errors.append(f"too few stocks: {len(stocks)}")
codes = {s["code"] for s in stocks}
for w in watchlist:
    if w["code"] not in codes:
        errors.append(f"watchlist {w['code']} missing")
    else:
        s = next(x for x in stocks if x["code"] == w["code"])
        if not s.get("tech"):
            errors.append(f"watchlist {w['code']} has no tech indicators")
        if s["scores"]["total"] is None:
            errors.append(f"watchlist {w['code']} has no total score")
for s in stocks:
    for dim in ("technical", "chips", "revenue", "valuation", "dividend", "total"):
        v = s["scores"].get(dim)
        if v is not None and not (0 <= v <= 100):
            errors.append(f"{s['code']} score {dim} out of range: {v}")
            break
if not market.get("sectors"):
    errors.append("market.sectors empty")
if not meta.get("sources"):
    errors.append("meta.sources empty")

if errors:
    print("FAIL:", *errors, sep="\n- ")
    sys.exit(1)
print(f"OK data_date={meta['data_date']} stocks={len(stocks)} "
      f"watchlist={[w['code'] for w in watchlist]} strategies={market['strategy_counts']}")
