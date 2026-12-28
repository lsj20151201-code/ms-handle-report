"""변수 탐색: python -m equity_bond.optimize us|kr

틀(ROE 쿠폰 공식, 질+가격 조건, 6월 말 연 1회)은 고정하고 기준값·종목수·비중·매도 규칙만 바꾼다.
미투자분은 지수(SPY/KOSPI)에 둔다. 전 기간 최고값과 함께, 과거만 보고 고른 경우의 성과(워크포워드)와
종목 수익률을 무작위로 섞었을 때 같은 탐색이 내는 최고값(우연의 크기)을 계산한다.
"""
import itertools, json, sys
from pathlib import Path
import numpy as np
import pandas as pd
from .backtest import run, screen, stats
from .screener import Rules

GRID = dict(avg_roe=[.10, .12, .15, .18], min_roe=[0., .05, .10], max_roe_std=[.06, .10, 9.], max_debt_years=[5., 10., 1e9],
            need_growth=[True, False], hurdle=[.06, .08, .10, .12, .15], sell=[False, True], top_n=[5, 10, 20],
            max_weight=[.10, .20])
LOOSE = Rules(avg_roe=-9, min_roe=-9, max_roe_std=9, max_debt_years=1e9, hurdle=-.9, spread=-9, need_growth=False)
COST, KR_BOND = .002, .04


def market(name):
    if name == "us":
        from . import data_us as D, run_us as R
        univ, fund, px, close, splits, names, cover, tnx = R.load()
        label = {t: n for t, n, _ in names.values()}
        return dict(px=px, fund=fund, idx="SPY", y0=R.Y0, y1=R.Y1, label=label, bond=lambda d: float(tnx.asof(d)),
                    mcap=lambda t, d, r: D.market_cap(close.at[d, t], splits[t], r),
                    members=lambda d: [names[c][0] for c in univ[min(d.year, R.Y1)] if c in names])
    from . import run_kr as R
    univ, fund, _, px, label = R.load()
    return dict(px=px, fund=fund, idx="KOSPI", y0=R.Y0, y1=R.Y1, label=label, bond=lambda d: KR_BOND,
                mcap=lambda t, d, r: px.at[d, t] * r["shares_adj"] if r.get("shares_adj") else None,
                members=lambda d: univ[min(d.year, R.Y1)])


def configs():
    return [dict(zip(GRID, v)) for v in itertools.product(*GRID.values())]


def to_rules(c):
    buy = Rules(avg_roe=c["avg_roe"], min_roe=c["min_roe"], max_roe_std=c["max_roe_std"], need_growth=c["need_growth"],
                max_debt_years=c["max_debt_years"], hurdle=c["hurdle"], spread=0.)
    sell = Rules(avg_roe=-9, min_roe=-9, max_roe_std=9, need_growth=False, max_debt_years=c["max_debt_years"],
                 last_roe=.10, hurdle=-.9, spread=0.) if c["sell"] else None      # 기대수익률 < 국채금리면 매도
    return dict(rules=buy, sell_rules=sell, top_n=c["top_n"], max_weight=c["max_weight"])


def tables(m, dates, min_pbr=.2):
    out = []
    for a, b in zip(dates, dates[1:]):
        names = [t for t in m["members"](a) if t in m["px"] and pd.notna(m["px"].at[a, t])]
        s = screen(a, m["fund"], m["mcap"], m["bond"](a), LOOSE, names).dropna(subset=["pbr"])
        s = s[s.pbr >= min_pbr].sort_values("exp_return", ascending=False, kind="stable").reset_index(drop=True)
        p = m["px"].loc[a:b, s.ticker].ffill()
        s["ret"] = (p.iloc[-1] / p.iloc[0] - 1).values
        i = m["px"][m["idx"]]
        out.append((s, m["bond"](a), i.at[b] / i.at[a] - 1))
    return out


def weights(tabs, cfgs):
    """기간별 (설정×종목) 비중 행렬과 (설정별) 회전율. 회전율은 목표비중 기준 근사."""
    W = [np.zeros((len(cfgs), len(s)), np.float32) for s, _, _ in tabs]
    turn = np.zeros((len(cfgs), len(tabs)))
    cols = [{k: s[k].to_numpy() for k in ("ticker", "avg_roe", "min_roe", "roe_std", "debt_years", "growth", "exp_return", "last_roe")}
            for s, _, _ in tabs]
    for ci, c in enumerate(cfgs):
        held, prev = set(), {}
        for ti, (s, y, _) in enumerate(tabs):
            k = cols[ti]
            debt = k["debt_years"] <= c["max_debt_years"]
            ok = (debt & np.isfinite(k["debt_years"]) & (k["avg_roe"] >= c["avg_roe"]) & (k["min_roe"] >= c["min_roe"])
                  & (k["roe_std"] <= c["max_roe_std"]) & (k["exp_return"] >= max(c["hurdle"], y)))
            if c["need_growth"]:
                ok = ok & k["growth"].astype(bool)
            pick = np.flatnonzero(ok)[:c["top_n"]]
            if c["sell"] and held:
                good = debt & (k["last_roe"] >= .10) & (k["exp_return"] >= y)
                keep = [i for i in np.flatnonzero(good) if k["ticker"][i] in held][:c["top_n"]]
                pick = np.array(keep + [i for i in pick if i not in keep][:c["top_n"] - len(keep)], int)
            cur = {}
            if len(pick):
                w = min(1 / len(pick), c["max_weight"])
                W[ti][ci, pick] = w
                cur = {k["ticker"][i]: w for i in pick}
            held = set(cur)
            full = {**cur, "_idx": 1 - sum(cur.values())}
            turn[ci, ti] = sum(abs(full.get(t, 0) - prev.get(t, 0)) for t in set(full) | set(prev))
            prev = full
    return W, turn


