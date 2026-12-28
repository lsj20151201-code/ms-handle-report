import datetime as dt, unittest
import numpy as np, pandas as pd
from equity_bond import optimize as O
from equity_bond.backtest import run
from equity_bond.tests.test_engine import rows


class T(unittest.TestCase):
    def test_grid_matches_engine(self):
        """빠른 행렬 계산과 정식 엔진이 비용 0에서 같은 수익률을 낸다(매도 규칙 포함)."""
        idx = pd.date_range("2016-06-30", "2019-06-30", freq="ME")
        rng = np.random.default_rng(1); names = [f"S{i}" for i in range(12)]
        px = pd.DataFrame(np.exp(np.cumsum(rng.normal(.01, .08, (len(idx), 13)), 0)), idx, names + ["I"])
        f = {t: rows(.08 + .015 * i, n=10) for i, t in enumerate(names)}
        m = dict(px=px, fund=f, idx="I", bond=lambda d: .04, members=lambda d: names,
                 mcap=lambda t, d, r: r["equity"] * px.at[d, t] * 1.5)
        dates = [idx[0], idx[12], idx[24], idx[36]]
        cfgs = O.configs()[::997]; old, O.COST = O.COST, 0
        try:
            tabs = O.tables(m, dates); R = O.period_returns(*O.weights(tabs, cfgs), tabs)
        finally:
            O.COST = old
        self.assertTrue(any(c["sell"] for c in cfgs))
        for c, r in zip(cfgs, R):
            nav = run(px, f, m["mcap"], m["bond"], dates, universe_fn=m["members"], cost=0, idle="I", **O.to_rules(c))[0]
            self.assertAlmostEqual(nav.iloc[-1], np.prod(1 + r), places=5, msg=str(c))


if __name__ == "__main__":
    unittest.main()
