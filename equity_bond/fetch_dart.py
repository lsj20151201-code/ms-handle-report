"""DART 공식 API로 연간 재무와 주식수를 모아 CSV로 저장. DART_KEY 환경변수 필요.

python -m equity_bond.fetch_dart 출력폴더
인증키는 요청 URL에 들어가므로 예외 메시지를 그대로 출력하지 않는다.
"""
import csv, io, os, sys, time, zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests

API = "https://opendart.fss.or.kr/api/"
ANNUAL, Q3 = "11011", "11014"
YEARS = range(2015, 2026)          # API 제공은 2015년 사업보고서부터(전기·전전기 포함 2013년까지)
UNIVERSE = 600
ACCOUNTS = {"자본총계": "equity", "자본금": "capital", "비유동부채": "lt_debt", "당기순이익": "net_income",
            "당기순이익(손실)": "net_income", "법인세차감전 순이익": "pretax", "법인세차감전순이익": "pretax"}


class DartError(RuntimeError):
    pass


def call(path, raw=False, **params):
    params["crtfc_key"] = os.environ["DART_KEY"]
    for i in range(5):
        try:
            r = requests.get(API + path, params=params, timeout=60)
            if r.status_code == 200:
                if raw:
                    return r.content
                j = r.json()
                if j["status"] in ("000", "013"):          # 013 = 자료 없음
                    return j.get("list", [])
                if j["status"] not in ("800", "900"):
                    raise DartError(f"{path}: status {j['status']} {j.get('message')}")
        except (requests.RequestException, ValueError):
            pass
        time.sleep(2 ** i)
    raise DartError(f"{path}: 재시도 초과") from None


def num(s):
    try:
        return float((s or "").replace(",", "").strip())
    except ValueError:
        return None


def corps():
    raw = call("corpCode.xml", raw=True)
    if raw[:2] != b"PK":
        raise DartError("corpCode: " + " ".join("".join(ET.fromstring(raw).itertext()).split()))
    root = ET.fromstring(zipfile.ZipFile(io.BytesIO(raw)).read("CORPCODE.xml"))
    return {c.findtext("corp_code"): (c.findtext("stock_code").strip(), c.findtext("corp_name").strip())
            for c in root.iter("list") if (c.findtext("stock_code") or "").strip()}


def parse_accounts(items):
    """회사별 당기·전기·전전기 계정값. 연결(CFS)이 있으면 연결, 없으면 별도(OFS)."""
    by = {}
    for x in items:
        by.setdefault(x["corp_code"], {}).setdefault(x["fs_div"], []).append(x)
    out = []
    for corp, fs in by.items():
        div = "CFS" if "CFS" in fs else "OFS"
        for off, col in ((0, "thstrm"), (1, "frmtrm"), (2, "bfefrmtrm")):
            row = {}
            for x in fs[div]:
                f, v = ACCOUNTS.get(x["account_nm"].strip()), num(x.get(col + "_amount"))
                if f and v is not None:
                    row.setdefault(f, v)
            if row.get("equity") is not None:
                out.append({"corp": corp, "off": off, "div": div, "filed": fs[div][0]["rcept_no"][:8],
                            "end": next((x["thstrm_dt"] for x in fs[div] if x["sj_div"] == "BS"), ""), **row})
    return out


def parse_shares(items):
    """발행주식 합계와 유통주식 합계(자기주식 제외, 우선주 포함)."""
    for want in ("합계", "보통주"):
        for x in items:
            if want in (x.get("se") or "").replace(" ", ""):
                issued, dist = num(x.get("istc_totqy")), num(x.get("distb_stock_co"))
                if issued:
                    return {"issued": issued, "float": dist or issued}
    return None


def write(path, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, keys); w.writeheader(); w.writerows(rows)


def main(out):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    cs = corps(); ids = sorted(cs)
    print("상장·상장이력 회사", len(cs), flush=True)
    jobs = [(y, rc, ids[i:i + 100]) for y, rc in [(y, ANNUAL) for y in YEARS] + [(max(YEARS) + 1, Q3)]
            for i in range(0, len(ids), 100)]

    def fin(j):
        y, rc, c = j
        rows = parse_accounts(call("fnlttMultiAcnt.json", corp_code=",".join(c), bsns_year=y, reprt_code=rc))
        return [{"year": y, "report": rc, "stock": cs[r["corp"]][0], "name": cs[r["corp"]][1], **r} for r in rows]
    with ThreadPoolExecutor(6) as ex:
        rows = [r for part in ex.map(fin, jobs) for r in part]
    write(out / "fin.csv", rows)
    print("재무 행", len(rows), flush=True)
    keep = set()                    # 2018년 이후 한 번이라도 자기자본 상위에 든 회사만 주식수 조회
    for y in range(2018, max(YEARS) + 1):
        top = sorted((r for r in rows if r["year"] == y and r["report"] == ANNUAL and r["off"] == 0),
                     key=lambda r: -r["equity"])[:UNIVERSE]
        keep |= {r["corp"] for r in top}
    want = sorted({(r["corp"], r["year"], r["report"]) for r in rows
                   if r["corp"] in keep and r["off"] == 0 and r["year"] >= 2017})
    print("주식수 조회", len(want), flush=True)

    def sh(k):
        s = parse_shares(call("stockTotqySttus.json", corp_code=k[0], bsns_year=k[1], reprt_code=k[2]))
        return {"corp": k[0], "stock": cs[k[0]][0], "year": k[1], "report": k[2], **s} if s else None
    with ThreadPoolExecutor(6) as ex:
        srows = [r for r in ex.map(sh, want) if r]
    write(out / "shares.csv", srows)
    print("주식수 행", len(srows))


if __name__ == "__main__":
    if not os.environ.get("DART_KEY"):
        sys.exit("DART_KEY 환경변수가 비어 있습니다")
    try:
        main(sys.argv[1])
    except DartError as e:
        sys.exit(f"DART 오류: {e}")