def period_returns(W, turn, tabs, rng=None):
    """설정×기간 수익률. rng를 주면 같은 해 종목끼리 수익률을 섞는다."""
    out = np.empty(turn.shape)
    for t, (s, _, idx) in enumerate(tabs):
        r = s.ret.to_numpy()
        if rng is not None:
            r = rng.permutation(r)
        out[:, t] = (1 + W[t] @ r + (1 - W[t].sum(1)) * idx) * (1 - turn[:, t] * COST) - 1
    return out


def cagr(R, yrs):
    return np.prod(1 + R, axis=-1) ** (1 / yrs) - 1


def main(name, nperm=300):
    m = market(name)
    dates = [pd.Timestamp(f"{y}-06-30") for y in range(m["y0"], m["y1"] + 1)] + [m["px"].index[-1]]
    yrs = np.diff([d.toordinal() for d in dates]) / 365.25
    tabs, cfgs = tables(m, dates), configs()
    W, turn = weights(tabs, cfgs)
    R = period_returns(W, turn, tabs)
    idx = np.array([t[2] for t in tabs])
    total, bench = cagr(R, yrs.sum()), cagr(idx, yrs.sum())
    n = np.stack([(w > 0).sum(1) for w in W], 1)
    o = pd.DataFrame(cfgs); o["CAGR"] = total; o["avg_n"] = n.mean(1); o["stock_weight"] = np.mean([w.sum(1) for w in W], 0)
    o = o.sort_values("CAGR", ascending=False)
    best = int(np.argmax(total))
    # 과거만 보고 매년 다시 고르기: 최소 4개 기간 학습
    first = 4
    wf = np.array([R[int(np.argmax(np.prod(1 + R[:, :t], 1))), t] for t in range(first, len(tabs))])
    half = len(tabs) // 2
    a, b = cagr(R[:, :half], yrs[:half].sum()), cagr(R[:, half:], yrs[half:].sum())
    ia = int(np.argmax(a))
    rng = np.random.default_rng(0)
    null = np.array([cagr(period_returns(W, turn, tabs, rng), yrs.sum()).max() for _ in range(nperm)])
    base = next(i for i, c in enumerate(cfgs) if c == dict(avg_roe=.15, min_roe=.10, max_roe_std=.06, max_debt_years=5.,
                need_growth=True, hurdle=.10, sell=False, top_n=20, max_weight=.10))
    c = cfgs[best]
    kw = to_rules(c)
    if kw["sell_rules"]:                               # 매도 하한은 해마다의 국채금리: spread=0이므로 bond_fn이 적용됨
        assert kw["sell_rules"].spread == 0
    go = lambda **k: run(m["px"], m["fund"], m["mcap"], m["bond"], dates, universe_fn=m["members"], cost=COST, idle=m["idx"], **k)
    nav, _, log, scr = go(**kw)
    ix = m["px"].loc[dates[0]:dates[-1], m["idx"]]
    last = pd.concat([screen(dates[-1], m["fund"], m["mcap"], m["bond"](dates[-1]), kw["rules"],
                             [t for t in m["members"](dates[-1]) if t in m["px"] and pd.notna(m["px"].at[dates[-1], t])])])
    now = last[last.passed].nlargest(c["top_n"], "exp_return")
    q = nav.pct_change().dropna() - ix.loc[nav.index].pct_change().dropna()
    rep = {"설정 수": len(cfgs), "최고 설정": c, "최고 CAGR(탐색)": total[best], "최고 설정 정밀": stats(nav), "지수": stats(ix),
           "월 초과수익 t": q.mean() / q.std() * len(q) ** .5,
           "기본 설정 CAGR": total[base], "설정 중앙값 CAGR": float(np.median(total)), "지수를 이긴 설정 비율": float((total > bench).mean()),
           "무작위 최고 CAGR 중앙값": float(np.median(null)), "무작위 최고 CAGR 95%": float(np.quantile(null, .95)),
           "우연일 확률 p": float((np.sum(null >= total[best]) + 1) / (nperm + 1)),
           "워크포워드": {"시작": str(dates[first].date()), "전략": cagr(wf, yrs[first:].sum()), "지수": cagr(idx[first:], yrs[first:].sum())},
           "전반부 최고 설정": {"설정": cfgs[ia], "전반": a[ia], "후반": b[ia], "후반 순위 백분위": float((b < b[ia]).mean()),
                          "지수 전반": cagr(idx[:half], yrs[:half].sum()), "지수 후반": cagr(idx[half:], yrs[half:].sum()),
                          "후반 시작": str(dates[half].date())},
           "전·후반 순위상관": float(pd.Series(a).rank().corr(pd.Series(b).rank()))}
    out = Path(__file__).parent / f"results_opt_{name}"; out.mkdir(exist_ok=True)
    o.head(200).to_csv(out / "top200.csv", index=False)
    log["index"] = idx; log.to_csv(out / "best_yearly.csv", index=False)
    pd.DataFrame({"best": nav, m["idx"]: ix / ix.iloc[0]}).to_csv(out / "best_nav.csv")
    now.insert(1, "name", now.ticker.map(m["label"])); now.drop(columns="fails").to_csv(out / "screen_now.csv", index=False)
    (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=float))
    print(json.dumps(rep, ensure_ascii=False, indent=1, default=lambda v: round(float(v), 4)))
    print(log.drop(columns="universe_ret").to_string(float_format="%.3f"))
    print("상위 100개 설정의 변수 분포", {k: o.head(100)[k].value_counts().to_dict() for k in GRID})
    print(now[["ticker", "name", "avg_roe", "pbr", "per", "exp_return"]].round(3).to_string())


if __name__ == "__main__":
    main(sys.argv[1])
