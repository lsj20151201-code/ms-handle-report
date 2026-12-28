import datetime as dt, unittest
import pandas as pd
from equity_bond.screener import *
from equity_bond.backtest import run, holding_path


def rows(roe=.18, n=9, debt=0):
    out, eq = [], 100.0
    for y in range(2010, 2010 + n):
        ni = eq * roe; eq += ni * .6
        out.append(dict(fy_end=dt.datetime(y, 12, 31), filed=dt.datetime(y + 1, 2, 20),
                        net_income=ni, equity=eq, pretax=ni * 1.3, lt_debt=debt))
    return out


class T(unittest.TestCase):
    def test_formula(self):
        self.assertAlmostEqual(expected_return(1, .15), .15)
        self.assertAlmostEqual(expected_return(max_buy_pbr(.2, .12), .2), .12)

    def test_pass_and_price(self):
        r = rows(); eq = r[-1]["equity"]
        self.assertTrue(evaluate(r, eq * 1.2, .03)["passed"])
        self.assertEqual(evaluate(r, eq * 6, .03)["fails"], ["기대수익률"])
        self.assertIn("부채", evaluate(rows(debt=1e6), eq, .03)["fails"])

    def test_gap_and_short(self):
        r = rows(); del r[5]
        self.assertIsNone(evaluate(r, 100, .03))

    def test_no_lookahead(self):
        r = rows()
        late = dict(r[3], filed=dt.datetime(2018, 1, 1), net_income=-1)
        got = as_of(r + [late], dt.datetime(2015, 6, 30))
        self.assertGreater(got[3]["net_income"], 0)
        self.assertEqual(got[-1]["fy_end"].year, 2014)
        self.assertLess(as_of(r + [late], dt.datetime(2018, 6, 30))[3]["net_income"], 0)

    def test_run(self):
        idx = pd.date_range("2016-06-30", "2018-06-30", freq="ME")
        p = pd.DataFrame({"A": [1.01 ** i for i in range(25)], "B": [1.0] * 25}, index=idx)
        f = {"A": rows(), "B": rows(.03)}
        nav, u, log, _ = run(p, f, lambda t, d, r: r["equity"], lambda d: .03,
                             [idx[0], idx[12], idx[24]], max_weight=1, cost=0)
        self.assertAlmostEqual(nav.iloc[-1], 1.01 ** 24)
        self.assertEqual(list(log.picks), ["A", "A"]); self.assertEqual(len(nav), 25)

    def test_delisting_goes_to_cash(self):
        idx = pd.date_range("2016-01-31", periods=3, freq="ME")
        p = pd.DataFrame({"A": [1, .5, None]}, index=idx)
        self.assertAlmostEqual(holding_path(p, {"A": .5}, idx[0], idx[2]).iloc[-1], .75)


if __name__ == "__main__":
    unittest.main()
