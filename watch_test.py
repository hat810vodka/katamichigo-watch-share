"""本番(watch.py)と同じ処理・同じ出発/返却条件で、日付だけ「今日〜2日後」にしたテスト版。
通知済み記録とログは本番と分けている（seen_test.json / watch_test.log）。
"""
import datetime as dt

import watch

for t in watch.TRIPS:
    t["from"] = dt.date.today()
    t["to"] = t["from"] + dt.timedelta(days=2)
    t["name"] = "[テスト]" + t["name"]
watch.STATE_FILE = watch.BASE / "seen_test.json"
watch.LOG_FILE = watch.BASE / "watch_test.log"
watch.HISTORY_FILE = None  # 掲載履歴は本番だけが記録する

if __name__ == "__main__":
    watch.main()
