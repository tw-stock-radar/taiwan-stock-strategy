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
for s in stocks:
    t = s.get("tech") or {}
    if t.get("floor_signal"):
        if "floor_bounce" not in s.get("strategies", []):
            errors.append(f"{s['code']} floor_signal without floor_bounce tag")
        if (t.get("vol_ratio20") or 0) < 2:
            errors.append(f"{s['code']} floor_signal but vol_ratio20 < 2")
        floor = t.get("floor98") if t.get("floor_below") == 98 else t.get("floor95")
        if floor is None or not (s["close"] < floor):
            errors.append(f"{s['code']} floor_signal but close not below floor")
    if t.get("floor95") is not None and t.get("floor98") is not None \
            and not (t["floor98"] <= t["floor95"]):
        errors.append(f"{s['code']} floor98 above floor95")
    candles = t.get("candles")
    if candles is not None:
        if not (1 <= len(candles) <= 60):
            errors.append(f"{s['code']} candles length {len(candles)} out of range")
        for c in candles:
            if len(c) != 6:
                errors.append(f"{s['code']} candle not 6 fields: {c}")
                break
            _date, o, h, lo, cl, vol = c
            if not (lo <= min(o, cl) <= max(o, cl) <= h) or vol < 0:
                errors.append(f"{s['code']} candle OHLC invalid: {c}")
                break
v = meta.get("validation")
if v is not None:
    if v.get("stocks") != len(stocks):
        errors.append(f"validation.stocks {v.get('stocks')} != {len(stocks)}")
    if v.get("data_date") != meta.get("data_date"):
        errors.append("validation.data_date != meta.data_date")
    if v.get("status") == "通過" and v.get("problems"):
        errors.append("validation passed but problems non-empty")
    if v.get("status") == "異常" and not v.get("problems"):
        errors.append("validation abnormal but no problems listed")
    if v.get("coverage_ok") != (len(stocks) >= 1900):
        errors.append("validation.coverage_ok inconsistent with stock count")
ms = meta.get("market_status")
if ms is not None and ms.get("is_holiday") and not ms.get("reason"):
    errors.append("market_status holiday without reason")
if not market.get("sectors"):
    errors.append("market.sectors empty")
if not meta.get("sources"):
    errors.append("meta.sources empty")

if errors:
    print("FAIL:", *errors, sep="\n- ")
    sys.exit(1)
print(f"OK data_date={meta['data_date']} stocks={len(stocks)} "
      f"watchlist={[w['code'] for w in watchlist]} strategies={market['strategy_counts']}")
