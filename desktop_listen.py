"""ntfyの通知を受け取り、Windowsのデスクトップにも通知を出す常駐スクリプト。

監視の本体（watch.py）はクラウドで動くので、PCのデスクトップ通知はそのままでは出ない。
このスクリプトがntfyのトピックを購読し、届いた通知を watch.notify_desktop で表示する。

使い方:
  pythonw desktop_listen.py   画面を出さずに常駐（タスクスケジューラからログオン時に起動）
  python desktop_listen.py    動作確認用（受信内容を画面にも表示）

「稼働中」の通知（優先度1）はデスクトップには出さない。
"""
import json
import time
import urllib.request
from pathlib import Path

import watch

LOG_FILE = Path(__file__).resolve().parent / "desktop_listen.log"


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    try:
        print(line)
    except Exception:
        pass  # pythonw では標準出力が無い
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    if not watch.NTFY_TOPIC:
        raise SystemExit("ntfyのトピック名が未設定です（ntfy_topic.txt が必要）")
    last_id = None  # 切断後に再接続したとき、その間に届いた通知を取りこぼさないために使う
    log("起動")
    while True:
        url = f"https://ntfy.sh/{watch.NTFY_TOPIC}/json"
        if last_id:
            url += f"?since={last_id}"
        try:
            with urllib.request.urlopen(url, timeout=120) as res:  # ntfyは約45秒ごとにkeepaliveを送る
                for raw in res:
                    ev = json.loads(raw)
                    if ev.get("event") != "message":
                        continue
                    last_id = ev["id"]
                    title = ev.get("title", "片道GO")
                    pri = ev.get("priority", 3)
                    log(f"受信 優先度{pri}: {title}")
                    if pri <= 1:
                        continue
                    watch.notify_desktop(title, ev.get("message", ""), silent=pri < 4)
        except Exception as e:
            log(f"[接続エラー] {e!r} 30秒後に再接続")
            time.sleep(30)


if __name__ == "__main__":
    main()
