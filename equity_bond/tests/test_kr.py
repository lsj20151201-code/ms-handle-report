import tempfile, unittest
from pathlib import Path
from unittest import mock
import pandas as pd
from equity_bond import data_kr as K, run_kr as R
from equity_bond import fetch_dart as F
from equity_bond.fetch_dart import num, parse_accounts, parse_shares


def item(nm, th, fr, div="CFS", sj="BS"):
    return dict(corp_code="1", fs_div=div, sj_div=sj, account_nm=nm, rcept_no="20190401000001",
                thstrm_dt="2018.12.31 현재", thstrm_amount=th, frmtrm_amount=fr, bfefrmtrm_amount="-")


class T(unittest.TestCase):
    def test_accounts(self):
        r = parse_accounts([item("자본총계", "1,000", "900"), item("자본총계", "5", "5", "OFS"),
                            item("당기순이익(손실)", "-20", "10", sj="IS")])
        self.assertEqual([(x["off"], x["equity"], x["net_income"]) for x in r], [(0, 1000, -20), (1, 900, 10)])
        self.assertEqual(r[0]["filed"], "20190401")

    def test_net_income_names(self):
        for nm in ("연결당기순이익", "당기순이익", "당기순이익(손실)", "연결당기순손익"):
            r = parse_accounts([item("자본총계", "10", "9"), item(nm, "3", "2", sj="IS")])
            self.assertEqual(r[0].get("net_income"), 3, nm)
        r = parse_accounts([item("자본총계", "10", "9"), item("지배기업 소유주지분 당기순이익", "3", "2", sj="IS")])
        self.assertNotIn("net_income", r[0])

    def test_shares(self):
        r = parse_shares([dict(se="보통주", istc_totqy="100", distb_stock_co="90"),
                          dict(se="합계", istc_totqy="120", distb_stock_co="110")])
        self.assertEqual(r, {"issued": 120, "float": 110}); self.assertIsNone(num("-"))

    def test_fetch_resumes_after_timeout(self):
        calls = []

        def fake(path, raw=False, **p):
            calls.append(path)
            if len(calls) == limit:
                raise F.OutOfTime
            if path.startswith("fnltt"):
                return [item("자본총계", "10", "9"), item("당기순이익", "1", "1", sj="IS")]
            return [dict(se="합계", istc_totqy="5", distb_stock_co="4")]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(F, "call", fake), \
                mock.patch.object(F, "corps", lambda: {"1": ("000001", "합성")}), mock.patch("builtins.print"):
            limit = 5; F.main(tmp)
            self.assertFalse((Path(tmp) / "fin.csv").exists()); n = len(calls)
            limit = -1; F.main(tmp)
            self.assertEqual(len(pd.read_csv(f"{tmp}/fin.csv")), 24)          # 12개 보고서 × 2개년
            self.assertEqual(len(pd.read_csv(f"{tmp}/shares.csv")), 9)
            self.assertLess(len(calls) - n, 21)                                # 받은 것은 다시 받지 않음

    def test_error_keeps_progress(self):
        def fake(path, raw=False, **p):
            if path.startswith("stock"):
                raise F.DartError("차단")
            return [item("자본총계", "10", "9"), item("당기순이익", "1", "1", sj="IS")]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(F, "call", fake), \
                mock.patch.object(F, "corps", lambda: {"1": ("000001", "합성")}), mock.patch("builtins.print"):
            F.main(tmp)
            self.assertTrue((Path(tmp) / "state.json.gz").exists())
            with self.assertRaises(F.DartError):       # 진전이 없으면 실패로 알린다
                F.main(tmp)

    def test_split_factor(self):
        a = dict(issued=100, capital=100, equity=1000, net_income=50)
        self.assertEqual(K.split_factor(a, dict(issued=500, capital=100, equity=1050, net_income=50)), 5)
        f = lambda n, cap, eq, p: K.split_factor(a, dict(issued=n, capital=cap, equity=eq, net_income=50), p)
        self.assertEqual(f(200, 200, 1050, 20), 2)                     # 무상증자
        self.assertEqual(f(200, 200, 3050, 20), 1)                     # 유상증자
        self.assertAlmostEqual(f(420, 420, 1450, 20), 4)               # 유상 20주 + 무상 4배
        self.assertEqual(f(500, None, 1050, 20), 5)                    # 자본금 결측

    def test_pipeline_with_split(self):
        """합성 데이터: 2021년 5:1 분할 전후 시가총액이 이어지고 전체 실행이 끝난다."""
        fin, sh, eq = [], [], 1000.0
        hist = {}
        for y in range(2013, 2026):
            ni = eq * .18; eq += ni; hist[y] = (eq, ni)
        for y in range(2015, 2026):
            for off in range(3):
                e, ni = hist[y - off]
                fin.append(dict(year=y, report="11011", stock="000001", name="합성", corp="1", off=off, filed=f"{y+1}0331",
                                end=f"{y}.12.31 현재", equity=e, net_income=ni, pretax=ni, lt_debt=0, capital=100))
            n = 100 if y < 2021 else 500
            sh.append(dict(corp="1", stock="000001", year=y, report="11011", issued=n, float=n))
        idx = pd.date_range("2019-06-30", "2026-12-31", freq="ME")
        s = pd.Series([hist[d.year - 1 if d.month >= 6 else d.year - 2][0] / 500 for d in idx], index=idx)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(K, "prices", lambda t: s), \
                mock.patch.object(R, "OUT", Path(tmp) / "out"), \
                mock.patch.object(R, "load", lambda f=R.load: f(Path(tmp))), mock.patch("builtins.print"):
            pd.DataFrame(fin).to_csv(f"{tmp}/fin.csv"); pd.DataFrame(sh).to_csv(f"{tmp}/shares.csv")
            R.main()
            p = pd.read_csv(f"{tmp}/out/picks_history.csv")
        self.assertEqual(len(p), 8)
        self.assertTrue(((p.pbr - 1).abs() < 1e-6).all())


if __name__ == "__main__":
    unittest.main()
