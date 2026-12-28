"""국내 데이터: fetch_dart가 만든 CSV + 네이버 월봉(분할·증자 반영, 배당 미반영, 상장폐지 종목 포함)."""
import datetime as dt, re
import pandas as pd
import requests
from .data_us import CACHE, throttle

NAVER = "https://fchart.stock.naver.com/sise.nhn"


def parse_candles(text):
    rows = re.findall(r'<item data="(\d{8})\|[^|"]*\|[^|"]*\|[^|"]*\|([\d.]+)\|', text)
    s = pd.Series({pd.Timestamp(a): float(b) for a, b in rows}, dtype=float)
    s = s[s > 0]                    # 거래정지·재상장 전 0원 표기 제거
    return s.resample("ME").last() if len(s) else s


def prices(symbol, count=110):
    f = CACHE / f"kr/{symbol}.xml"
    if not f.exists():
        throttle(NAVER, 6)
        r = requests.get(NAVER, timeout=30, params={"symbol": symbol, "timeframe": "month",
                                                    "count": count, "requestType": 0})
        r.raise_for_status()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(r.content.decode("euc-kr", "replace"))
    return parse_candles(f.read_text())


def split_factor(a, b, price=None):
    """이웃한 두 해 (issued, capital, equity, net_income) 사이의 액면분할·병합·무상증자 배율.

    주식수가 20% 이상 변했을 때만 판정한다. 자본금이 그대로면 주식수 배율이 곧 분할 배율이다.
    아니면 순이익으로 설명되지 않는 자기자본 증가를 그해 평균 수정주가로 나눠 유상 발행분을 추정해
    빼고, 남은 증가를 분할·무상증자로 본다(합병 신주도 자본이 늘므로 유상으로 처리된다).
    """
    if not (a["issued"] and b["issued"]):
        return 1.0
    k = b["issued"] / a["issued"]
    if 0.8 < k < 1.2:
        return 1.0
    if a["capital"] and b["capital"] and abs(b["capital"] / a["capital"] - 1) < 0.05:
        return k
    if not price or pd.isna(price):
        return 1.0
    inflow = max(0.0, b["equity"] - a["equity"] - (b["net_income"] or 0))
    est = (b["issued"] - inflow / price) / a["issued"]
    if k > 1:                                    # 추정 오차가 배율 범위를 벗어나지 않게 제한
        est = min(max(est, 1.0), k)
    return 1.0 if 0.8 < est < 1.2 else est


def fundamentals(fin, shares, strict=False, px=None):
    """종목코드 → 공시 행 목록. shares_adj = 이후 분할을 모두 반영한 유통주식수(네이버 수정주가와 같은 기준).

    DART는 최종 정정본의 접수일만 준다. 기본은 접수일이 법정기한(결산 후 90일)+30일보다 늦으면
    원보고서가 기한에 제출된 것으로 보고, strict=True면 접수일 전에는 쓰지 않는다.
    """
    sh = {(r.stock, r.year, r.report): r for r in shares.itertuples()}
    out = {}

    def year_price(stock, year):
        if px is None or stock not in px:
            return None
        return px.loc[f"{year}-01-01":f"{year}-12-31", stock].mean()
    clean = lambda v: None if pd.isna(v) else float(v)
    for stock, g in fin.groupby("stock"):
        ann = g[g.report == "11011"]
        rows = []
        for r in ann.itertuples():
            m = re.search(r"(\d{4})\.(\d{2})\.(\d{2})", str(r.end))
            if not m or pd.isna(r.net_income) or not r.equity:
                continue
            end = pd.Timestamp(int(m[1]) - r.off, int(m[2]), 1) + pd.offsets.MonthEnd(0)
            filed = dt.datetime.strptime(str(r.filed), "%Y%m%d")
            due = pd.Timestamp(int(m[1]), int(m[2]), 1) + pd.offsets.MonthEnd(0) + pd.Timedelta(days=120)
            if not strict:
                filed = min(filed, due.to_pydatetime())
            rows.append({"fy_end": end.to_pydatetime(), "filed": filed,
                         "net_income": float(r.net_income), "equity": float(r.equity),
                         "pretax": clean(r.pretax), "lt_debt": clean(r.lt_debt), "year": r.year, "off": r.off})
        cur = g[g.off == 0].sort_values("year")
        chain = [(r.year, dict(issued=s.issued, float=s.float, capital=clean(r.capital), equity=r.equity,
                               net_income=clean(r.net_income)))
                 for r in cur.itertuples() if (s := sh.get((stock, r.year, r.report)))]
        adj, k = {}, 1.0
        for i in range(len(chain) - 1, -1, -1):
            if i + 1 < len(chain):
                k *= split_factor(chain[i][1], chain[i + 1][1], year_price(stock, chain[i + 1][0]))
            adj[chain[i][0]] = chain[i][1]["float"] * k
        for r in rows:
            if r["off"] == 0 and r["year"] in adj:
                r["shares_adj"] = adj[r["year"]]
        out[stock] = rows
    return out


def universe(fin, year, n):
    """year 회계연도 자기자본 상위 n개 종목코드(이후 상장폐지 포함)."""
    f = fin[(fin.year == year) & (fin.report == "11011") & (fin.off == 0)]
    return f.nlargest(n, "equity").stock.tolist()
