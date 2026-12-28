"""DART 공식 API로 연간 재무와 주식수를 모아 CSV로 저장. DART_KEY 환경변수 필요.

python -m equity_bond.fetch_dart 출력폴더
시간 예산(BUDGET)이 끝나면 받은 만큼 state.json.gz에 저장하고 정상 종료하며, 다시 실행하면 이어받는다.
인증키는 요청 URL에 들어가므로 예외 메시지를 그대로 출력하지 않는다.
"""
import collections, csv, gzip, io, json, os, re, sys, threading, time, zipfile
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


BUDGET = 50 * 60                   # 초. 워크플로 제한 60분 안에 저장·커밋까지 마치기 위함
START = time.monotonic()
ERRORS, LOCAL = collections.Counter(), threading.local()


_LOCK, _SLOT = threading.Lock(), [0.0]


def throttle(per_sec=5):
    """전체 스레드 합산 초당 5건. DART는 분당 1,000회 안팎의 과다 접속을 차단한다."""
    with _LOCK:
        t = max(time.monotonic(), _SLOT[0])
        _SLOT[0] = t + 1 / per_sec
    time.sleep(max(0, t - time.monotonic()))


class OutOfTime(Exception):
    pass


class DartError(RuntimeError):
    pass


def call(path, raw=False, **params):
    params["crtfc_key"] = os.environ["DART_KEY"]
    if not hasattr(LOCAL, "s"):
        LOCAL.s = requests.Session()                       # 연결 재사용
    for i in range(6):
        if time.monotonic() - START > BUDGET:
            raise OutOfTime
        throttle()
        try:
            r = LOCAL.s.get(API + path, params=params, timeout=(10, 45))
            if r.status_code == 200:
                if raw:
                    return r.content
                j = r.json()
                if j["status"] in ("000", "013"):          # 013 = 자료 없음
                    return j.get("list", [])
                if j["status"] not in ("800", "900"):
                    raise DartError(f"{path}: status {j['status']} {j.get('message')}")
            ERRORS[f"{path} HTTP {r.status_code}"] += 1
        except (requests.RequestException, ValueError) as e:
            ERRORS[f"{path} {type(e).__name__}"] += 1       # 메시지에는 키가 든 URL이 있어 종류만 기록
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
                nm = x["account_nm"].replace(" ", "")
                f, v = ACCOUNTS.get(x["account_nm"].strip()), num(x.get(col + "_amount"))
                if not f and x["sj_div"] in ("IS", "CIS") and "지배" not in nm and "주당" not in nm \
                        and re.search(r"(당기|분기|반기|연결)[^가-힣]*(순|연결순)?(이익|손익|손실)", nm):
                    f = "net_income"                         # 연결당기순이익 등 이름이 다른 경우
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


def collect(kind, keys, fn, state, workers=4):
    """keys 중 아직 없는 것만 받아 state에 채운다. 시간이 다 되면 False."""
    todo = [k for k in keys if f"{kind}|{k}" not in state]
    print(f"{kind}: 전체 {len(keys)}, 남음 {len(todo)}", flush=True)
    done, late, t0 = 0, threading.Event(), time.monotonic()

    def job(k):
        if late.is_set():
            return None
        try:
            return k, fn(k)
        except OutOfTime:
            late.set()
        except DartError as e:              # 한 건이 끝내 실패하면 전체를 멈추고 받은 만큼 저장
            print("중단:", e, flush=True)
            late.set()
    with ThreadPoolExecutor(workers) as ex:
        for r in ex.map(job, todo):
            if r:
                state[f"{kind}|{r[0]}"] = r[1]; done += 1
                if done % (20 if kind != "sh" else 500) == 0:
                    print(f"  {done}건 {time.monotonic() - t0:.0f}초 오류 {dict(ERRORS)}", flush=True)
    print(f"{kind}: {done}건 완료, {time.monotonic() - t0:.0f}초, 오류 {dict(ERRORS)}", flush=True)
    return not late.is_set()


