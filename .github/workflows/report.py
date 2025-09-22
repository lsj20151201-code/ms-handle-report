import os, requests, datetime as dt, smtplib
from email.mime.text import MIMEText

KST = dt.timezone(dt.timedelta(hours=9))
today = dt.datetime.now(KST).date()

# DART 연결 테스트 (일단 프레임)
key = os.environ.get("DART_KEY","")
r = requests.get("https://opendart.fss.or.kr/api/list.json",
                 params={"crtfc_key": key, "page_no":1, "page_count":10,
                         "bgn_de": (today-dt.timedelta(days=7)).strftime("%Y%m%d"),
                         "end_de": today.strftime("%Y%m%d")}, timeout=20)
dart_ok = (r.status_code==200 and r.json().get("status")=="000")

text = f"""[MagicSplit Handle-Run] {today} 07:30 KST
Universe: KOSPI 거래대금 Top20(1M).
Rule: Cup&Handle handle-start + Price>Anchored-VWAP + RVOL>1 + Overheated short-selling 제외.
DART 연결: {'OK' if dart_ok else 'FAIL'}
(초기 버전: 프레임 발송)"""

def send_email(msg):
    user, pw = os.environ.get("MAIL_USER"), os.environ.get("MAIL_PASS")
    if not user or not pw: return False
    m = MIMEText(msg, _charset="utf-8"); m["Subject"]=f"MS Handle-Run {today}"
    m["From"]=user; m["To"]=user
    with smtplib.SMTP_SSL("smtp.gmail.com",465) as s:
        s.login(user,pw); s.sendmail(user,[user],m.as_string())
    return True

def send_tg(msg):
    tok, cid = os.environ.get("TG_TOKEN"), os.environ.get("TG_CHAT_ID")
    if not tok or not cid: return False
    requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                  data={"chat_id":cid,"text":msg}, timeout=20)
    return True

print("sent:", send_email(text) or send_tg(text))
