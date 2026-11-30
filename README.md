# 片道GO監視（共有用）

トヨタレンタカー [片道GO!](https://cp.toyota.jp/rentacar/) の掲載ページを数分おきに見張り、条件に合う便が新しく載ったら [ntfy](https://ntfy.sh/) でスマホに通知する仕組みです。片道GO!は電話予約のみなので、通知が来たら自分で店舗に電話します。

Claude Code 講座の受講者向けに、実際に使ったものから個人の条件と履歴を抜いて共有しています。コードはすべて Claude Code で書きました。片道GO!以外でも、「ページを見張って、変化があったら知らせる」用途ならこの形をそのまま使えます。

## 構成

```
Cloudflare Workers の Cron Trigger（昼5分ごと・夜1時間ごと）
        ↓ workflow_dispatch で起動
GitHub Actions の「片道GO監視」ワークフロー → watch.py
        ↓ 新しい便だけ
      ntfy → スマホ（と、PCで desktop_listen.py を常駐させればデスクトップ）
```

| ファイル | 役割 |
|---|---|
| `watch.py` | 本体。ページを取得し、条件に合う新しい便を通知する。標準ライブラリだけで動く |
| `.github/workflows/watch.yml` | GitHub Actions で `watch.py` を動かし、通知済みの記録を書き戻す |
| `worker/` | Cloudflare Workers。決まった時間に GitHub のワークフローを起動するだけ |
| `analyze.py` | 掲載履歴（`history.json`）から、便がいつ載っていつ消えたかを一覧にする |
| `watch_test.py` | 日付だけ「今日〜2日後」に変えて、手元で動作確認する |
| `desktop_listen.py` | ntfy の通知を受け取って Windows のデスクトップ通知に出す（任意） |

### なぜこの形なのか（実際に試して分かったこと）

- **GitHub のスケジュール実行（`schedule:` の cron）は当てにならない。** 作ったばかりの非公開リポジトリでは、15分間隔・5分間隔のどちらも4時間以上動きませんでした。そこで時間どおりに動く Cloudflare の Cron を目覚ましにしています
- **Cloudflare Workers から ntfy.sh へは送れない。** `522` エラーになります。ntfy.sh 自体が Cloudflare の配下にあるためです。そこで Cloudflare は起動役だけにして、判定と通知は GitHub 側で行います

## 自分用に動かす手順

前提: GitHub と Cloudflare のアカウント（どちらも無料プランで足ります）、Node.js（`npx wrangler` 用）、Python 3。

1. **このリポジトリを自分のアカウントに複製する。** フォークではなく、新しい**非公開**リポジトリにコードをコピーするのがおすすめです（通知済みの記録が書き戻されるため）
2. **ntfy のトピック名を決める。** 他人に推測されない長いランダムな文字列にします。トピック名を知っている人は誰でもそこに通知を送れるからです。スマホに ntfy アプリを入れて、そのトピックを購読します
3. **GitHub の Secrets に `NTFY_TOPIC` を登録する。**（Settings → Secrets and variables → Actions）
4. **条件を書く。** `watch.py` の先頭の `TRIPS` を自分の条件に書き換えます。今入っているのは例です
5. **手元で確かめる。** `ntfy_topic.txt` にトピック名を書いて（gitignore 済み）、`python watch.py --dry-run` で条件に合う便が表示されるか見ます。`python watch.py --test` で通知が1件届くことも確かめられます
6. **起動用のトークンを作る。** GitHub の fine-grained personal access token で、対象をこのリポジトリだけ、権限を Actions の Read and write だけにします。有効期限も付けておきます
7. **Worker を設定してデプロイする。** `worker/wrangler.toml` の `REPO` と `WATCH_FROM` / `WATCH_TO`（監視する期間）を書き換え、次を実行します

   ```
   cd worker
   npx wrangler login
   npx wrangler secret put GITHUB_TOKEN
   npx wrangler deploy
   ```

8. **本番の前に、実際に何回動いたかを確かめる。** GitHub の Actions タブで実行の一覧を見ます。ワークフローを手で動かすときは、`want_from` / `want_to` に今日の日付、`label` に `[テスト]`、`state_dir` に `test_state` を入れると、本番の記録を汚さずに試せます

## 運用の仕組み

- **同じ便は二度通知しない**：通知した便は `seen.json` に記録し、実行のたびにリポジトリへ書き戻します。動作確認では「1回目に通知が来て、2回目は来ない」ことまで確かめてください
- **受付終了の便は外す**：予約済みの便も「受付終了」の表示付きでページに残るので、判定から外しています
- **取りこぼしの保険**：出発店舗と日付は合うのに、返却店舗名が条件の語に当たらなかった便は「要確認」として音なしで通知します。対象の便だったら `rules` に語を足します
- **稼働確認**：1日1回、音なしの「稼働中」通知が届きます。これが来なくなったら監視が止まっています
- **エラー通知**：ページの取得が3回続けて失敗したときだけ通知します
- **掲載履歴**：全部の便について、いつ載って、いつ受付終了になり、いつ消えたかを `history.json` に残します。`python analyze.py` で一覧にでき、監視の間隔を決める材料になります

## 止め方

監視が要らなくなったら、次の3つを片付けます。

1. `worker/wrangler.toml` の `crons` を `[]` にして `npx wrangler deploy`（Worker を削除してもよい）
2. GitHub の Actions タブで「片道GO監視」ワークフローを無効にする
3. 起動用のトークンを GitHub の設定から削除し、Worker の Secret も `npx wrangler secret delete GITHUB_TOKEN` で消す

`WATCH_FROM` / `WATCH_TO` の期間外は Cron が動いても何もしないので、止め忘れても相手のサイトにアクセスし続けることはありません。

## 注意

- ページの HTML の構造に合わせて読み取っているので、サイトの作りが変わると動かなくなります（その場合は「便が1件も読み取れません」というエラー通知が来ます）
- 相手のサイトの利用規約を確認し、アクセスは必要な頻度に抑えてください。このコードは1回の実行でページを1枚取得するだけです
- GitHub Actions・Cloudflare Workers の無料枠や仕様は変わることがあります
