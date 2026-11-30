/**
 * 片道GO監視の「目覚まし」(Cloudflare Workers 版)
 *
 * GitHubのスケジュール実行(cron)は動かないことが分かったため、時間どおりに動く
 * Cloudflare の Cron Trigger から GitHub Actions のワークフローを起動する。
 * 実際のページ解析・通知は GitHub 側の watch.py が行う（Cloudflare から
 * ntfy.sh へは接続できない: 522）。
 *
 * 必要な設定:
 *   secret GITHUB_TOKEN  対象リポジトリの Actions:write 権限を持つトークン
 *   vars   WATCH_FROM / WATCH_TO  監視する期間（YYYYMMDD、日本時間）
 *   vars   WANT_FROM / WANT_TO    対象の出発日（YYYY-MM-DD、省略時はGitHub側の既定値）
 *   vars   REPO                   起動するリポジトリ（例: your-name/katamichigo-watch）
 *   vars   WORKFLOW               起動するワークフローのファイル名
 */

const DEFAULT_WORKFLOW = "watch.yml";

function jstToday() {
  const s = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(new Date());
  return Number(s.replaceAll("-", ""));
}

async function dispatch(env) {
  const workflow = env.WORKFLOW || DEFAULT_WORKFLOW;
  const inputs = {};
  if (env.WANT_FROM) inputs.want_from = env.WANT_FROM;
  if (env.WANT_TO) inputs.want_to = env.WANT_TO;
  if (env.LABEL) inputs.label = env.LABEL;
  if (env.STATE_DIR) inputs.state_dir = env.STATE_DIR;

  const r = await fetch(
    `https://api.github.com/repos/${env.REPO}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "katamichigo-watch-worker",  // GitHubはUA必須
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref: "main", inputs }),
    });
  // 成功時は 204 No Content
  if (r.status !== 204) throw new Error(`GitHub API ${r.status}: ${(await r.text()).slice(0, 200)}`);
  return `${workflow} を起動しました（${JSON.stringify(inputs)}）`;
}

export default {
  async scheduled(event, env) {
    const today = jstToday();
    const from = Number(env.WATCH_FROM || 0);
    const to = Number(env.WATCH_TO || 0);
    if (today < from || today > to) {
      console.log(`監視期間外（${today}）なので何もしない`);
      return;
    }
    try {
      console.log(await dispatch(env));
    } catch (e) {
      console.log(`起動失敗: ${e}`);
      throw e;  // Cloudflare側にエラーとして記録させる
    }
  },

  // 手動確認用（ローカルの wrangler dev から叩く。公開URLは作っていない）
  async fetch(request, env) {
    const u = new URL(request.url);
    if (u.pathname === "/diag") {
      const t0 = Date.now();
      const r = await fetch("https://api.github.com/zen", {
        headers: { "User-Agent": "katamichigo-watch-worker" },
      });
      return new Response(`GitHub API → ${r.status} (${Date.now() - t0}ms)\n今日(JST)=${jstToday()}\n`);
    }
    if (u.pathname === "/run") {
      try {
        return new Response((await dispatch(env)) + "\n");
      } catch (e) {
        return new Response(`失敗: ${e}\n`, { status: 500 });
      }
    }
    return new Response("not found", { status: 404 });
  },
};
