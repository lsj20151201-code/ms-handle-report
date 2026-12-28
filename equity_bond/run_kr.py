"""국내 백테스트: python -m equity_bond.run_kr  (먼저 fetch_dart로 data_kr/ 생성)"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import pandas as pd
from . import data_kr as K
from .backtest import run, screen, stats
from .screener import Rules

HERE = Path(__file__).parent
OUT, N, Y0, Y1 = HERE / "results_kr", 600, 2019, 2026
B = Rules()                         # 미국판과 같은 조건


def load(folder=HERE / "data_kr"):
    typ = {"stock": str, "report": str, "corp": str}
    fin, sh = pd.read_csv(folder / "fin.csv", dtype=typ), pd.read_csv(folder / "shares.csv", dtype=typ)
    univ = {y: K.universe(fin, y - 1, N) for y in range(Y0, Y1 + 1)}
    names = sorted({s for v in univ.values() for s in v})
    with ThreadPoolExecutor(6) as ex:
        px = dict(zip(names, ex.map(K.prices, names)))
    # 한 달 10배 이상 뛴 종목은 병합·재상장이 수정주가에 반영되지 않은 것으로 보고 제외
    bad = [k for k, v in px.items() if len(v) and v.pct_change().max() > 9]
    print("가격 오류로 제외:", bad)
    px = {k: v for k, v in px.items() if len(v) and k not in bad}
    for i in ("KOSPI", "KOSDAQ"):
        px[i] = K.prices(i)
    px = pd.DataFrame(px).sort_index()
    fund, fund_strict = [K.fundamentals(fin[fin.stock.isin(names)], sh, s, px) for s in (False, True)]
    return univ, fund, fund_strict, px, fin.drop_duplicates("stock", keep="last").set_index("stock").name


def main():
    univ, fund, fund_strict, px, names = load()
    dates = [pd.Timestamp(f"{y}-06-30") for y in range(Y0, Y1 + 1)] + [px.index[-1]]
    mcap = lambda t, d, row: px.at[d, t] * row["shares_adj"] if row.get("shares_adj") else None
    # 국채 10년물 시계열은 접근할 수 없다. 금리가 6% 미만이면 필요수익률은 항상 허들 10%라 결과에 영향이 없다.
    bond = lambda d: 0.0
    members = lambda d: univ[d.year]
    variants = {
        "기본(현금)": {}, "기본(잔여 KOSPI)": {"idle": "KOSPI"},
        "엄격 ROE20/15": {"rules": replace(B, avg_roe=.20, min_roe=.15)},
        "허들 8%": {"rules": replace(B, hurdle=.08)}, "허들 12%": {"rules": replace(B, hurdle=.12)},
        "질 조건만": {"rules": replace(B, hurdle=-.9, spread=-.9)},
        "가격 조건만": {"rules": replace(B, avg_roe=-9, min_roe=-9, max_roe_std=9, max_debt_years=1e9)},
        "비용 0.5%": {"cost": .005}, "정정공시 엄격": {"fund": fund_strict}}
    OUT.mkdir(exist_ok=True)
    tab, curves = {}, {}
    for k, v in variants.items():
        nav, u, log, scr = run(px, v.pop("fund", fund), mcap, bond, dates, rules=v.pop("rules", B), universe_fn=members, **v)
        tab[k], curves[k] = {**stats(nav), "avg_n": log.passed.mean()}, nav
        if k == "기본(현금)":
            base, base_scr = log, scr
            tab["평가대상 동일가중"], curves["평가대상 동일가중"] = stats(u), u
    for i in ("KOSPI", "KOSDAQ"):
        s = px.loc[dates[0]:dates[-1], i]
        curves[i] = s / s.iloc[0]; tab[i] = stats(curves[i])
    base["KOSPI"] = [px.at[b, "KOSPI"] / px.at[a, "KOSPI"] - 1 for a, b in zip(dates, dates[1:])]
    base["priced"] = [sum(t in px and pd.notna(px.at[d, t]) for t in univ[d.year]) / N for d in dates[:-1]]
    now = screen(dates[-1], fund, mcap, 0.0, B, [t for t in members(dates[-1]) if t in px and pd.notna(px.at[dates[-1], t])])
    now.insert(1, "name", now.ticker.map(names)); now["fails"] = now.fails.map(",".join)
    tab = pd.DataFrame(tab).T
    tab.to_csv(OUT / "summary.csv"); base.to_csv(OUT / "yearly.csv", index=False)
    pd.DataFrame(curves).to_csv(OUT / "nav.csv")
    now.sort_values(["passed", "exp_return"], ascending=False).to_csv(OUT / "screen_now.csv", index=False)
    pd.concat([s[s.passed].assign(date=d) for d, s in base_scr.items() if len(s)]).drop(columns="fails").to_csv(OUT / "picks_history.csv", index=False)
    print(tab.round(3)); print(base.to_string(float_format="%.3f")); print(now[now.passed].to_string())


if __name__ == "__main__":
    main()
