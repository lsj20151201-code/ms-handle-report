"""국내 가치 요인 점검: 매년 6월 말 5분위 동일가중 수익률(배당·비용 제외). python -m equity_bond.factor_kr"""
import numpy as np
import pandas as pd
from .optimize import market, tables


def main():
    m = market("kr")
    dates = [pd.Timestamp(f"{y}-06-30") for y in range(m["y0"], m["y1"] + 1)] + [m["px"].index[-1]]
    yrs = (dates[-1] - dates[0]).days / 365.25
    for lo in (.05, .2):                 # 0.05 미만만 오류로 볼 때 / 스크리너와 같은 0.2
        tabs = tables(m, dates, lo)
        print('\n== PBR 하한', lo)
        cg = lambda r: np.prod(1 + np.array(r)) ** (1 / yrs) - 1
        print("종목수", [len(s) for s, _, _ in tabs], "KOSPI", round(cg([i for *_, i in tabs]), 3))
        res, spread = {}, {}
        for name, f in {"저PBR": lambda s: -s.pbr, "저PER(흑자)": lambda s: (1 / s.per.astype(float)).where(s.per.notna()),
                        "고ROE": lambda s: s.last_roe, "기대수익률": lambda s: s.exp_return,
                        "저PBR+고ROE 순위합": lambda s: (-s.pbr).rank() + s.last_roe.rank()}.items():
            q = []
            for s, _, _ in tabs:
                x = f(s); ok = x.notna()
                b = pd.qcut(x[ok].rank(method="first"), 5, labels=False)
                q.append(s.ret[ok].groupby(b).mean().values)
            q = np.array(q)
            d = q[:, 4] - q.mean(1)
            res[name] = {**{f"Q{i+1}": cg(q[:, i]) for i in range(5)}, "Q5-평균(연)": d.mean(), "t": d.mean() / d.std(ddof=1) * len(d) ** .5,
                         "이긴 해": f"{(d > 0).sum()}/{len(d)}"}
            spread[name] = d
        print("Q5 = 가장 싸거나 우량한 20%"); print(pd.DataFrame(res).T.map(lambda v: v if isinstance(v, str) else round(float(v), 3)).to_string())
        print(pd.DataFrame(spread, index=[d.year for d in dates[:-1]]).round(3).to_string())


if __name__ == "__main__":
    main()
