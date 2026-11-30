"""トヨタレンタカー「片道GO!」監視スクリプト

条件に合う便が新しく掲載されたら ntfy（スマホ）と Windows デスクトップ通知で知らせる。
GitHub Actions（本番）とWindowsのタスクスケジューラ（予備）の両方から実行できる。
標準ライブラリのみで動作。

使い方:
  python watch.py            通常実行（新着だけ通知）
  python watch.py --dry-run  通知せず、該当便を画面に表示するだけ
  python watch.py --test     条件を「東京発→静岡/大阪返却・日付不問」に変えて通知の動作確認

環境変数:
  NTFY_TOPIC      ntfyのトピック名（未設定なら ntfy_topic.txt を読む）
  WANT_FROM/WANT_TO  対象の出発日の範囲（YYYY-MM-DD）。すべての条件の日付を置き換える。動作確認で使う
  KATAMICHI_DIR   seen.json / watch.log / history.json の置き場所
"""
import base64
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def _env_date(name, default):
    v = os.environ.get(name)
    return dt.date.fromisoformat(v) if v else default


# ===== 設定（NTFY_TOPIC / WANT_FROM / WANT_TO は環境変数で上書きできる）=====
URL = "https://cp.toyota.jp/rentacar/"
# ntfyのトピック名は環境変数 NTFY_TOPIC、無ければ同じフォルダの ntfy_topic.txt から読む
# （GitHub Actions では Secret から渡す。ntfy_topic.txt はリポジトリに入れない）
_topic_file = Path(__file__).resolve().parent / "ntfy_topic.txt"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC") or (
    _topic_file.read_text(encoding="utf-8").strip() if _topic_file.exists() else "")

# 監視する便の条件。上から順に判定し、最初に合った条件で通知する
#   start:  出発店舗の都道府県
#   from/to: この期間にかかる便を対象にする
#   rules:  返却店舗名に含まれる語 → (優先度, ラベル)。優先度1は最大音量で通知
#   return_area / not_return: 取りこぼし検出用（near_miss）。返却店舗名がrulesに当たらなくても、
#           ページの返却地方番号が return_area に入っていて、店舗名に not_return の語が無ければ
#           「要確認」として音の鳴らない通知を送る。地方番号: 3=関東 4=中部 5=近畿
#   active: False にすると通知の判定から外す（analyze.py の集計には残る）
TRIPS = [
    # ↓ 例です。自分の条件に書き換えてください。条件は何個でも並べられます
    {"name": "例:東京→名古屋",
     "start": ["東京都"],
     "from": dt.date(2027, 1, 8), "to": dt.date(2027, 1, 10),
     "return_area": ["4"],
     "not_return": ["山梨", "長野", "新潟", "富山", "石川", "福井"],
     "rules": [
         (["愛知", "名古屋"], 1, "愛知返却【第1希望】"),
         (["静岡"], 2, "静岡返却【第2希望】"),
         (["岐阜"], 2, "岐阜返却【第2希望】"),
     ]},
    # 京都を条件にするときは「京都」だけだと「東京都」にも当たるので、
    # 「レンタリース京都」のように店名で書く
]
# 動作確認用: 環境変数 WANT_FROM / WANT_TO があれば、すべての条件の期間をそれで置き換える
for _t in TRIPS:
    _t["from"] = _env_date("WANT_FROM", _t["from"])
    _t["to"] = _env_date("WANT_TO", _t["to"])
ACTIVE_TRIPS = [_t for _t in TRIPS if _t.get("active", True)]  # 通知の判定に使う条件
FAIL_LIMIT = 3                                # 取得失敗がこの回数続いたらエラー通知
LABEL_PREFIX = os.environ.get("LABEL_PREFIX", "")  # 通知タイトルの頭に付ける文字（動作確認用）
HEARTBEAT = os.environ.get("HEARTBEAT") == "1"     # 1日1回「稼働中」を通知するか
# ================

BASE = Path(os.environ.get("KATAMICHI_DIR") or Path(__file__).resolve().parent)
BASE.mkdir(parents=True, exist_ok=True)  # 動作確認用の記録先(test_state など)が無くても動くように
STATE_FILE = BASE / "seen.json"
LOG_FILE = BASE / "watch.log"
# 掲載便の履歴（いつ載って、いつ消えたか）。便の出方を後で集計するため（analyze.py）。None なら記録しない
HISTORY_FILE = BASE / "history.json"
JST = dt.timezone(dt.timedelta(hours=9))


def log(msg):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    try:
        print(line)
    except Exception:
        pass


def fetch():
    """一時的な不調に備えて、間を置いて3回まで試す。"""
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8")
        except Exception as e:
            if attempt == 2:
                raise
            log(f"[取得リトライ{attempt + 1}] {e!r}")
            time.sleep(20)


def clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()


