/**
 * cloudflare-worker/worker.js
 *
 * 100% Zero-Card Serverless Telegram Callback Relay for AutoGram Cloud Engine.
 * - Runs on Cloudflare Workers Free Tier (no credit card required).
 * - Receives callback_query from Telegram when operator taps:
 *     [✅ Approve & Publish] -> "approve:<row_id>"
 *     [🔄 Regenerate]        -> "regen:<row_id>"
 *     [❌ Reject]            -> "reject:<row_id>"
 * - Verifies TELEGRAM_CHAT_ID for security.
 * - Immediately answers Telegram callbackQuery ("⏳ Processing...").
 * - Dispatches GitHub Actions repository_dispatch event to trigger 02_publish_handler.yml.
 *
 * Environment Variables to set in Cloudflare Worker Settings:
 *   TELEGRAM_BOT_TOKEN : Bot token from @BotFather
 *   TELEGRAM_CHAT_ID   : Numeric ID from @userinfobot
 *   GITHUB_PAT         : GitHub Personal Access Token (classic or fine-grained with 'repo' scope)
 *   GITHUB_OWNER       : Your GitHub username (e.g. "octocat")
 *   GITHUB_REPO        : Your repository name (e.g. "autogram-cloud-engine")
 */

export default {
  async fetch(request, env) {
    if (request.method !== "POST") {
      return new Response("AutoGram Telegram Relay OK", { status: 200 });
    }

    try {
      const update = await request.json();

      // Only handle callback_query (inline button taps)
      if (!update.callback_query) {
        return new Response("Ignored non-callback update", { status: 200 });
      }

      const cb = update.callback_query;
      const callbackId = cb.id;
      const fromId = String(cb.from?.id || "");
      const data = cb.data || "";

      // 1. Security Check: Only allow authorized Telegram Chat ID
      const authorizedChatId = String(env.TELEGRAM_CHAT_ID || "").trim();
      if (authorizedChatId && fromId !== authorizedChatId) {
        await answerCallback(env.TELEGRAM_BOT_TOKEN, callbackId, "⛔ Unauthorized user.");
        return new Response("Unauthorized", { status: 403 });
      }

      // 2. Parse callback data format: "<action>:<row_id>"
      const [action, ...rowIdParts] = data.split(":");
      const rowId = rowIdParts.join(":");

      if (!action || !rowId) {
        await answerCallback(env.TELEGRAM_BOT_TOKEN, callbackId, "⚠️ Invalid callback payload.");
        return new Response("Invalid Payload", { status: 400 });
      }

      // 3. Immediately answer Telegram UI to dismiss loading spinner
      const actionLabels = {
        approve: "✅ Publishing to Reels & Shorts...",
        regen: "🔄 Regenerating new script & video...",
        reject: "❌ Discarding & purging media..."
      };
      const alertText = actionLabels[action] || `⏳ Processing ${action}...`;
      await answerCallback(env.TELEGRAM_BOT_TOKEN, callbackId, alertText);

      // 4. Trigger GitHub Actions repository_dispatch
      const ghUrl = `https://api.github.com/repos/${env.GITHUB_OWNER}/${env.GITHUB_REPO}/dispatches`;
      const ghPayload = {
        event_type: "telegram_action",
        client_payload: {
          action: action,
          row_id: rowId
        }
      };

      const ghResponse = await fetch(ghUrl, {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${env.GITHUB_PAT}`,
          "Accept": "application/vnd.github.v3+json",
          "User-Agent": "AutoGram-Cloudflare-Relay",
          "Content-Type": "application/json"
        },
        body: JSON.stringify(ghPayload)
      });

      if (!ghResponse.ok) {
        const errText = await ghResponse.text();
        console.error("GitHub Dispatch Error:", errText);
        return new Response(`GitHub dispatch failed: ${errText}`, { status: 500 });
      }

      return new Response("Action Dispatched Successfully", { status: 200 });
    } catch (err) {
      console.error("Relay worker exception:", err);
      return new Response(`Worker Error: ${err.message}`, { status: 500 });
    }
  }
};

/**
 * Helper to answer Telegram callback query so mobile button responds instantly.
 */
async function answerCallback(botToken, callbackQueryId, text) {
  if (!botToken || !callbackQueryId) return;
  const url = `https://api.telegram.org/bot${botToken}/answerCallbackQuery`;
  try {
    await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        callback_query_id: callbackQueryId,
        text: text,
        show_alert: false
      })
    });
  } catch (e) {
    console.error("Error answering callback query:", e);
  }
}
