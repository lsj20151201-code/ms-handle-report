"""버핏식 '채권형 주식'(equity bond) 스크리너. 순수 계산만 하며 네트워크를 쓰지 않는다.

연간 재무 행(dict): fy_end, filed, net_income, equity, 선택 pretax, lt_debt, dividends, shares
"""
from dataclasses import dataclass
from statistics import mean, pstdev


@dataclass(frozen=True)
class Rules:
    min_years: int = 5            # 평가에 필요한 연속 ROE 연수
    max_years: int = 10           # 최대로 돌아보는 연수
    avg_roe: float = 0.15         # 평균 ROE 하한
    min_roe: float = 0.10         # 최저 ROE 하한 (적자 연도 자동 배제)
    max_roe_std: float = 0.06     # 쿠폰 안정성: ROE 표준편차 상한
    max_debt_years: float = 5.0   # 장기부채 / 순이익
    roe_cap: float = 0.25         # 미래 추정에 쓰는 ROE 상한
    hurdle: float = 0.10          # 10년 기대수익률 하한
    spread: float = 0.04          # 국채 10년 금리 대비 최소 초과폭
    horizon: int = 10
    need_growth: bool = True      # 순이익이 관찰 기간 첫해보다 커야 하는지
    last_roe: float = -9.0        # 최근 연도 ROE 하한 (매도 규칙용)


def expected_return(pbr, roe, years=10):
    """10년 후 순자산 = 순자산*(1+ROE)^n 에 매도(PBR 1)한다고 볼 때의 연복리 수익률."""
    return (1 + roe) * pbr ** (-1 / years) - 1


def max_buy_pbr(roe, target, years=10):
    """목표수익률을 얻기 위해 지불할 수 있는 최대 PBR."""
    return ((1 + roe) / (1 + target)) ** years


def roe_history(rows):
    """기초·기말 평균자본 ROE. 회계연도가 이어지지 않으면 그 이전은 버린다."""
    rows = sorted(rows, key=lambda r: r["fy_end"])
    out = []
    for a, b in zip(rows, rows[1:]):
        gap = (b["fy_end"] - a["fy_end"]).days
        if not 330 <= gap <= 400:
            out = []
            continue
        avg = (a["equity"] + b["equity"]) / 2
        out.append(b["net_income"] / avg if a["equity"] > 0 and b["equity"] > 0 else None)
    return out


def evaluate(rows, mcap, bond_yield, rules=Rules()):
    """한 종목 평가. 이력이 부족하면 None, 아니면 지표와 탈락 사유(fails)."""
    rows = sorted(rows, key=lambda r: r["fy_end"])
    hist = roe_history(rows)[-rules.max_years:]
    if len(hist) < rules.min_years or not mcap or mcap <= 0:
        return None
    last, fails = rows[-1], []
    if None in hist:
        return {"fails": ["자본잠식"], "passed": False}
    avg, low, sd = mean(hist), min(hist), pstdev(hist)
    if avg < rules.avg_roe: fails.append("평균ROE")
    if low < rules.min_roe: fails.append("최저ROE")
    if sd > rules.max_roe_std: fails.append("ROE변동성")
    growth = last["net_income"] > rows[-len(hist)]["net_income"]
    if rules.need_growth and not growth: fails.append("이익성장")
    if hist[-1] < rules.last_roe: fails.append("최근ROE")
    debt = last.get("lt_debt") or 0.0
    debt_years = debt / last["net_income"] if last["net_income"] > 0 else float("inf")
    if last["net_income"] <= 0 or debt_years > rules.max_debt_years:
        fails.append("부채")
    roe = min(avg, hist[-1], rules.roe_cap)      # 평균·최근 중 낮은 값을 쿠폰으로 사용
    pbr = mcap / last["equity"]
    if pbr < 0.2: fails.append("데이터의심")      # 주식수 단위 오류로 보이는 초저PBR
    exp = expected_return(pbr, roe, rules.horizon)
    need = max(rules.hurdle, bond_yield + rules.spread)
    if exp < need: fails.append("기대수익률")
    pretax = last.get("pretax")
    return {"avg_roe": avg, "min_roe": low, "roe_std": sd, "used_roe": roe, "pbr": pbr,
            "per": mcap / last["net_income"] if last["net_income"] > 0 else None,
            "pretax_yield": pretax / mcap if pretax else None,
            "exp_return": exp, "required": need,
            "max_buy_mcap": max_buy_pbr(roe, need, rules.horizon) * last["equity"],
            "last_roe": hist[-1], "growth": growth, "debt_years": debt_years,
            "debt_known": last.get("lt_debt") is not None,
            "fails": fails, "passed": not fails}


def as_of(rows, date):
    """date 이전에 공시된 값만 사용하고 회계연도별로 그때까지의 최신 정정본을 고른다."""
    best = {}
    for r in sorted(rows, key=lambda r: r["filed"]):
        if r["filed"] < date:
            best[r["fy_end"]] = {**best.get(r["fy_end"], {}), **r}   # 정정본에 없는 항목은 유지
    return [best[k] for k in sorted(best)]
