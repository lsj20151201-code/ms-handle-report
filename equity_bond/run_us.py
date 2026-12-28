"""실행: python -m equity_bond.run_us  → results/ 에 백테스트·현재 스크리닝 저장."""
import json
from dataclasses import replace
from pathlib import Path
import pandas as pd
from . import data_us as D
from .backtest import run, screen, stats
from .screener import Rules

OUT = Path(__file__).parent / "results"
N, Y0, Y1 = 600, 2014, 2026
# Yahoo 가격 오류(월 310배, 14.6배): CHRD는 파산 재편 전후 가격이 이어짐, IVT는 병합 미반영
BAD_PRICE = {"CHRD", "IVT"}
STRICT = Rules(avg_roe=.20, min_roe=.15)


def load():
    univ = {y: D.universe(y - 1, N) for y in range(Y0, Y1 + 1)}
    fund, px, close, splits, names, cover = {}, {}, {}, {}, {}, {}
    for c in sorted({c for v in univ.values() for c in v}):
        co = D.company(c)
        p = D.prices(co["tickers"][0]) if co["tickers"] else None
        cover[c] = p is not None and bool(co["rows"])
        if cover[c] and co["tickers"][0] in BAD_PRICE:
            cover[c] = False
        if cover[c]:
            t = co["tickers"][0]
            fund[t], names[c] = co["rows"], (t, co["name"], co["sic"])
            px[t], close[t], splits[t] = p[0].adj, p[0].close, p[1]
    for t in ("SPY", "RSP"):
        px[t] = D.prices(t)[0].adj
    tnx = D.prices("^TNX")[0].close / 100
    return univ, fund, pd.DataFrame(px), pd.DataFrame(close), splits, names, cover, tnx


def main():
    univ, fund, px, close, splits, names, cover, tnx = load()
    dates = [pd.Timestamp(f"{y}-06-30") for y in range(Y0, Y1 + 1)] + [px.index[-1]]
    mcap = lambda t, d, row: D.market_cap(close.at[d, t], splits[t], row)
    bond = lambda d: float(tnx.asof(d))
    members = lambda d: [names[c][0] for c in univ[min(d.year, Y1)] if c in names]
    B = Rules()
    variants = {
        "기본": {}, "기본(잔여 SPY)": {"idle": "SPY"},
        "엄격 ROE20/15": {"rules": STRICT},
        "허들 8%": {"rules": replace(B, hurdle=.08, spread=.03)},
        "허들 12%": {"rules": replace(B, hurdle=.12)},
        "가격조건 없음": {"rules": replace(B, hurdle=-1, spread=-1)},
        "질 조건 없음": {"rules": replace(B, avg_roe=-9, min_roe=-9, max_roe_std=9, max_debt_years=1e9)},
        "비용 0.5%": {"cost": .005},
    }
    OUT.mkdir(exist_ok=True)
    tab, curves = {}, {}
    for k, v in variants.items():
        nav, u, log, scr = run(px, fund, mcap, bond, dates, universe_fn=members, **v)
        tab[k] = {**stats(nav), "avg_n": log.passed.mean()}
        if k == "기본":
            curves.update({"strategy": nav, "universe_ew": u}); base, base_scr = log, scr
            tab["평가대상 동일가중"] = stats(u)
        if k == "기본(잔여 SPY)":
            curves["strategy_spy_idle"] = nav
    for t in ("SPY", "RSP"):
        s = px.loc[dates[0]:dates[-1], t]; curves[t] = s / s.iloc[0]; tab[t] = stats(curves[t])
    base["SPY"] = [px.at[b, "SPY"] / px.at[a, "SPY"] - 1 for a, b in zip(dates, dates[1:])]
    base["coverage"] = [sum(cover[c] for c in univ[d.year]) / N for d in dates[:-1]]
    tab = pd.DataFrame(tab).T
    now = screen(dates[-1], fund, mcap, bond(dates[-1]), B, members(dates[-1]))
    nm = {t: (n, s) for t, n, s in names.values()}
    now.insert(1, "name", now.ticker.map(lambda t: nm[t][0])); now["sic"] = now.ticker.map(lambda t: nm[t][1])
    now["fails"] = now.fails.map(",".join)
    tab.to_csv(OUT / "summary.csv"); base.to_csv(OUT / "yearly.csv", index=False)
    pd.DataFrame(curves).to_csv(OUT / "nav.csv")
    now.sort_values(["passed", "exp_return"], ascending=False).to_csv(OUT / "screen_now.csv", index=False)
    allrows = pd.concat(base_scr.values())
    print("단위오류만으로 탈락:", allrows.fails.map(lambda f: f == ["데이터의심"]).sum(), "/", len(allrows))
    print("통과 중 장기부채 미확인:", (~allrows[allrows.passed].debt_known.astype(bool)).sum(), "/", allrows.passed.sum())
    pd.concat([s[s.passed].assign(date=d) for d, s in base_scr.items()]).drop(columns="fails").to_csv(OUT / "picks_history.csv", index=False)
    pd.set_option("display.width", 220, "display.max_columns", 30, "display.max_colwidth", 90)
    print(tab.round(3)); print(base.to_string(float_format='%.3f'))
    print("10Y", bond(dates[-1])); print(now[now.passed].sort_values("exp_return", ascending=False).round(3).to_string())
    print(now.fails.str.split(",").explode().value_counts())


if __name__ == "__main__":
    main()
