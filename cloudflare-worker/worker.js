/**
 * cloudflare-worker/worker.js
 *
 * 100% Zero-Card Serverless Telegram Callback Relay + Precision Cron Dispatcher
 * for AutoGram Cloud Engine.
 *
 * Runs on Cloudflare Workers Free Tier (uses exact 3 Cron Triggers limit per worker):
 *   1) "47 22 * * *"            -> 04:17 AM IST: Off-peak pre-render (all 12 daily videos)
 *   2) "30 1,6,12,15,16 * * *"  -> Exact IST batch notifications & 10 PM digest:
 *        - 01:30 UTC (07:00 AM IST): Morning Batch Notify (3 niches)
 *        - 06:30 UTC (12:00 PM IST): Midday Whiteboard Notify (3 niches)
 *        - 12:30 UTC (06:00 PM IST): Evening Batch Notify (3 niches)
 *        - 15:30 UTC (09:00 PM IST): Night Batch Notify (3 niches)
 *        - 16:30 UTC (10:00 PM IST): Daily Engagement & Comment Digest
 *   3) "5,35 * * * *"           -> Every 30 min:
 *        - 00:35 UTC (06:05 AM IST): Backup pre-render check (--skip-if-exists)
 *        - Every :05 and :35: 30-min post-Telegram auto-publish check
 *
 * Telegram Inline Button Relay (POST):
 *   [✅ Approve & Publish] -> "approve:<row_id>"
 *   [🔄 Regenerate]        -> "regen:<row_id>"
 *   [❌ Reject]            -> "reject:<row_id>"
 *
 * Environment Variables to set in Cloudflare Worker Settings:
 *   TELEGRAM_BOT_TOKEN : Bot token from @BotFather
 *   TELEGRAM_CHAT_ID   : Numeric ID from @userinfobot
 *   GITHUB_PAT         : GitHub Personal Access Token (classic or fine-grained with 'repo' / 'actions:write' scope)
 *   GITHUB_OWNER       : Your GitHub username (e.g. "sandydexplorer")
 *   GITHUB_REPO        : Your repository name (e.g. "autogram-cloud-engine")
 */

export default {
  async fetch(request, env) {
    if (request.method !== "POST") {
      return new Response("AutoGram Telegram & Cron Relay OK", { status: 200 });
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
      const result = await dispatchGitHub(env, "telegram_action", {
        action: action,
        row_id: rowId
      });

      if (!result.ok) {
        return new Response(`GitHub dispatch failed: ${result.error}`, { status: 500 });
      }

      return new Response("Action Dispatched Successfully", { status: 200 });
    } catch (err) {
      console.error("Relay worker exception:", err);
      return new Response(`Worker Error: ${err.message}`, { status: 500 });
    }
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(handleScheduledCron(event, env));
  }
};

/**
 * Routes Cloudflare Cron Triggers directly to instant GitHub Actions repository_dispatch events
 * (bypasses GitHub's delayed native cron queue so workflows start within ~2-5 seconds).
 */
async function handleScheduledCron(event, env) {
  const cron = event.cron || "";
  const scheduledDate = new Date(event.scheduledTime || Date.now());
  const utcHour = scheduledDate.getUTCHours();
  const utcMinute = scheduledDate.getUTCMinutes();

  console.log(`[CRON] Triggered '${cron}' at UTC ${utcHour}:${String(utcMinute).padStart(2, "0")}`);

  try {
    if (cron === "47 22 * * *") {
      await dispatchGitHub(env, "prerender_batch", { trigger: "primary_0417_ist" });
      return;
    }

    if (cron === "30 1,6,12,15,16 * * *") {
      const slotByUtcHour = {
        1: "morning",
        6: "midday",
        12: "evening",
        15: "night"
      };

      if (utcHour in slotByUtcHour) {
        await dispatchGitHub(env, "notify_batch", { slot: slotByUtcHour[utcHour] });
      } else if (utcHour === 16) {
        await dispatchGitHub(env, "engagement_digest", {});
      } else {
        console.warn(`[CRON] Unexpected UTC hour ${utcHour} for 30-min trigger.`);
      }
      return;
    }

    if (cron === "5,35 * * * *") {
      // 00:35 UTC = 06:05 AM IST backup pre-render check (idempotent --skip-if-exists)
      if (utcHour === 0 && utcMinute === 35) {
        await dispatchGitHub(env, "prerender_batch", { trigger: "backup_0605_ist" });
      }
      // Run 30-minute review timer check
      await dispatchGitHub(env, "autopublish_check", { grace_minutes: "30" });
      return;
    }

    console.warn(`[CRON] Unhandled cron expression '${cron}'; running autopublish_check fallback.`);
    await dispatchGitHub(env, "autopublish_check", { grace_minutes: "30" });
  } catch (err) {
    console.error(`[CRON] Scheduled dispatch error for '${cron}':`, err);
  }
}

/**
 * Shared helper to dispatch GitHub Actions repository_dispatch events.
 */
async function dispatchGitHub(env, eventType, clientPayload = {}) {
  const ghUrl = `https://api.github.com/repos/${env.GITHUB_OWNER}/${env.GITHUB_REPO}/dispatches`;
  const ghPayload = {
    event_type: eventType,
    client_payload: clientPayload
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
    console.error(`GitHub Dispatch Error (${eventType}):`, errText);
    return { ok: false, error: errText };
  }

  console.log(`Dispatched GitHub event '${eventType}' with payload:`, JSON.stringify(clientPayload));
  return { ok: true };
}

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