def pick(pattern, text):
    m = re.search(pattern, text, re.S)
    return clean(m.group(1)) if m else ""


def parse_period(text):
    """'2027年1月8日 ～ 1月10日' → (date, date)"""
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*[～~〜-]\s*(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日", text)
    if not m:
        return None
    y1, m1, d1, y2, m2, d2 = m.groups()
    start = dt.date(int(y1), int(m1), int(d1))
    y2 = int(y2) if y2 else (start.year + 1 if int(m2) < start.month else start.year)
    return start, dt.date(y2, int(m2), int(d2))


def parse(html):
    items = {}
    for body in re.findall(r'<li class="service-item"(.*?)</li>', html, re.S):
        it = {
            "start": pick(r'shop-start">.*?<p>(.*?)</p>', body),
            "return": pick(r'shop-return">.*?<p>(.*?)</p>', body),
            "period": pick(r'service-item__date">.*?(\d{4}年[^<]*)</p>', body),
            "car": pick(r'car-type">.*?<p>(.*?)</p>', body),
            "cond": pick(r'condition">.*?<p>(.*?)</p>', body),
            "shop": pick(r'reserve-shop">(.*?)</div>', body),
            "tel": pick(r'reserve-tel">(.*?)</div>', body),
            "return_area": pick(r'data-return-area="(\d+)"', body),
            # 受付終了の便はページに残ったまま、この印（画面上の「受付終了」表示）が付く
            "closed": "show-entry-end" in body,
        }
        key = "|".join(it[k] for k in ("start", "return", "car", "period", "tel"))
        items[key] = it  # 出発順・返却順の2リストに同じ便が載っているので重複除去
    return items


def match(it, test=False):
    if test:
        trips = [{"name": "テスト", "start": ["東京都"], "from": None, "to": None,
                  "rules": [(["静岡"], 1, "静岡返却"), (["大阪"], 2, "大阪返却")]}]
    else:
        trips = ACTIVE_TRIPS
    p = parse_period(it["period"])
    for t in trips:
        if t["from"] is not None and not (p and p[0] <= t["to"] and p[1] >= t["from"]):
            continue
        if not any(pref in it["start"] for pref in t["start"]):
            continue
        for words, rank, label in t["rules"]:
            if any(w in it["return"] for w in words):
                return rank, f"{t['name']}:{label}"
    return None


def near_miss(it):
    """条件(rules)には当たらなかったが、出発店舗・日付・返却地方から見て対象かもしれない便。
    返却店舗の名前が想定と違っていて取りこぼすのを防ぐ。該当すれば条件の名前を返す"""
    if match(it):
        return None
    p = parse_period(it["period"])
    for t in ACTIVE_TRIPS:
        if not (p and p[0] <= t["to"] and p[1] >= t["from"]):
            continue
        if not any(pref in it["start"] for pref in t["start"]):
            continue
        if it.get("return_area") in t["return_area"] and not any(w in it["return"] for w in t["not_return"]):
            return t["name"]
    return None


def trips_summary():
    return " / ".join(f"{t['name']} {t['from']:%m/%d}〜{t['to']:%m/%d}" for t in ACTIVE_TRIPS) or "なし（すべて停止中。掲載履歴の記録だけ続けている）"


def notify_ntfy(title, message, tel, priority):
    if not NTFY_TOPIC:
        raise RuntimeError("ntfyのトピック名が未設定（環境変数 NTFY_TOPIC か ntfy_topic.txt が必要）")
    payload = {
        "topic": NTFY_TOPIC,
        "title": title,
        "message": message,
        "priority": priority,
        "tags": ["red_car"],
        "click": URL,
    }
    if tel:
        payload["actions"] = [{"action": "view", "label": f"電話する {tel}", "url": "tel:" + tel.replace("-", "")}]
    req = urllib.request.Request(
        "https://ntfy.sh/", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=30).read()


def notify_desktop(title, message, silent=True):
    if sys.platform != "win32":
        return  # クラウド(Linux)ではデスクトップ通知は無いので何もしない
    esc = lambda s: (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                     .replace('"', "&quot;").replace("'", "''"))
    ps = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast scenario="reminder" activationType="protocol" launch="{URL}"><visual><binding template="ToastGeneric"><text>{esc(title)}</text><text>{esc(message)}</text></binding></visual><actions><action content="ページを開く" activationType="protocol" arguments="{URL}"/><action content="閉じる" activationType="system" arguments="dismiss"/></actions>{'<audio silent="true"/>' if silent else '<audio src="ms-winsoundevent:Notification.Looping.Alarm" loop="false"/>'}</toast>')
$app = '{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                   check=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def send(title, message, tel="", priority=4):
    for name, fn in (("ntfy", lambda: notify_ntfy(title, message, tel, priority)),
                     ("desktop", lambda: notify_desktop(title, message))):
        try:
            fn()
        except Exception as e:
            log(f"[{name}通知失敗] {e!r}")


def record_history(items):
    """掲載中の便を履歴に記録する。新しく載った便は first、受付終了になった便は closed、
    載らなくなった便は gone に日時(JST)を入れる。
    変化があったときだけ書き込む（毎回書くと15分ごとにコミットが増えるため）。"""
    if HISTORY_FILE is None:
        return
    hist = json.loads(HISTORY_FILE.read_text(encoding="utf-8")) if HISTORY_FILE.exists() else {}
    now = dt.datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    changed = False
    for key, it in items.items():
        h = hist.get(key)
        if h is None:
            hist[key] = {"start": it["start"], "return": it["return"], "period": it["period"],
                         "car": it["car"], "first": now, "closed": now if it["closed"] else None,
                         "gone": None}
            changed = True
            continue
        if h["gone"] is not None:  # 一度消えて再掲載された
            h["gone"] = None
            changed = True
        if it["closed"] and not h.get("closed"):
            h["closed"] = now
            changed = True
        elif not it["closed"] and h.get("closed"):  # 受付が再開された
            h["closed"] = None
            changed = True
    for key, h in hist.items():
        if h["gone"] is None and key not in items:
            h["gone"] = now
            changed = True
    if changed:
        HISTORY_FILE.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    test = "--test" in sys.argv
    dry = "--dry-run" in sys.argv
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {"seen": [], "error_notified": False}

    try:
        items = parse(fetch())
        if not items:
            raise RuntimeError("便が1件も読み取れませんでした（ページ構成が変わった可能性）")
    except Exception as e:
        # サイトの一時的な不調で毎回鳴らないよう、FAIL_LIMIT回続けて失敗したときだけ通知する
        state["fail_count"] = state.get("fail_count", 0) + 1
        log(f"[取得失敗 {state['fail_count']}回連続] {e!r}")
        if state["fail_count"] >= FAIL_LIMIT and not state.get("error_notified") and not dry:
            send("片道GO監視: エラー",
                 f"{state['fail_count']}回続けてページの取得/解析に失敗しました。手動で確認してください。\n{e}",
                 priority=3)
            state["error_notified"] = True
        if not dry:
            STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        return
    state["error_notified"] = False
    state["fail_count"] = 0
    if not test and not dry:
        record_history(items)

    # 受付終了の便は予約できないので、条件の判定・通知・件数の対象から外す
    open_items = {k: it for k, it in items.items() if not it["closed"]}
    hits = sorted(((m, k, it) for k, it in open_items.items() if (m := match(it, test))), key=lambda x: x[0][0])
    seen = set(state["seen"])
    new = [(m, k, it) for m, k, it in hits if test or k not in seen]
    misses = [] if test else [(n, k, it) for k, it in open_items.items() if (n := near_miss(it)) and k not in seen]
    log(f"掲載{len(items)}件（受付中{len(open_items)}件） / 条件一致{len(hits)}件 / 新着{len(new)}件 / 要確認の新着{len(misses)}件")

    # 取りこぼしの保険。返却店舗名が条件の語に当たらなかった便を、音の鳴らない通知で知らせる
    for name, key, it in misses:
        title = f"片道GO {LABEL_PREFIX}要確認: {name}の候補"
        msg = (f"返却店舗の名前が条件に無い便です。対象なら watch.py の rules に追加してください。\n"
               f"{it['start']}\n→ {it['return']}\n期間: {it['period']}\n"
               f"車種: {it['car']}（{it['cond']}）\n電話: {it['shop']} {it['tel']}")
        log(f"{title}\n{msg}")
        if dry:
            continue
        send(title, msg, it["tel"], priority=2)
        seen.add(key)

    for (rank, label), key, it in new:
        title = f"片道GO {LABEL_PREFIX}{label}"
        msg = (f"{it['start']}\n→ {it['return']}\n期間: {it['period']}\n"
               f"車種: {it['car']}（{it['cond']}）\n電話: {it['shop']} {it['tel']}")
        log(f"{title}\n{msg}")
        if dry:
            continue
        send(title, msg, it["tel"], priority=5 if rank == 1 else 4)
        if test:
            break  # テストは1件だけ通知
        seen.add(key)

    # 1日1回だけ「動いています」を知らせる（音の鳴らない最低優先度）。
    # 通知が来ない状態が、正常なのか故障なのか判別できるようにするため。
    today = dt.date.today().isoformat()
    if HEARTBEAT and not dry and not test and state.get("heartbeat_date") != today:
        log("稼働中の通知を送信")
        send("片道GO監視 稼働中",
             f"監視は動いています（掲載{len(items)}件・受付中{len(open_items)}件 / 受付中の条件一致{len(hits)}件）。\n"
             f"対象: {trips_summary()}",
             priority=1)
        state["heartbeat_date"] = today

    if not test and not dry:
        state["seen"] = sorted(seen)
        STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
