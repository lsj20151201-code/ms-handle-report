"""연 1회 리밸런싱 동일가중 백테스트. 입력은 월말 수정주가 행렬과 시점별 시가총액 함수."""
import numpy as np
import pandas as pd
from .screener import Rules, as_of, evaluate

STALE_DAYS = 550   # 최근 연차보고서가 이보다 오래되면 제외


def screen(date, fundamentals, mcap_fn, bond_yield, rules=Rules(), universe=None):
    recs = []
    for t in (universe if universe is not None else fundamentals):
        rows = as_of(fundamentals.get(t, []), date)
        if not rows or (date - rows[-1]["fy_end"]).days > STALE_DAYS:
            continue
        r = evaluate(rows, mcap_fn(t, date, rows[-1]), bond_yield, rules)
        if r:
            recs.append({"ticker": t, **r})
    return pd.DataFrame(recs)


def holding_path(prices, weights, d0, d1):
    """d0에 매수해 d1까지 보유한 자산 경로. 가격이 끊기면 마지막 가격의 현금으로 둔다."""
    if not weights:
        return pd.Series(1.0, index=prices.loc[d0:d1].index)
    p = prices.loc[d0:d1, list(weights)].ffill()
    return (p / p.iloc[0]).mul(pd.Series(weights)).sum(axis=1) + 1 - sum(weights.values())


def run(prices, fundamentals, mcap_fn, bond_fn, rebal_dates, rules=Rules(),
        top_n=20, max_weight=0.10, cost=0.002, universe_fn=None, idle=None, sell_rules=None):
    """idle: 미투자분을 넣을 가격열(예: SPY). None이면 수익률 0의 현금.
    sell_rules: 주면 이미 가진 종목은 이 (느슨한) 조건을 지키는 동안 팔지 않고, 빈자리만 새로 채운다."""
    curve, univ, log, screens, prev, held = [], [], [], {}, {}, []
    nav = unav = 1.0
    for d0, d1 in zip(rebal_dates, rebal_dates[1:]):
        names = universe_fn(d0) if universe_fn else list(fundamentals)
        names = [t for t in names if t in prices and pd.notna(prices.at[d0, t])]
        s = screen(d0, fundamentals, mcap_fn, bond_fn(d0), rules, names)
        screens[d0] = s
        pick = s[s.passed].nlargest(top_n, "exp_return").ticker.tolist() if len(s) else []
        if sell_rules and held:
            h = screen(d0, fundamentals, mcap_fn, bond_fn(d0), sell_rules, [t for t in held if t in names])
            keep = h[h.passed].nlargest(top_n, "exp_return").ticker.tolist() if len(h) else []
            pick = keep + [t for t in pick if t not in keep][:top_n - len(keep)]
        held = pick
        w = {t: min(1 / len(pick), max_weight) for t in pick}
        if idle and (rest := 1 - sum(w.values())) > 1e-9:
            w[idle] = w.get(idle, 0) + rest
        turn = sum(abs(w.get(t, 0) - prev.get(t, 0)) for t in set(w) | set(prev))
        nav *= 1 - turn * cost
        path = holding_path(prices, w, d0, d1)
        # 비교군은 스크리너와 같은 평가 가능 종목의 동일가중(생존편향을 공유)
        elig = s.ticker.tolist() if len(s) else []
        upath = holding_path(prices, {t: 1 / len(elig) for t in elig}, d0, d1)
        curve.append(nav * path.iloc[(1 if curve else 0):])
        univ.append(unav * upath.iloc[(1 if univ else 0):])
        log.append({"date": d0, "eligible": len(elig), "passed": len(pick), "turnover": turn,
                    "ret": path.iloc[-1] - 1, "universe_ret": upath.iloc[-1] - 1,
                    "picks": " ".join(pick)})
        end = prices.loc[d0:d1, list(w)].ffill()
        prev = {t: w[t] * end[t].iloc[-1] / end[t].iloc[0] / path.iloc[-1] for t in w}
        nav, unav = nav * path.iloc[-1], unav * upath.iloc[-1]
    return pd.concat(curve), pd.concat(univ), pd.DataFrame(log), screens


def stats(nav, rf=0.0):
    r = nav.pct_change().dropna()
    yrs = (nav.index[-1] - nav.index[0]).days / 365.25
    vol = r.std() * np.sqrt(12)
    return {"CAGR": (nav.iloc[-1] / nav.iloc[0]) ** (1 / yrs) - 1, "Vol": vol,
            "Sharpe": (r.mean() * 12 - rf) / vol if vol > 0 else np.nan,
            "MDD": (nav / nav.cummax() - 1).min(), "Multiple": nav.iloc[-1] / nav.iloc[0]}
