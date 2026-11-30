"""掲載履歴(history.json)から、片道GOの便の出方を集計する。

使い方:
  python analyze.py                watch.py の TRIPS の条件に合う区間の便を集計
  python analyze.py 2027-01-09     その日に出発できた便だけに絞る

表示の見方:
  出発期間  … その便で出発できる日の範囲（ページの表示そのまま）
  掲載      … 最初に見つけた日時（JST）。「記録開始時」は記録を始めた時点で既に載っていた便
  受付終了  … 「受付終了」になった日時
  消えた    … 掲載から消えた日時
  出発期間の最終日より前に受付終了になった（または消えた）便は、誰かが予約した可能性が高い
"""
import datetime as dt
import json
import sys

import watch


def route(h):
    """どの条件の区間か（日付は見ない）。合わなければ None"""
    for t in watch.TRIPS:
        if any(p in h["start"] for p in t["start"]):
            for words, rank, label in t["rules"]:
                if any(w in h["return"] for w in words):
                    return t["name"], label
    return None


def main():
    if not watch.HISTORY_FILE.exists():
        print("history.json がまだありません")
        return
    hist = json.loads(watch.HISTORY_FILE.read_text(encoding="utf-8"))
    day = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else None
    start_rec = min(h["first"] for h in hist.values())
    print(f"記録: {len(hist)}件（{start_rec} 〜）")

    for t in watch.TRIPS:
        rows = []
        for h in hist.values():
            r = route(h)
            p = watch.parse_period(h["period"])
            if not r or r[0] != t["name"] or not p:
                continue
            if day and not (p[0] <= day <= p[1]):
                continue
            rows.append((p, r[1], h))
        rows.sort(key=lambda x: (x[0][0], x[2]["first"]))
        print(f"\n== {t['name']}（{len(rows)}件）")
        early = 0
        for p, label, h in rows:
            first = "記録開始時" if h["first"] == start_rec else h["first"]
            closed = h.get("closed") or "-"
            gone = h["gone"] or "掲載中"
            end = h.get("closed") or h["gone"]
            mark = ""
            if end and dt.date.fromisoformat(end[:10]) < p[1]:
                mark = " ←期限前に終了"
                early += 1
            print(f"  出発 {p[0]:%m/%d}〜{p[1]:%m/%d} | {label} | 掲載 {first} | 受付終了 {closed}"
                  f" | 消えた {gone}{mark}"
                  f" | {h['start'][:20]}")
        if rows:
            print(f"  期限前に終了した便:{early}/{len(rows)}件")


if __name__ == "__main__":
    main()
