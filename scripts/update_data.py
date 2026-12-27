#!/usr/bin/env python3
"""Fetch Taiwan stock post-market data from public sources and build data/latest.json.

Sources (all public, no key required; FINMIND_TOKEN optional):
  - TWSE OpenAPI: daily quotes, PE/PB/yield, monthly revenue, income statement, TAIEX
  - TPEx OpenAPI: OTC daily quotes, PE/PB/yield, institutional trading, monthly revenue
  - TWSE T86 daily institutional report (listed stocks, incl. recent days for streaks)
  - TDCC open data CSV: shareholding distribution (large holders / retail)
  - FinMind API: per-stock price history (technical indicators), quarterly financial
    statements (three-rate trend) and dividend history for the watchlist.

Failure policy: if the core TWSE daily snapshot cannot be fetched or validation
fails, the existing data/latest.json is kept untouched and the exit code is
non-zero. Optional sources degrade gracefully and are reported in meta.notes.
No placeholder/fake data is ever written.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "latest.json"
WATCHLIST_FILE = ROOT / "config" / "watchlist.json"
TAIPEI = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (compatible; taiwan-stock-strategy/1.0)", "Accept": "application/json"}
# twse.com.tw afterTrading tables reject some datacenter IPs without a
# same-site Referer (observed on GitHub runners 2026-12-16: MI_INDEX and
# BWIBBU_d silently failed while the fund/T86 table succeeded).
TWSE_WEB = {"Referer": "https://www.twse.com.tw/zh/trading/historical/mi-index.html"}
FINMIND_TOKEN = os.environ.get("FINMIND_TOKEN", "").strip()
MAX_TECH_STOCKS = int(os.environ.get("MAX_TECH_STOCKS", "150"))
MAX_FIN_STOCKS = int(os.environ.get("MAX_FIN_STOCKS", "70"))

TWSE = "https://openapi.twse.com.tw/v1"
TPEX = "https://www.tpex.org.tw/openapi/v1"
FINMIND = "https://api.finmindtrade.com/api/v4/data"

sources: list[dict] = []
notes: list[str] = []

# Taiwan market holidays (weekday closures). Source: TWSE market holiday
# announcements (e.g. 2026-12-25 Constitution Day closure). LIMITATION: this
# built-in table must be extended as TWSE publishes each year's calendar;
# unlisted/temporary closures (typhoon etc.) are caught after the fact by the
# data_date validation below, which flags a mismatch instead of hiding it.
TW_MARKET_HOLIDAYS = {
    "2026-12-25": "行憲紀念日",
    "2027-01-01": "元旦",
}
HOLIDAY_TABLE_NOTE = ("休市判斷：週末＋內建假日表（來源：證交所休市公告，"
                      "目前涵蓋 2026-12-25 行憲紀念日、2027-01-01 元旦）；"
                      "假日表需依證交所年度公告定期更新，臨時休市（如颱風）"
                      "未涵蓋時會由資料日期核對標示異常。")
MIN_COMPLETE_STOCKS = 1900  # listed + OTC common stocks, full coverage ~1,99x


def market_holiday(d: date) -> str | None:
    """Holiday name if the Taiwan market is closed on d, else None."""
    if d.weekday() >= 5:
        return "週末"
    return TW_MARKET_HOLIDAYS.get(d.isoformat())


def latest_trading_day(d: date) -> date:
    while market_holiday(d):
        d -= timedelta(days=1)
    return d


def expected_data_date(now: datetime) -> str:
    """Most recent trading day whose post-market data should exist by now."""
    today = now.date()
    if market_holiday(today) or now.hour < 14:  # before close: previous day
        return latest_trading_day(today - timedelta(days=1)).isoformat()
    return today.isoformat()


def holiday_action(existing_data_date: str | None, now: datetime) -> str:
    """On a market holiday: 'preserve' when data already covers the latest
    trading day (no refetch, no relabelling old data as fresh), else
    'catch_up' so a missed trading-day update still gets fetched."""
    if existing_data_date and existing_data_date >= expected_data_date(now):
        return "preserve"
    return "catch_up"


def validate_snapshot(data_date: str, codes: set[str], watchlist: list[dict],
                      now: datetime) -> dict:
    """Post-update self-check; anomalies are reported, never papered over."""
    expected = expected_data_date(now)
    missing = [w["code"] for w in watchlist if w["code"] not in codes]
    checks = {
        "data_date": data_date,
        "expected_data_date": expected,
        "data_date_ok": data_date == expected,
        "stocks": len(codes),
        "coverage_ok": len(codes) >= MIN_COMPLETE_STOCKS,
        "watchlist_missing": missing,
        "watchlist_ok": not missing,
    }
    problems = []
    if not checks["data_date_ok"]:
        problems.append(f"資料日期 {data_date} 與最近交易日 {expected} 不符")
    if not checks["coverage_ok"]:
        problems.append(f"檔數 {len(codes)} 低於完整涵蓋門檻 {MIN_COMPLETE_STOCKS}（可能缺上櫃）")
    if missing:
        problems.append(f"自選股缺漏：{', '.join(missing)}")
    checks["status"] = "通過" if not problems else "異常"
    checks["problems"] = problems
    checks["checked_at"] = now.isoformat(timespec="seconds")
    return checks


def log(msg: str) -> None:
    print(f"[update_data] {msg}", flush=True)


def fetch(url: str, timeout: int = 60, retries: int = 3, headers: dict | None = None) -> bytes:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={**UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001 - retry any network error
            last = exc
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def fetch_json(url: str, **kw):
    return json.loads(fetch(url, **kw).decode("utf-8-sig"))


def record_source(name: str, url: str, status: str, rows=None, data_date=None) -> None:
    sources.append({"name": name, "url": url, "status": status, "rows": rows, "date": data_date})


def fnum(value) -> float | None:
    if value is None:
        return None
    s = str(value).strip().replace(",", "").replace("+", "")
    if s in ("", "-", "--", "－", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def roc_date(s: str | None) -> str | None:
    """'1151214' -> '2026-12-14'; '11511' -> '2026-11'."""
    if not s:
        return None
    s = str(s).strip()
    if len(s) == 7 and s.isdigit():
        return f"{int(s[:3]) + 1911:04d}-{s[3:5]}-{s[5:7]}"
    if len(s) == 5 and s.isdigit():
        return f"{int(s[:3]) + 1911:04d}-{s[3:5]}"
    return s


def is_common_stock(code: str) -> bool:
    return bool(re.fullmatch(r"\d{4}", code or "")) and not code.startswith("00")


# ---------------------------------------------------------------- TWSE / TPEx
def load_twse_day() -> tuple[dict[str, dict], str]:
    url = f"{TWSE}/exchangeReport/STOCK_DAY_ALL"
    rows = fetch_json(url)
    stocks: dict[str, dict] = {}
    data_date = None
    for r in rows:
        code = str(r.get("Code", "")).strip()
        if not is_common_stock(code):
            continue
        close, change = fnum(r.get("ClosingPrice")), fnum(r.get("Change"))
        prev = close - change if close is not None and change is not None else None
        data_date = roc_date(r.get("Date")) or data_date
        stocks[code] = {
            "code": code, "name": str(r.get("Name", "")).strip(), "market": "TWSE",
            "industry": None, "close": close, "change": change,
            "change_pct": round(change / prev * 100, 2) if prev else None,
            "open": fnum(r.get("OpeningPrice")), "high": fnum(r.get("HighestPrice")),
            "low": fnum(r.get("LowestPrice")), "volume": fnum(r.get("TradeVolume")),
            "value": fnum(r.get("TradeValue")),
            "pe": None, "pb": None, "dividend_yield": None,
            "revenue": None, "financial": None, "institutional": None,
            "holders": None, "tech": None, "dividend_history": None,
        }
    record_source("TWSE OpenAPI 上市個股日成交", url, "成功", len(stocks), data_date)
    # OpenAPI rolls to the new trading day late (often not until the next
    # morning), so a 17:30/20:30 run can silently rebuild yesterday's data.
    # The rwd post-market tables carry the same day's close that evening;
    # use them whenever they are newer than the OpenAPI snapshot.
    newer = load_twse_rwd_day(data_date)
    if newer:
        return newer
    return stocks, data_date


# TAIEX from the MI_INDEX fallback, when it was used: (value, change, date)
rwd_taiex: tuple[float | None, float | None, str | None] | None = None


def load_twse_rwd_day(openapi_date: str | None) -> tuple[dict[str, dict], str] | None:
    """Newest MI_INDEX daily-close table strictly newer than openapi_date."""
    global rwd_taiex
    today = datetime.now(TAIPEI).date()
    for back in range(0, 5):
        day = today - timedelta(days=back)
        if day.weekday() >= 5:
            continue
        iso = day.isoformat()
        if openapi_date and iso <= openapi_date:
            return None
        urls = [
            "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
            f"?response=json&date={day:%Y%m%d}&type=ALLBUT0999",
            "https://www.twse.com.tw/exchangeReport/MI_INDEX"
            f"?response=json&date={day:%Y%m%d}&type=ALLBUT0999",
        ]
        payload = None
        for url in urls:
            try:
                payload = fetch_json(url, timeout=60, retries=3, headers=TWSE_WEB)
                break
            except Exception as exc:  # noqa: BLE001 - try the legacy path next
                log(f"MI_INDEX fallback {iso} via {url.split('/')[3]} failed: {exc}")
        if payload is None:
            # Never fail silently: a stale OpenAPI date must be explainable
            # from the published sources list.
            record_source("TWSE 盤後統計表 MI_INDEX（OpenAPI 未換日備援）",
                          urls[0], f"失敗（{iso} 兩條路徑皆無法取得）", None, iso)
            notes.append(f"盤後統計表 {iso} 取得失敗，上市行情暫用 OpenAPI {openapi_date}。")
            continue
        if payload.get("stat") != "OK" or payload.get("date") != f"{day:%Y%m%d}":
            continue
        table = next((t for t in payload.get("tables", [])
                      if "每日收盤行情" in (t.get("title") or "")), None)
        if not table or len(table.get("data", [])) < 500:
            continue
        stocks: dict[str, dict] = {}
        for r in table["data"]:
            code = str(r[0]).strip()
            if not is_common_stock(code):
                continue
            close = fnum(r[8])
            sign = -1 if "-" in str(r[9]) else 1
            diff = fnum(r[10])
            change = sign * diff if diff is not None else None
            prev = close - change if close is not None and change is not None else None
            stocks[code] = {
                "code": code, "name": str(r[1]).strip(), "market": "TWSE",
                "industry": None, "close": close, "change": change,
                "change_pct": round(change / prev * 100, 2) if prev else None,
                "open": fnum(r[5]), "high": fnum(r[6]), "low": fnum(r[7]),
                "volume": fnum(r[2]), "value": fnum(r[4]),
                "pe": fnum(r[15]) or None, "pb": None, "dividend_yield": None,
                "revenue": None, "financial": None, "institutional": None,
                "holders": None, "tech": None, "dividend_history": None,
            }
        if len(stocks) < 500:
            continue
        for t in payload.get("tables", []):
            for r in t.get("data", []):
                if r and r[0] == "發行量加權股價指數":
                    sign = -1 if "-" in str(r[2]) else 1
                    pts = fnum(r[3])
                    rwd_taiex = (fnum(r[1]), sign * pts if pts is not None else None, iso)
        record_source("TWSE 盤後統計表 MI_INDEX（OpenAPI 未換日備援）",
                      url, "成功", len(stocks), iso)
        notes.append(f"TWSE OpenAPI 尚停在 {openapi_date}，上市行情改用盤後統計表 {iso}。")
        return stocks, iso
    return None


def load_tpex_day(stocks: dict[str, dict]) -> str | None:
    url = f"{TPEX}/tpex_mainboard_daily_close_quotes"
    try:
        rows = fetch_json(url, timeout=60, retries=2)
    except Exception as exc:  # noqa: BLE001
        record_source("TPEx OpenAPI 上櫃股票行情", url, f"失敗（{exc}）")
        notes.append("TPEx 上櫃行情取得失敗，本次僅含上市股票。")
        return None
    data_date, added = None, 0
    for r in rows:
        code = str(r.get("SecuritiesCompanyCode", "")).strip()
        if not is_common_stock(code) or code in stocks:
            continue
        close, change = fnum(r.get("Close")), fnum(r.get("Change"))
        prev = close - change if close is not None and change is not None else None
        data_date = roc_date(r.get("Date")) or data_date
        stocks[code] = {
            "code": code, "name": str(r.get("CompanyName", "")).strip(), "market": "TPEx",
            "industry": None, "close": close, "change": change,
            "change_pct": round(change / prev * 100, 2) if prev else None,
            "open": fnum(r.get("Open")), "high": fnum(r.get("High")), "low": fnum(r.get("Low")),
            "volume": fnum(r.get("TradingShares")), "value": fnum(r.get("TransactionAmount")),
            "pe": None, "pb": None, "dividend_yield": None,
            "revenue": None, "financial": None, "institutional": None,
            "holders": None, "tech": None, "dividend_history": None,
        }
        added += 1
    record_source("TPEx OpenAPI 上櫃股票行情", url, "成功", added, data_date)
    return data_date


def load_valuation(stocks: dict[str, dict], data_date: str | None = None) -> None:
    # Dated rwd table first so valuation matches data_date even when the
    # OpenAPI snapshot still lags a day; OpenAPI remains the fallback.
    if data_date:
        url = ("https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d"
               f"?response=json&date={data_date.replace('-', '')}&selectType=ALL")
        try:
            payload = fetch_json(url, timeout=60, retries=3, headers=TWSE_WEB)
            rows = payload.get("data", []) if payload.get("stat") == "OK" else []
            n = 0
            for r in rows:
                s = stocks.get(str(r[0]).strip())
                if s and s["market"] == "TWSE":
                    s["dividend_yield"] = fnum(r[3])
                    s["pe"] = fnum(r[5]) or s["pe"]
                    s["pb"] = fnum(r[6])
                    n += 1
            if n >= 500:
                record_source("TWSE 盤後統計表 BWIBBU_d 本益比/殖利率/股價淨值比",
                              url, "成功", n, data_date)
                return _load_tpex_valuation(stocks)
        except Exception:  # noqa: BLE001 - fall through to OpenAPI
            pass
    url = f"{TWSE}/exchangeReport/BWIBBU_ALL"
    try:
        rows = fetch_json(url)
        n = 0
        for r in rows:
            s = stocks.get(str(r.get("Code", "")).strip())
            if s:
                s["pe"], s["pb"], s["dividend_yield"] = fnum(r.get("PEratio")), fnum(r.get("PBratio")), fnum(r.get("DividendYield"))
                n += 1
        record_source("TWSE OpenAPI 本益比/殖利率/股價淨值比", url, "成功", n)
    except Exception as exc:  # noqa: BLE001
        record_source("TWSE OpenAPI 本益比/殖利率/股價淨值比", url, f"失敗（{exc}）")
        notes.append("上市估值資料取得失敗，相關欄位標示未取得。")
    _load_tpex_valuation(stocks)


def _load_tpex_valuation(stocks: dict[str, dict]) -> None:
    url = f"{TPEX}/tpex_mainboard_peratio_analysis"
    try:
        rows = fetch_json(url, timeout=45, retries=2)
        n = 0
        for r in rows:
            s = stocks.get(str(r.get("SecuritiesCompanyCode", "")).strip())
            if s and s["market"] == "TPEx":
                s["pe"] = fnum(r.get("PriceEarningRatio"))
                s["pb"] = fnum(r.get("PriceBookRatio"))
                s["dividend_yield"] = fnum(r.get("YieldRatio"))
                n += 1
        record_source("TPEx OpenAPI 本益比/殖利率/股價淨值比", url, "成功", n)
    except Exception as exc:  # noqa: BLE001
        record_source("TPEx OpenAPI 本益比/殖利率/股價淨值比", url, f"失敗（{exc}）")
        notes.append("上櫃估值資料取得失敗，相關欄位標示未取得。")


def load_revenue(stocks: dict[str, dict]) -> None:
    for name, url in [
        ("TWSE OpenAPI 上市公司每月營業收入", f"{TWSE}/opendata/t187ap05_L"),
        ("TPEx OpenAPI 上櫃公司每月營業收入", f"{TPEX}/mopsfin_t187ap05_O"),
    ]:
        try:
            rows = fetch_json(url, timeout=90)
            n, month = 0, None
            for r in rows:
                s = stocks.get(str(r.get("公司代號", "")).strip())
                if not s:
                    continue
                month = roc_date(r.get("資料年月"))
                s["industry"] = str(r.get("產業別", "")).strip() or s["industry"]
                s["revenue"] = {
                    "month": month,
                    "yoy": fnum(r.get("營業收入-去年同月增減(%)")),
                    "mom": fnum(r.get("營業收入-上月比較增減(%)")),
                    "cum_yoy": fnum(r.get("累計營業收入-前期比較增減(%)")),
                }
                n += 1
            record_source(name, url, "成功", n, month)
        except Exception as exc:  # noqa: BLE001
            record_source(name, url, f"失敗（{exc}）")
            notes.append(f"{name}取得失敗，相關個股營收標示未取得。")


def load_income_twse(stocks: dict[str, dict]) -> None:
    url = f"{TWSE}/opendata/t187ap06_L_ci"
    try:
        rows = fetch_json(url, timeout=90)
        n = 0
        for r in rows:
            s = stocks.get(str(r.get("公司代號", "")).strip())
            if not s:
                continue
            rev = fnum(r.get("營業收入"))
            if not rev:
                continue
            gross = fnum(r.get("營業毛利（毛損）淨額")) or fnum(r.get("營業毛利（毛損）"))
            op = fnum(r.get("營業利益（損失）"))
            net = fnum(r.get("本期淨利（淨損）"))
            year = int(r["年度"]) + 1911 if str(r.get("年度", "")).isdigit() else r.get("年度")
            s["financial"] = {
                "period": f"{year} Q{r.get('季別')}（年初累計）",
                "gross_margin": round(gross / rev * 100, 2) if gross is not None else None,
                "op_margin": round(op / rev * 100, 2) if op is not None else None,
                "net_margin": round(net / rev * 100, 2) if net is not None else None,
                "eps": fnum(r.get("基本每股盈餘（元）")),
                "source": "TWSE OpenAPI 綜合損益表（一般業）",
            }
            n += 1
        record_source("TWSE OpenAPI 綜合損益表（一般業）", url, "成功", n)
        notes.append("上市財報三率為年初累計期間計算；金融、證券、保險等特殊業別不在一般業檔內，標示未取得。")
    except Exception as exc:  # noqa: BLE001
        record_source("TWSE OpenAPI 綜合損益表（一般業）", url, f"失敗（{exc}）")
        notes.append("上市綜合損益表取得失敗，財報三率標示未取得。")


def load_taiex() -> tuple[float | None, float | None, str | None]:
    if rwd_taiex and rwd_taiex[0] is not None:
        record_source("TWSE 盤後統計表 MI_INDEX 加權指數",
                      "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX",
                      "成功", 1, rwd_taiex[2])
        return rwd_taiex
    url = f"{TWSE}/exchangeReport/FMTQIK"
    try:
        rows = fetch_json(url)
        last = rows[-1]
        record_source("TWSE OpenAPI 加權指數日成交", url, "成功", len(rows), roc_date(last.get("Date")))
        return fnum(last.get("TAIEX")), fnum(last.get("Change")), roc_date(last.get("Date"))
    except Exception as exc:  # noqa: BLE001
        record_source("TWSE OpenAPI 加權指數日成交", url, f"失敗（{exc}）")
        notes.append("加權指數取得失敗，總覽標示未取得。")
        return None, None, None


# ------------------------------------------------------------- institutional
def load_t86(stocks: dict[str, dict], data_date: str) -> None:
    """TWSE T86 institutional report; walk back to collect recent trading days."""
    base = "https://www.twse.com.tw/rwd/zh/fund/T86"
    days: list[tuple[str, dict[str, tuple]]] = []
    cursor = date.fromisoformat(data_date)
    attempts = 0
    while len(days) < 6 and attempts < 14:
        attempts += 1
        url = f"{base}?date={cursor:%Y%m%d}&selectType=ALLBUT0999&response=json"
        try:
            payload = fetch_json(url, timeout=45, retries=2)
        except Exception:  # noqa: BLE001
            payload = {}
        if payload.get("stat") == "OK" and payload.get("data"):
            day: dict[str, tuple] = {}
            for row in payload["data"]:
                code = str(row[0]).strip()
                # fields: 4 foreign net, 10 trust net, 11 dealer net, 18 total net
                day[code] = (fnum(row[4]), fnum(row[10]), fnum(row[11]), fnum(row[18]))
            days.append((cursor.isoformat(), day))
        cursor -= timedelta(days=1)
    if not days:
        record_source("TWSE 三大法人買賣超日報 T86", base, "失敗（無可用交易日資料）")
        notes.append("上市三大法人資料取得失敗，籌碼欄位標示未取得。")
        return
    latest_date, latest = days[0]
    n = 0
    for code, (foreign, trust, dealer, total) in latest.items():
        s = stocks.get(code)
        if not s or s["market"] != "TWSE":
            continue
        streak = 0
        for _, day in days:
            val = day.get(code, (None, None))[1]
            if val is not None and val > 0:
                streak += 1
            else:
                break
        s["institutional"] = {
            "date": latest_date, "foreign": foreign, "trust": trust,
            "dealer": dealer, "total": total, "trust_streak": streak,
        }
        n += 1
    record_source("TWSE 三大法人買賣超日報 T86", base, "成功", n, latest_date)
    notes.append(f"上市投信連買天數以最近 {len(days)} 個交易日 T86 計算（上限 {len(days)} 日）。")


def load_tpex_institutional(stocks: dict[str, dict]) -> None:
    url = f"{TPEX}/tpex_3insti_daily_trading"
    try:
        rows = fetch_json(url, timeout=45, retries=2)
    except Exception as exc:  # noqa: BLE001
        record_source("TPEx OpenAPI 上櫃三大法人", url, f"失敗（{exc}）")
        notes.append("上櫃三大法人資料取得失敗，相關籌碼欄位標示未取得。")
        return

    def pick(row: dict, *keys):
        for k in keys:
            if k in row:
                return fnum(row[k])
        # fall back to substring match (TPEx field spacing is inconsistent)
        for k, v in row.items():
            if all(part in k for part in keys[0].split("|")):
                return fnum(v)
        return None

    n, data_date = 0, None
    for r in rows:
        code = str(r.get("SecuritiesCompanyCode", "")).strip()
        s = stocks.get(code)
        if not s or s["market"] != "TPEx":
            continue
        data_date = roc_date(r.get("Date")) or data_date
        foreign = pick(r, "ForeignInvestorsIncludeMainlandAreaInvestors-Difference",
                       "Foreign|Difference")
        trust = pick(r, "SecuritiesInvestmentTrustCompanies-Difference", "Trust|Difference")
        dealer = pick(r, "Dealers-Difference", "Dealer|Difference")
        total = pick(r, "TotalDifference", "Total|Difference")
        if total is None and None not in (foreign, trust, dealer):
            total = foreign + trust + dealer
        s["institutional"] = {
            "date": data_date, "foreign": foreign, "trust": trust,
            "dealer": dealer, "total": total, "trust_streak": None,
        }
        n += 1
    record_source("TPEx OpenAPI 上櫃三大法人", url, "成功", n, data_date)
    notes.append("上櫃法人僅取得最新一日，投信連買天數標示未取得（投信認養標籤僅涵蓋上市）。")


# --------------------------------------------------------------------- TDCC
def load_tdcc(stocks: dict[str, dict]) -> None:
    url = "https://smart.tdcc.com.tw/opendata/getOD.ashx?id=1-5"
    try:
        raw = fetch(url, timeout=90).decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(raw))
        holders: dict[str, dict] = {}
        data_date = None
        for r in reader:
            code = str(r.get("證券代號", "")).strip()
            if code not in stocks:
                continue
            level = str(r.get("持股分級", "")).strip()
            d = str(r.get("資料日期", "")).strip()
            if len(d) == 8:
                data_date = f"{d[:4]}-{d[4:6]}-{d[6:]}"
            entry = holders.setdefault(code, {"date": data_date, "large_pct": None,
                                              "retail_pct": None, "large_holders": None})
            entry["date"] = data_date
            if level == "15":  # 1,000,001 shares and above (千張大戶)
                entry["large_pct"] = fnum(r.get("占集保庫存數比例%"))
                entry["large_holders"] = fnum(r.get("人數"))
            elif level == "1":  # 1-999 shares (散戶)
                entry["retail_pct"] = fnum(r.get("占集保庫存數比例%"))
        for code, entry in holders.items():
            stocks[code]["holders"] = entry
        record_source("TDCC 集保戶股權分散表（開放資料）", url, "成功", len(holders), data_date)
    except Exception as exc:  # noqa: BLE001
        record_source("TDCC 集保戶股權分散表（開放資料）", url, f"失敗（{exc}）")
        notes.append("集保持股分散資料取得失敗，大戶/散戶欄位標示未取得。")


# ------------------------------------------------------------------- FinMind
def finmind(dataset: str, code: str, start: str) -> list[dict]:
    params = urllib.parse.urlencode({"dataset": dataset, "data_id": code, "start_date": start})
    headers = {"Authorization": f"Bearer {FINMIND_TOKEN}"} if FINMIND_TOKEN else {}
    payload = fetch_json(f"{FINMIND}?{params}", timeout=45, retries=2, headers=headers)
    if payload.get("status") != 200:
        raise RuntimeError(payload.get("msg", "FinMind error"))
    return payload.get("data", [])


def ema(values: list[float], period: int) -> list[float]:
    k = 2 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def _percentile(sorted_values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile of an ascending list."""
    if not sorted_values:
        return None
    rank = max(1, -(-len(sorted_values) * pct // 100))  # ceil
    return sorted_values[min(int(rank), len(sorted_values)) - 1]


def floor_ceiling(closes: list[float], vols: list[float], ma20: float | None) -> dict:
    """地板抄底搶短 (floor-bounce) levels from the user's strategy spec.

    Bias = (close - 20MA) / 20MA. Thresholds are the 95th / 98th percentile
    of the stock's own historical bias, computed separately for positive
    and negative bias. Only days strictly before today feed the thresholds,
    so today's move cannot widen its own floor (no look-ahead).
    floor = 20MA * (1 - neg_threshold), ceiling = 20MA * (1 + pos_threshold).
    Candidate: close below the floor and volume >= 2x the prior 20-day mean.
    """
    out = {
        "floor95": None, "floor98": None, "ceiling95": None, "ceiling98": None,
        "neg_bias95": None, "neg_bias98": None,
        "pos_bias95": None, "pos_bias98": None,
        "bias_percentile": None, "vol_ratio20": None,
        "floor_signal": None, "floor_below": None,
    }
    if len(vols) >= 21 and sum(vols[-21:-1]) > 0:
        out["vol_ratio20"] = round(vols[-1] / (sum(vols[-21:-1]) / 20), 2)
    if not ma20 or len(closes) < 60:
        return out
    biases = []
    for i in range(19, len(closes) - 1):  # exclude today
        window_ma = sum(closes[i - 19:i + 1]) / 20
        if window_ma > 0:
            biases.append((closes[i] / window_ma - 1) * 100)
    pos = sorted(b for b in biases if b > 0)
    neg = sorted(-b for b in biases if b < 0)
    if len(pos) < 20 or len(neg) < 20:
        return out
    for pct in (95, 98):
        pos_thr, neg_thr = _percentile(pos, pct), _percentile(neg, pct)
        out[f"pos_bias{pct}"] = round(pos_thr, 2)
        out[f"neg_bias{pct}"] = round(neg_thr, 2)
        out[f"ceiling{pct}"] = round(ma20 * (1 + pos_thr / 100), 2)
        out[f"floor{pct}"] = round(ma20 * (1 - neg_thr / 100), 2)
    today_bias = abs((closes[-1] / ma20 - 1) * 100)
    all_abs = sorted(abs(b) for b in biases)
    out["bias_percentile"] = round(
        sum(1 for b in all_abs if b <= today_bias) / len(all_abs) * 100, 1)
    close = closes[-1]
    if close < out["floor98"]:
        out["floor_below"] = 98
    elif close < out["floor95"]:
        out["floor_below"] = 95
    if out["floor_below"] and (out["vol_ratio20"] or 0) >= 2:
        out["floor_signal"] = f"跌破地板{out['floor_below']}%+爆量2倍"
    return out


def compute_tech(rows: list[dict]) -> dict | None:
    rows = [r for r in rows if r.get("close") is not None]
    if len(rows) < 25:
        return None
    closes = [float(r["close"]) for r in rows]
    highs = [float(r.get("max") or r["close"]) for r in rows]
    lows = [float(r.get("min") or r["close"]) for r in rows]
    vols = [float(r.get("Trading_Volume") or 0) for r in rows]

    def ma(n):
        return round(sum(closes[-n:]) / n, 2) if len(closes) >= n else None

    ma5, ma10, ma20, ma60 = ma(5), ma(10), ma(20), ma(60)
    vol_ratio = None
    if len(vols) >= 6 and sum(vols[-6:-1]) > 0:
        vol_ratio = round(vols[-1] / (sum(vols[-6:-1]) / 5), 2)
    # KD (9,3,3)
    k_val = d_val = 50.0
    for i in range(len(closes)):
        lo, hi = min(lows[max(0, i - 8):i + 1]), max(highs[max(0, i - 8):i + 1])
        rsv = (closes[i] - lo) / (hi - lo) * 100 if hi > lo else 50.0
        k_val = k_val * 2 / 3 + rsv / 3
        d_val = d_val * 2 / 3 + k_val / 3
    # MACD (12,26,9)
    ema12, ema26 = ema(closes, 12), ema(closes, 26)
    dif = [a - b for a, b in zip(ema12, ema26)]
    dea = ema(dif, 9)
    return {
        "ma5": ma5, "ma10": ma10, "ma20": ma20, "ma60": ma60,
        "vol_ratio": vol_ratio,
        "k": round(k_val, 1), "d": round(d_val, 1),
        "macd": round(dif[-1], 3), "macd_signal": round(dea[-1], 3),
        "macd_hist": round((dif[-1] - dea[-1]) * 2, 3),
        "bias20": round((closes[-1] / ma20 - 1) * 100, 2) if ma20 else None,
        "support": round(min(lows[-20:]), 2),
        "resistance": round(max(highs[-20:]), 2),
        "prev_high20": round(max(highs[-21:-1]), 2) if len(highs) >= 21 else None,
        "bars": len(closes),
        "last_date": rows[-1].get("date"),
        # Last 60 sessions for the detail K-line chart:
        # [date, open, high, low, close, volume]
        "candles": [
            [r.get("date"),
             round(float(r.get("open") or r["close"]), 2),
             round(float(r.get("max") or r["close"]), 2),
             round(float(r.get("min") or r["close"]), 2),
             round(float(r["close"]), 2),
             int(float(r.get("Trading_Volume") or 0))]
            for r in rows[-60:]
        ],
        **floor_ceiling(closes, vols, ma20),
    }


def load_finmind_tech(stocks: dict[str, dict], watchlist: list[dict], data_date: str) -> int:
    ranked = sorted(stocks.values(), key=lambda s: s["value"] or 0, reverse=True)
    codes = [s["code"] for s in ranked[:MAX_TECH_STOCKS]]
    for w in watchlist:
        if w["code"] in stocks and w["code"] not in codes:
            codes.append(w["code"])
    start = (date.fromisoformat(data_date) - timedelta(days=210)).isoformat()

    def job(code):
        try:
            return code, compute_tech(finmind("TaiwanStockPrice", code, start)), None
        except Exception as exc:  # noqa: BLE001
            return code, None, str(exc)

    ok = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for code, tech, err in pool.map(job, codes):
            if tech:
                stocks[code]["tech"] = tech
                ok += 1
            elif err:
                log(f"FinMind price {code} failed: {err}")
    record_source("FinMind TaiwanStockPrice（歷史價格）", "https://finmindtrade.com/",
                  "成功" if ok else "失敗", ok, data_date)
    notes.append(
        f"技術指標（均線/KD/MACD/量比/支撐壓力）涵蓋成交金額前 {MAX_TECH_STOCKS} 名與自選股共 {ok} 檔，"
        "其餘個股標示未取得。FinMind 無 token 額度有限，設定 FINMIND_TOKEN 可提高上限。")
    notes.append(
        "地板抄底：以個股歷史股價偏離月線（20MA）的 95%/98% 百分位門檻計算地板/天花板價"
        "（門檻僅用當日之前歷史，避免前視偏差），收盤跌破地板且成交量達前 20 日均量 2 倍者標記；"
        f"僅涵蓋技術指標範圍共 {ok} 檔，涵蓋外標示未取得，不以假資料補齊。")
    return ok


def load_finmind_financials(stocks: dict[str, dict], watchlist: list[dict]) -> dict[str, bool]:
    """Three-rate trend from single-quarter statements; returns code -> bool."""
    candidates = [s for s in stocks.values()
                  if s["revenue"] and (s["revenue"]["yoy"] or 0) > 0
                  and s["financial"] and (s["financial"]["op_margin"] or 0) > 0]
    candidates.sort(key=lambda s: s["value"] or 0, reverse=True)
    codes = [s["code"] for s in candidates[:MAX_FIN_STOCKS]]
    for w in watchlist:
        if w["code"] in stocks and w["code"] not in codes:
            codes.append(w["code"])
    start = (date.today() - timedelta(days=550)).isoformat()

    def job(code):
        try:
            rows = finmind("TaiwanStockFinancialStatements", code, start)
        except Exception as exc:  # noqa: BLE001
            log(f"FinMind financials {code} failed: {exc}")
            return code, None
        quarters: dict[str, dict[str, float]] = {}
        for r in rows:
            quarters.setdefault(r["date"], {})[r["type"]] = float(r["value"])
        dates = sorted(quarters)
        margins = []
        for d in dates:
            q = quarters[d]
            rev = q.get("Revenue")
            if not rev:
                continue
            gross = q.get("GrossProfit")
            op = q.get("OperatingIncome")
            net = q.get("IncomeAfterTaxes") or q.get("IncomeFromContinuingOperations")
            margins.append((d,
                            gross / rev * 100 if gross is not None else None,
                            op / rev * 100 if op is not None else None,
                            net / rev * 100 if net is not None else None))
        if len(margins) < 2:
            return code, None
        (_, g0, o0, n0), (_, g1, o1, n1) = margins[-2], margins[-1]
        if None in (g0, o0, n0, g1, o1, n1):
            return code, None
        return code, bool(g1 > g0 and o1 > o0 and n1 > n0 and o1 > 0)

    result: dict[str, bool] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for code, flag in pool.map(job, codes):
            if flag is not None:
                result[code] = flag
    record_source("FinMind TaiwanStockFinancialStatements（單季三率）",
                  "https://finmindtrade.com/", "成功" if result else "失敗", len(result))
    notes.append(
        f"三率三升以 FinMind 單季財報比較最近兩季，涵蓋營收年增且營業利益率為正的候選股前 {MAX_FIN_STOCKS} 名與自選股，"
        f"實際取得 {len(result)} 檔；未涵蓋者不標記此策略。")
    return result


def load_finmind_dividends(stocks: dict[str, dict], watchlist: list[dict]) -> None:
    start = (date.today() - timedelta(days=365 * 6)).isoformat()
    n = 0
    for w in watchlist:
        code = w["code"]
        if code not in stocks:
            continue
        try:
            rows = finmind("TaiwanStockDividend", code, start)
        except Exception as exc:  # noqa: BLE001
            log(f"FinMind dividend {code} failed: {exc}")
            continue
        by_year: dict[str, dict] = {}
        for r in rows:
            year = str(r.get("year", "")).strip()
            if not year:
                continue
            entry = by_year.setdefault(year, {"year": year, "cash": 0.0, "stock": 0.0})
            entry["cash"] += float(r.get("CashEarningsDistribution") or 0) + float(r.get("CashStatutorySurplus") or 0)
            entry["stock"] += float(r.get("StockEarningsDistribution") or 0) + float(r.get("StockStatutorySurplus") or 0)
        history = [by_year[y] for y in sorted(by_year)][-6:]
        for h in history:
            h["cash"], h["stock"] = round(h["cash"], 2), round(h["stock"], 2)
        stocks[code]["dividend_history"] = history
        n += 1
    record_source("FinMind TaiwanStockDividend（自選股歷年股利）",
                  "https://finmindtrade.com/", "成功" if n else "失敗", n)


# ------------------------------------------------------------------- scoring
def clamp(v: float) -> float:
    return round(max(0.0, min(100.0, v)), 1)


def score_stock(s: dict) -> dict:
    t, inst, rev = s["tech"], s["institutional"], s["revenue"]
    technical = None
    if t:
        pts = 30.0
        if t["ma20"] and s["close"] > t["ma20"]:
            pts += 20
        if t["ma60"] and s["close"] > t["ma60"]:
            pts += 15
        if t["ma5"] and t["ma10"] and t["ma20"] and t["ma5"] > t["ma10"] > t["ma20"]:
            pts += 15
        if t["k"] is not None and t["d"] is not None and t["k"] > t["d"]:
            pts += 10
        if t["macd_hist"] is not None and t["macd_hist"] > 0:
            pts += 10
        if t["bias20"] is not None and t["bias20"] > 15:
            pts -= 15  # overheated
        technical = clamp(pts)
    chips = None
    if inst:
        pts = 40.0
        for key, weight in (("foreign", 20), ("trust", 20), ("dealer", 5)):
            v = inst.get(key)
            if v is not None:
                pts += weight if v > 0 else (-weight * 0.7 if v < 0 else 0)
        if (inst.get("trust_streak") or 0) >= 3:
            pts += 10
        chips = clamp(pts)
    if s["holders"] and s["holders"]["large_pct"] is not None:
        base = chips if chips is not None else 50.0
        chips = clamp(base * 0.8 + s["holders"]["large_pct"] * 0.2)
    revenue = None
    if rev and rev["yoy"] is not None:
        revenue = clamp(50 + rev["yoy"] * 0.8 + (rev["cum_yoy"] or 0) * 0.3)
    valuation = None
    if s["pe"] is not None and s["pe"] > 0:
        valuation = clamp(110 - s["pe"] * 3)
        if s["pb"] is not None:
            valuation = clamp(valuation * 0.7 + clamp(90 - s["pb"] * 20) * 0.3)
    dividend = None
    if s["dividend_yield"] is not None:
        dividend = clamp(s["dividend_yield"] * 14)
    parts = [v for v in (technical, chips, revenue, valuation, dividend) if v is not None]
    return {
        "technical": technical, "chips": chips, "revenue": revenue,
        "valuation": valuation, "dividend": dividend,
        "total": round(sum(parts) / len(parts), 1) if parts else None,
    }


def tag_strategies(s: dict, three_rates: dict[str, bool]) -> list[str]:
    tags = []
    t, inst, rev, fin = s["tech"], s["institutional"], s["revenue"], s["financial"]
    if (t and t["ma5"] and t["ma10"] and t["ma20"] and s["close"] > t["ma20"]
            and t["ma5"] > t["ma10"] > t["ma20"]
            and t["k"] is not None and t["d"] is not None and t["k"] > t["d"]):
        tags.append("laowang")
    if (t and t["vol_ratio"] is not None and t["vol_ratio"] >= 1.5
            and t["prev_high20"] is not None and s["close"] > t["prev_high20"]
            and (s["change_pct"] or 0) > 0):
        tags.append("breakout")
    if inst and (inst.get("trust_streak") or 0) >= 3:
        tags.append("trust_adopt")
    if inst and (inst.get("foreign") or 0) > 0 and (inst.get("trust") or 0) > 0:
        tags.append("foreign_trust")
    if (three_rates.get(s["code"]) and rev and (rev["yoy"] or 0) > 0
            and fin and (fin["op_margin"] or 0) > 0):
        tags.append("three_rates")
    if (s["dividend_yield"] is not None and s["dividend_yield"] >= 4
            and s["pe"] is not None and 0 < s["pe"] <= 15
            and s["pb"] is not None and s["pb"] <= 1.5):
        tags.append("low_base_yield")
    if t and t.get("floor_signal"):
        tags.append("floor_bounce")
    return tags


# ----------------------------------------------------------------------- main
def main() -> int:
    watchlist = json.loads(WATCHLIST_FILE.read_text(encoding="utf-8"))["watchlist"]
    now = datetime.now(TAIPEI)
    holiday = market_holiday(now.date())
    if holiday:
        # Market closed. If existing data already covers the latest trading
        # day, never refetch/overwrite it (only stamp meta). But if a
        # trading-day update was missed and data lags the latest trading
        # day, fall through and catch up by fetching that day's data.
        existing_date = None
        if OUT.exists():
            try:
                existing_date = json.loads(
                    OUT.read_text(encoding="utf-8")).get("meta", {}).get("data_date")
            except Exception as exc:  # noqa: BLE001
                log(f"ERROR 休市日讀取既有資料失敗，保持原檔不動：{exc}")
                return 2
        if holiday_action(existing_date, now) == "catch_up":
            log(f"休市（{holiday}）但資料 {existing_date} 落後最近交易日 "
                f"{expected_data_date(now)}，補抓最近交易日資料。")
        else:
            payload = json.loads(OUT.read_text(encoding="utf-8"))
            meta = payload.setdefault("meta", {})
            meta["market_status"] = {
                "is_holiday": True, "date": now.date().isoformat(),
                "reason": holiday, "checked_at": now.isoformat(timespec="seconds"),
                "note": HOLIDAY_TABLE_NOTE,
            }
            codes = {s["code"] for s in payload.get("stocks", [])}
            meta["validation"] = validate_snapshot(
                meta.get("data_date", ""), codes, watchlist, now)
            tmp = OUT.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False,
                                      separators=(",", ":")), encoding="utf-8")
            tmp.replace(OUT)
            log(f"休市（{holiday}）：保留 {meta.get('data_date')} 資料，"
                f"核對={meta['validation']['status']} {meta['validation']['problems']}")
            return 0
    try:
        stocks, data_date = load_twse_day()
    except Exception as exc:  # noqa: BLE001
        log(f"ERROR core TWSE snapshot failed, keeping existing data: {exc}")
        return 2
    if not data_date or len(stocks) < 500:
        log(f"ERROR core TWSE snapshot invalid (date={data_date}, rows={len(stocks)}), keeping existing data")
        return 2

    load_tpex_day(stocks)
    load_valuation(stocks, data_date)
    load_revenue(stocks)
    load_income_twse(stocks)
    taiex, taiex_change, _ = load_taiex()
    load_t86(stocks, data_date)
    load_tpex_institutional(stocks)
    load_tdcc(stocks)
    tech_ok = load_finmind_tech(stocks, watchlist, data_date)
    three_rates = load_finmind_financials(stocks, watchlist)
    load_finmind_dividends(stocks, watchlist)

    notes.extend([
        "分點主力集中度、景氣燈號、台指期夜盤、融資維持率、台積電 ADR 溢價：未串接免費公開來源，頁面不顯示假資料。",
        "公開版為唯讀；自選股由 config/watchlist.json 維護，任何人都能在公開 repo 看到清單與資料。",
    ])

    missing_watch = [w["code"] for w in watchlist if w["code"] not in stocks]
    if missing_watch:
        log(f"ERROR watchlist codes missing from snapshot: {missing_watch}, keeping existing data")
        return 2

    stock_list = sorted(stocks.values(), key=lambda s: s["code"])
    for s in stock_list:
        s["strategies"] = tag_strategies(s, three_rates)
        s["scores"] = score_stock(s)
        for key in ("close", "change", "open", "high", "low", "pe", "pb", "dividend_yield"):
            if s[key] is not None:
                s[key] = round(s[key], 2)

    breadth = {"up": 0, "down": 0, "flat": 0}
    for s in stock_list:
        if (s["change_pct"] or 0) > 0:
            breadth["up"] += 1
        elif (s["change_pct"] or 0) < 0:
            breadth["down"] += 1
        else:
            breadth["flat"] += 1
    total_value = sum(s["value"] or 0 for s in stock_list)
    sector_map: dict[str, dict] = {}
    for s in stock_list:
        ind = s["industry"] or "未分類"
        entry = sector_map.setdefault(ind, {"industry": ind, "value": 0.0, "changes": []})
        entry["value"] += s["value"] or 0
        if s["change_pct"] is not None:
            entry["changes"].append(s["change_pct"])
    sectors = [{
        "industry": e["industry"],
        "value_share": round(e["value"] / total_value * 100, 2) if total_value else 0,
        "avg_change_pct": round(sum(e["changes"]) / len(e["changes"]), 2) if e["changes"] else None,
    } for e in sector_map.values()]
    sectors.sort(key=lambda e: e["value_share"], reverse=True)

    strategy_counts: dict[str, int] = {}
    for s in stock_list:
        for tag in s["strategies"]:
            strategy_counts[tag] = strategy_counts.get(tag, 0) + 1

    validation = validate_snapshot(
        data_date, {s["code"] for s in stock_list}, watchlist,
        datetime.now(TAIPEI))
    if validation["problems"]:
        notes.append("更新後自動核對異常：" + "；".join(validation["problems"]))
    payload = {
        "meta": {
            "generated_at": datetime.now(TAIPEI).isoformat(timespec="seconds"),
            "data_date": data_date,
            "market_status": {
                "is_holiday": bool(holiday), "date": now.date().isoformat(),
                "reason": holiday,
                "checked_at": datetime.now(TAIPEI).isoformat(timespec="seconds"),
                "note": HOLIDAY_TABLE_NOTE,
            },
            "validation": validation,
            "watchlist": watchlist,
            "sources": sources,
            "notes": notes,
            "coverage": {
                "stocks": len(stock_list),
                "tech_stocks": tech_ok,
                "institutional_stocks": sum(1 for s in stock_list if s["institutional"]),
                "note": (f"上市櫃普通股 {len(stock_list)} 檔盤後快照；技術指標 {tech_ok} 檔；"
                         "法人、營收、估值、集保依各來源涵蓋，缺漏處標示未取得。"),
            },
        },
        "market": {
            "taiex": taiex, "taiex_change": taiex_change, "breadth": breadth,
            "total_value": total_value, "sectors": sectors[:20],
            "strategy_counts": strategy_counts,
        },
        "stocks": stock_list,
    }

    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
            if old.get("meta", {}).get("data_date", "") > data_date:
                log(f"ERROR new data_date {data_date} older than existing "
                    f"{old['meta']['data_date']}, keeping existing data")
                return 3
        except Exception:  # noqa: BLE001 - unreadable old file gets replaced
            pass

    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(OUT)
    log(f"OK data_date={data_date} stocks={len(stock_list)} tech={tech_ok} "
        f"strategies={strategy_counts} -> {OUT} ({OUT.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