def gather(state):
    if "corps" not in state:
        state["corps"] = corps()
    cs = state["corps"]; ids = sorted(cs)
    print("상장·상장이력 회사", len(cs), flush=True)
    jobs = {f"{y}/{rc}/{i}": (y, rc, ids[i:i + 100])
            for y, rc in [(y, ANNUAL) for y in YEARS] + [(max(YEARS) + 1, Q3)] for i in range(0, len(ids), 100)}

    def fin(k):
        y, rc, c = jobs[k]
        rows = parse_accounts(call("fnlttMultiAcnt.json", corp_code=",".join(c), bsns_year=y, reprt_code=rc))
        return [{"year": y, "report": rc, "stock": cs[r["corp"]][0], "name": cs[r["corp"]][1], **r} for r in rows]
    if not collect("fin", list(jobs), fin, state):
        return None
    rows = [r for k in jobs for r in state["fin|" + k]]
    # 순이익이 빠진 보고서만 넓은 이름 규칙으로 다시 조회
    miss = {}
    for r in rows:
        if r["off"] == 0 and r.get("net_income") is None:
            miss.setdefault(f"{r['year']}/{r['report']}", set()).add(r["corp"])

    def refetch(k):
        y, rc = k.split("/")
        c = sorted(miss[k])
        items = call("fnlttMultiAcnt.json", corp_code=",".join(c), bsns_year=y, reprt_code=rc)
        names = sorted({x["account_nm"] for x in items if x["sj_div"] != "BS"})
        return {"rows": [{"year": int(y), "report": rc, "stock": cs[r["corp"]][0], "name": cs[r["corp"]][1], **r}
                         for r in parse_accounts(items)], "names": names}
    if not collect("fix", sorted(miss), refetch, state):
        return None
    for k in miss:
        new = {(r["corp"], r["year"], r["report"], r["off"]): r for r in state["fix|" + k]["rows"]}
        rows = [new.get((r["corp"], r["year"], r["report"], r["off"]), r) for r in rows]
    keep = set()                    # 2018년 이후 한 번이라도 자기자본 상위에 든 회사만 주식수 조회
    for y in range(2018, max(YEARS) + 1):
        top = sorted((r for r in rows if r["year"] == y and r["report"] == ANNUAL and r["off"] == 0),
                     key=lambda r: -r["equity"])[:UNIVERSE]
        keep |= {r["corp"] for r in top}
    roe = {}
    for r in rows:
        if r["corp"] in keep and r["off"] == 0 and r["report"] == ANNUAL and r["equity"] > 0:
            roe.setdefault(r["corp"], []).append((r.get("net_income") or 0) / r["equity"])
    avg = {c: sum(v) / len(v) for c, v in roe.items()}      # 조건을 통과할 만한 고ROE 회사부터 조회
    want = sorted({f"{r['corp']}/{r['year']}/{r['report']}" for r in rows
                   if r["corp"] in keep and r["off"] == 0 and r["year"] >= 2018},
                  key=lambda k: (-avg.get(k[:k.index("/")], -9), k))

    def sh(k):
        corp, y, rc = k.split("/")
        s = parse_shares(call("stockTotqySttus.json", corp_code=corp, bsns_year=y, reprt_code=rc))
        return {"corp": corp, "stock": cs[corp][0], "year": int(y), "report": rc, **s} if s else {}
    full = collect("sh", want, sh, state, 6)
    return rows, [state["sh|" + k] for k in want if state.get("sh|" + k)], full


def main(out):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    f = out / "state.json.gz"
    state = json.loads(gzip.decompress(f.read_bytes())) if f.exists() else {}
    before = len(state)
    try:
        res = gather(state)
    except OutOfTime:
        res = None
    finally:                        # 오류로 끝나도 받은 만큼 남긴다
        f.write_bytes(gzip.compress(json.dumps(state, ensure_ascii=False).encode()))
    if res:
        write(out / "fin.csv", res[0]); write(out / "shares.csv", res[1])
        if res[2]:
            f.unlink()
        print("완료" if res[2] else "주식수 일부만 완료", "재무 행", len(res[0]), "주식수 행", len(res[1]))
    else:
        print("시간 예산 종료: 중간 저장함. 다시 실행하면 이어받는다", dict(ERRORS))
    if len(state) == before and not (res and res[2]):
        raise DartError("이번 실행에서 받은 것이 없음")


if __name__ == "__main__":
    if not os.environ.get("DART_KEY"):
        sys.exit("DART_KEY 환경변수가 비어 있습니다")
    try:
        main(sys.argv[1])
    except DartError as e:
        sys.exit(f"DART 오류: {e}")
