"""미국 데이터 로더: 재무 = SEC XBRL(공시일 포함), 가격·국채금리 = Yahoo chart API."""
import datetime as dt, json, threading, time
from pathlib import Path
import pandas as pd
import requests

SEC = "https://data.sec.gov"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
CACHE = Path(__file__).parent / ".cache"
UA = {"User-Agent": "equity-bond-research/1.0"}

TAGS = {
    "net_income": ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"],
    "equity": ["StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "pretax": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
               "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "lt_debt": ["LongTermDebtNoncurrent", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations"],
    "shares": ["WeightedAverageNumberOfDilutedSharesOutstanding",
               "WeightedAverageNumberOfSharesOutstandingBasic"],
}


_lock, _next = threading.Lock(), {}


def throttle(url, per_sec=7):
    """호스트별 전역 속도 제한 (SEC 한도는 초당 10건)."""
    host = url.split("/")[2]
    with _lock:
        t = max(time.monotonic(), _next.get(host, 0))
        _next[host] = t + 1 / per_sec
    time.sleep(max(0, t - time.monotonic()))


def get(url, name, params=None):
    """디스크 캐시 GET. 404는 None으로 캐시하고, 그 외 오류는 재시도 후 예외."""
    f = CACHE / name
    if f.exists():
        return json.loads(f.read_text())
    for i in range(4):
        throttle(url)
        r = requests.get(url, params=params, headers=UA, timeout=60)
        if r.status_code in (200, 404):
            data = r.json() if r.status_code == 200 else None
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(data))
            return data
        time.sleep(2 ** i)
    r.raise_for_status()
    raise RuntimeError(f"{url}: HTTP {r.status_code}")


def d(s):
    return dt.datetime.strptime(s, "%Y-%m-%d")


def parse_facts(facts):
    """10-K 사실값을 (회계연도말, 공시일)별 행으로 변환. 원공시와 정정본을 모두 남긴다."""
    gaap = (facts or {}).get("facts", {}).get("us-gaap", {})
    cells = {}
    for field, tags in TAGS.items():
        for tag in tags:                                     # 앞선 태그가 우선
            for unit in ("USD", "shares"):
                for x in gaap.get(tag, {}).get("units", {}).get(unit, []):
                    if not x["form"].startswith("10-K"):
                        continue
                    if "start" in x and not 350 <= (d(x["end"]) - d(x["start"])).days <= 380:
                        continue
                    cells.setdefault((x["end"], x["filed"]), {}).setdefault(field, x["val"])
    rows = [{"fy_end": d(e), "filed": d(f), **v} for (e, f), v in cells.items()
            if "net_income" in v and v.get("equity")]      # 0은 태깅 오류
    for r in rows:
        if "shares" in r:
            r["shares_filed"] = f"{r['filed']:%Y-%m-%d}"     # 분할 보정 기준일
    return sorted(rows, key=lambda r: (r["fy_end"], r["filed"]))


def universe(year, n):
    """year 회계연도의 자기자본 상위 n개 CIK (이후 상장폐지된 회사도 포함)."""
    j = get(f"{SEC}/api/xbrl/frames/us-gaap/StockholdersEquity/USD/CY{year}Q4I.json",
            f"frames/{year}.json")
    top = sorted(j["data"], key=lambda x: -x["val"])[:n]
    return [x["cik"] for x in top]


def company(cik):
    c = f"{cik:010d}"
    sub = get(f"{SEC}/submissions/CIK{c}.json", f"sub/{c}.json") or {}
    f = CACHE / f"rows/{c}.json"
    if f.exists():
        rows = [{**r, "fy_end": d(r["fy_end"]), "filed": d(r["filed"]),
                 **({"shares_filed": r["filed"]} if r.get("shares") else {})}
                for r in json.loads(f.read_text()) if r["equity"]]
    else:
        raw = f"facts/{c}.json"
        rows = parse_facts(get(f"{SEC}/api/xbrl/companyfacts/CIK{c}.json", raw))
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps([{**r, "fy_end": f"{r['fy_end']:%Y-%m-%d}",
                                  "filed": f"{r['filed']:%Y-%m-%d}"} for r in rows]))
        (CACHE / raw).unlink(missing_ok=True)                # 원본은 커서 요약본만 보관
    return {"name": sub.get("name"), "sic": sub.get("sic"), "tickers": sub.get("tickers") or [], "rows": rows}


def prices(ticker, start="2009-01-01"):
    """월말 (수정종가, 분할만 반영된 종가, 분할 목록)."""
    j = get(YAHOO + ticker, f"px/{ticker}.json",
            {"period1": int(pd.Timestamp(start).timestamp()), "period2": int(time.time()),
             "interval": "1d", "events": "div,split"})
    res = ((j or {}).get("chart", {}).get("result") or [None])[0]
    if not res or not res.get("timestamp"):
        return None
    idx = pd.to_datetime(res["timestamp"], unit="s").normalize()
    q = pd.DataFrame({"adj": res["indicators"]["adjclose"][0]["adjclose"],
                      "close": res["indicators"]["quote"][0]["close"]}, index=idx).dropna()
    sp = [(dt.datetime.fromtimestamp(s["date"], dt.timezone.utc).replace(tzinfo=None),
           s["numerator"] / s["denominator"])
          for s in res.get("events", {}).get("splits", {}).values()]
    return q.resample("ME").last(), sp


def market_cap(close, splits, row):
    """분할반영 종가 × 공시 주식수 × 공시일 이후의 모든 분할비율."""
    if not row.get("shares") or pd.isna(close):
        return None
    k, ref = 1.0, d(row["shares_filed"]) if row.get("shares_filed") else row["filed"]
    for when, ratio in splits:
        if when > ref:
            k *= ratio
    return close * row["shares"] * k


if __name__ == "__main__":     # 캐시 채우기: python -m equity_bond.data_us 2013 2025 600
    import sys
    from concurrent.futures import ThreadPoolExecutor
    y0, y1, n = map(int, sys.argv[1:4])
    ciks = sorted({c for y in range(y0, y1 + 1) for c in universe(y, n)})
    print("companies", len(ciks), flush=True)

    def job(c):
        try:
            co = company(c)
            px = prices(co["tickers"][0]) if co["tickers"] else None
            return bool(co["rows"]), bool(co["tickers"]), px is not None, None
        except Exception as e:
            return False, False, False, f"{c}: {e!r}"
    done = []
    with ThreadPoolExecutor(8) as ex:
        for i, r in enumerate(ex.map(job, ciks), 1):
            done.append(r)
            if r[3]: print(r[3], flush=True)
            if i % 100 == 0: print(i, flush=True)
    for t in ("^TNX", "SPY", "RSP"): prices(t)
    print("rows/ticker/price", [sum(r[k] for r in done) for k in range(3)], "of", len(done))
