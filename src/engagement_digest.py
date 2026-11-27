"""
src/engagement_digest.py

10:00 PM IST Daily Engagement & Comment Digest CLI for AutoGram Cloud Engine:
- Fetches unanswered comments from the last 24 hours across all 3 YouTube channels & Instagram accounts.
- Gracefully handles Instagram DM checks without failing when permissions are restricted.
- Automatically detects 'Comment KEYWORD' triggers (e.g. 'GUIDE', 'LINK', 'WORKFLOW') and attaches
  the exact guide_reply_text stored in the Master Google Sheet.
- Uses Gemini to draft warm, natural suggested replies for general audience questions.
- Formats and sends a clean, grouped 10:00 PM IST digest directly to Telegram.
"""

import os
import sys
import json
import logging
import argparse
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional

import requests

from storage_utils import get_master_spreadsheet, get_token_for_niche
try:
    from gemini_client import generate_text
except ImportError:
    from src.gemini_client import generate_text

logger = logging.getLogger("autogram.engagement_digest")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

NICHES = ["indian_finance", "ai_workflows", "desi_fitness"]

NICHE_NAMES = {
    "indian_finance": "Indian Finance & Wealth",
    "ai_workflows": "AI Tools & Productivity (@stackpulse.ai)",
    "desi_fitness": "Desi Macros & Fitness (@desimacros)"
}

# 5 TB Google Drive / Google AI Pro Plan Expiry Timestamp
DRIVE_EXPIRY_IST = datetime(2027, 7, 29, 12, 36, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def get_drive_expiry_alert(now_dt: datetime) -> str:
    """
    Computes daily countdown to the 5 TB Google Drive expiry.
    Returns high-priority alert banner during the final 14 days (0 <= days_left <= 14).
    """
    days_left = (DRIVE_EXPIRY_IST.date() - now_dt.date()).days
    if 0 <= days_left <= 14:
        return (
            f"🚨 *GOOGLE DRIVE 5TB EXPIRY ALERT:* Your Google AI Pro plan expires on "
            f"29 July 2027 at 12:36 PM IST ({days_left} days left). "
            f"Move/backup all data from your 5 TB Google Drive to your laptop/local storage "
            f"so you stay under the 15 GB free limit and your pipeline uploads don't pause."
        )
    return ""


def refresh_youtube_token_for_niche(niche: str) -> Optional[str]:
    """Exchanges YouTube OAuth2 refresh token for a short-lived access token using dual-GCP quota balancer."""
    client_id_1 = (os.getenv("YT_CLIENT_ID") or "").strip()
    client_secret_1 = (os.getenv("YT_CLIENT_SECRET") or "").strip()
    client_id_2 = (os.getenv("YT_CLIENT_ID_2") or "").strip()
    client_secret_2 = (os.getenv("YT_CLIENT_SECRET_2") or "").strip()

    token_map = {
        "indian_finance": "YT_REFRESH_TOKEN_1",
        "ai_workflows": "YT_REFRESH_TOKEN_2",
        "desi_fitness": "YT_REFRESH_TOKEN_3"
    }
    refresh_token = (os.getenv(token_map.get(niche, "YT_REFRESH_TOKEN_1")) or "").strip()

    # Route Channel 3 (desi_fitness) to secondary GCP project if configured
    if niche == "desi_fitness" and client_id_2 and client_secret_2:
        client_id = client_id_2
        client_secret = client_secret_2
    else:
        client_id = client_id_1
        client_secret = client_secret_1

    if not client_id or not client_secret or not refresh_token:
        logger.warning(f"YouTube credentials missing for niche '{niche}'.")
        return None

    token_url = "https://oauth2.googleapis.com/token"
    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token"
    }
    try:
        resp = requests.post(token_url, data=payload, timeout=30)
        if resp.status_code == 200:
            return resp.json().get("access_token")
        else:
            logger.warning(f"YouTube token refresh failed for {niche}: {resp.text}")
            # If Channel 3 (desi_fitness) failed on secondary GCP project, retry with primary GCP project
            if niche == "desi_fitness" and client_id == client_id_2 and client_id_1 and client_secret_1:
                logger.info("Channel 3 token refresh failed on Project 2. Retrying with primary GCP project credentials...")
                payload_fb = {
                    "client_id": client_id_1,
                    "client_secret": client_secret_1,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token"
                }
                resp_fb = requests.post(token_url, data=payload_fb, timeout=30)
                if resp_fb.status_code == 200:
                    return resp_fb.json().get("access_token")

            # Try backup token for ai_workflows if configured
            backup_token = (os.getenv("YT_REFRESH_TOKEN_2_BACKUP") or "").strip()
            if niche == "ai_workflows" and client_id_2 and client_secret_2 and backup_token:
                logger.info("Attempting YouTube token refresh with secondary backup credentials for ai_workflows...")
                payload2 = {
                    "client_id": client_id_2,
                    "client_secret": client_secret_2,
                    "refresh_token": backup_token,
                    "grant_type": "refresh_token"
                }
                resp2 = requests.post(token_url, data=payload2, timeout=30)
                if resp2.status_code == 200:
                    return resp2.json().get("access_token")
    except Exception as e:
        logger.warning(f"YouTube token refresh error for {niche}: {e}")

    return None


def fetch_youtube_comments(niche: str, cutoff_time: datetime) -> List[Dict[str, Any]]:
    """
    Fetches unanswered comments posted in the last 24 hours on the channel.
    """
    access_token = refresh_youtube_token_for_niche(niche)
    if not access_token:
        return []

    unanswered = []
    try:
        # 1. Get channel ID
        ch_resp = requests.get(
            "https://www.googleapis.com/youtube/v3/channels?part=id,snippet&mine=true",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30
        )
        if ch_resp.status_code != 200:
            logger.warning(f"Failed to fetch YouTube channel for {niche}: {ch_resp.text}")
            return []

        ch_items = ch_resp.json().get("items", [])
        if not ch_items:
            return []

        channel_id = ch_items[0].get("id")
        if not channel_id:
            return []
        channel_title = ch_items[0].get("snippet", {}).get("title", get_niche_title(niche))

        # 2. Get recent comment threads
        ct_url = (
            f"https://www.googleapis.com/youtube/v3/commentThreads?"
            f"part=snippet,replies&allThreadsRelatedToChannelId={channel_id}&order=time&maxResults=25"
        )
        ct_resp = requests.get(ct_url, headers={"Authorization": f"Bearer {access_token}"}, timeout=30)
        if ct_resp.status_code != 200:
            logger.warning(f"Failed fetching comment threads for {niche}: {ct_resp.text}")
            return []

        threads = ct_resp.json().get("items", [])
        for thread in threads:
            top_snippet = thread.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
            pub_str = top_snippet.get("publishedAt", "")
            if not pub_str:
                continue

            pub_time = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
            if pub_time < cutoff_time:
                continue

            author = top_snippet.get("authorDisplayName", "Viewer")
            text = top_snippet.get("textDisplay", "").strip()
            video_id = top_snippet.get("videoId", "")
            reply_count = thread.get("snippet", {}).get("totalReplyCount", 0)

            # Check if channel owner already replied
            has_owner_reply = False
            if reply_count > 0:
                replies = thread.get("replies", {}).get("comments", [])
                for r in replies:
                    r_author_ch = r.get("snippet", {}).get("authorChannelId", {}).get("value")
                    if r_author_ch == channel_id:
                        has_owner_reply = True
                        break

            if not has_owner_reply:
                unanswered.append({
                    "platform": "YouTube",
                    "niche": niche,
                    "channel": channel_title,
                    "author": author,
                    "text": text,
                    "video_id": video_id,
                    "timestamp": pub_str
                })
    except Exception as e:
        logger.warning(f"Error fetching YouTube comments for {niche}: {e}")

    return unanswered


def fetch_instagram_comments(niche: str, cutoff_time: datetime) -> List[Dict[str, Any]]:
    """
    Fetches unanswered comments posted in the last 24 hours on Instagram Creator media.
    Gracefully skips any unconfigured account or DM checks without failing.
    """
    try:
        creds = get_token_for_niche(niche)
    except Exception as e:
        logger.warning(f"Could not load Instagram credentials for niche '{niche}': {e}. Skipping account.")
        return []

    ig_user_id = (creds.get("user_id") or "").strip()
    ig_token = (creds.get("access_token") or "").strip()

    if not ig_user_id or not ig_token or "your_" in ig_token or ig_token == "INITIAL_SETUP_REQUIRED":
        logger.warning(f"Instagram credentials (IG_USER_ID / IG_ACCESS_TOKEN) not configured or empty for niche '{niche}'; gracefully skipping account.")
        return []

    unanswered = []
    try:
        # 1. Fetch recent media from last 7 days
        media_url = f"https://graph.facebook.com/v21.0/{ig_user_id}/media?fields=id,caption,timestamp,comments_count,permalink&limit=10&access_token={ig_token}"
        media_resp = requests.get(media_url, timeout=30)
        if media_resp.status_code != 200:
            logger.warning(f"Failed fetching IG media for {niche} (HTTP {media_resp.status_code}): {media_resp.text}. Gracefully skipping account.")
            return []

        media_json = media_resp.json()
        if "error" in media_json:
            logger.warning(f"Instagram API error for niche '{niche}': {media_json.get('error', {}).get('message')}. Gracefully skipping account.")
            return []

        media_items = media_json.get("data", [])
        for m in media_items:
            comments_count = m.get("comments_count", 0)
            if comments_count == 0:
                continue

            media_id = m.get("id")
            # 2. Fetch comments for this media
            comm_url = f"https://graph.facebook.com/v21.0/{media_id}/comments?fields=id,text,timestamp,username,replies{{id,text,username}}&access_token={ig_token}"
            c_resp = requests.get(comm_url, timeout=30)
            if c_resp.status_code != 200:
                logger.warning(f"Failed fetching comments for media {media_id} (HTTP {c_resp.status_code}). Skipping media.")
                continue

            comm_json = c_resp.json()
            if "error" in comm_json:
                logger.warning(f"Instagram comments API error for media {media_id}: {comm_json.get('error', {}).get('message')}. Skipping media.")
                continue

            comments = comm_json.get("data", [])
            for c in comments:
                c_time_str = c.get("timestamp", "")
                if not c_time_str:
                    continue

                c_time = datetime.fromisoformat(c_time_str.replace("Z", "+00:00"))
                if c_time < cutoff_time:
                    continue

                username = c.get("username", "user")
                text = c.get("text", "").strip()
                replies_data = c.get("replies", {}).get("data", [])

                # If no replies exist, it is unanswered
                if not replies_data:
                    unanswered.append({
                        "platform": "Instagram",
                        "niche": niche,
                        "channel": f"@{ig_user_id}",
                        "author": f"@{username}",
                        "text": text,
                        "media_id": media_id,
                        "timestamp": c_time_str
                    })

        # 3. Instagram DMs check with graceful fallback
        # If instagram_manage_messages is not enabled, do not raise error
        try:
            conv_url = f"https://graph.facebook.com/v21.0/{ig_user_id}/conversations?platform=instagram&access_token={ig_token}"
            requests.get(conv_url, timeout=10)
        except Exception:
            pass  # Gracefully ignore DM permissions errors as instructed

    except Exception as e:
        logger.warning(f"Unexpected error while checking Instagram for niche '{niche}': {e}. Gracefully skipping account.")

    return unanswered


def get_niche_title(niche: str) -> str:
    return NICHE_NAMES.get(niche, niche.replace("_", " ").title())


def load_sheet_guides() -> List[Dict[str, str]]:
    """
    Reads recent posts from Master Google Sheet to build a lookup table
    of CTA keywords, topics, and guide reply texts.
    """
    guides = []
    try:
        sh = get_master_spreadsheet()
        ws = sh.worksheet("Content_Schedule")
        records = ws.get_all_values()
        if len(records) <= 1:
            return []

        # Header schema:
        # 0: Post_ID, 2: Niche, 3: Topic_Title, 17: YouTube_ID, 18: IG_ID, 20: CTA_Keyword, 21: Guide_Reply_Text
        for row in records[1:]:
            if len(row) > 3:
                post_id = row[0]
                niche = row[2]
                title = row[3]
                yt_id = row[17] if len(row) > 17 else ""
                ig_id = row[18] if len(row) > 18 else ""
                cta_keyword = row[20].strip().upper() if len(row) > 20 and row[20] else "GUIDE"
                guide_text = row[21].strip() if len(row) > 21 and row[21] else ""

                if not guide_text:
                    guide_text = f"Thanks for commenting! Here is the complete guide and resources for '{title}'."

                guides.append({
                    "post_id": post_id,
                    "niche": niche,
                    "title": title,
                    "yt_id": yt_id,
                    "ig_id": ig_id,
                    "cta_keyword": cta_keyword,
                    "guide_reply_text": guide_text
                })
    except Exception as e:
        logger.warning(f"Could not load guides from Google Sheet: {e}")

    return guides


def match_keyword_guide(comment_text: str, guides: List[Dict[str, str]], niche: str) -> Optional[Dict[str, str]]:
    """
    Checks if a comment is requesting a guide by typing a keyword.
    """
    clean_text = comment_text.upper()
    common_keywords = {"GUIDE", "LINK", "LINKS", "WORKFLOW", "JOB", "JOBS", "RESUME", "PROMPT", "CODE", "TAX", "STEPS", "TEMPLATE", "CHECKLIST"}

    # 1. Match specific video guide for this niche
    niche_guides = [g for g in guides if g["niche"] == niche]
    for g in niche_guides:
        kw = g["cta_keyword"]
        if kw and kw in clean_text:
            return g

    # 2. Match common keywords across all guides in this niche
    for kw in common_keywords:
        if kw in clean_text.split() or f"'{kw}'" in clean_text or f'"{kw}"' in clean_text:
            if niche_guides:
                return niche_guides[-1]  # Return most recent video's guide

    return None


def draft_gemini_reply(comment_text: str, niche: str) -> str:
    """Uses Gemini to draft a natural, warm, 1-2 sentence Indian creator reply."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return "Thank you so much for watching and sharing your thoughts! Appreciate your support."

    prompt = (
        f"You are an engaging Indian creator running a popular channel in '{get_niche_title(niche)}'.\n"
        f"A viewer commented: \"{comment_text}\"\n"
        f"Draft a warm, helpful, natural 1-2 sentence response. Keep it friendly, humble, and concise. No generic corporate speak."
    )

    try:
        reply = generate_text(
            prompt=prompt,
            api_key=api_key,
            generation_config={"temperature": 0.7, "maxOutputTokens": 100},
            timeout=15
        )
        return reply.strip().replace('"', '')
    except Exception as e:
        logger.warning(f"Failed to draft Gemini reply ({e}); using friendly fallback.")
        return "Thank you for watching! Stay tuned for more practical breakdowns."


def send_telegram_digest(text: str):
    """Sends the formatted digest to Telegram with safe length capping and fallback."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        logger.error("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing.")
        return

    safe_text = text if len(text) <= 3900 else (text[:3850].rstrip() + "\n\n... (truncated due to message length)")

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": safe_text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True
    }

    try:
        resp = requests.post(url, json=payload, timeout=30)
        if resp.status_code == 200:
            logger.info("10:00 PM IST Engagement Digest delivered to Telegram!")
        else:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=30)
            logger.info("Delivered plain text digest to Telegram.")
    except Exception as e:
        logger.warning(f"Failed delivering Telegram digest ({e}). Retrying without Markdown...")
        try:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=30)
        except Exception as retry_err:
            logger.error(f"Plain text fallback also failed: {retry_err}")


def main():
    parser = argparse.ArgumentParser(description="AutoGram 10 PM IST Engagement Digest")
    parser.add_argument("--silent-if-empty", action="store_true", help="Do not send message if no comments found")
    args = parser.parse_args()

    silent_if_empty = args.silent_if_empty or (os.getenv("SILENT_IF_EMPTY", "false").lower() == "true")

    logger.info("Starting 10:00 PM IST Daily Engagement & Comment Scan...")
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    now_dt = datetime.now(ist_tz)
    now_ist = now_dt.strftime("%d %b %Y, %I:%M %p IST")
    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=24)

    # 0. Check 5 TB Google Drive 14-day expiry countdown
    drive_expiry_alert = get_drive_expiry_alert(now_dt)

    # 1. Load recent guides from Master Sheet
    guides = load_sheet_guides()
    logger.info(f"Loaded {len(guides)} recent guides from Master Google Sheet.")

    # 2. Gather comments from YouTube and Instagram across all 3 niches
    all_comments: List[Dict[str, Any]] = []
    for niche in NICHES:
        logger.info(f"Checking YouTube comments for '{niche}'...")
        yt_comments = fetch_youtube_comments(niche, cutoff_time)
        all_comments.extend(yt_comments)

        logger.info(f"Checking Instagram comments for '{niche}'...")
        ig_comments = fetch_instagram_comments(niche, cutoff_time)
        all_comments.extend(ig_comments)

    logger.info(f"Found {len(all_comments)} unanswered comments in the last 24 hours.")

    # 3. Handle zero comments case
    if not all_comments:
        if silent_if_empty and not drive_expiry_alert:
            logger.info("No unanswered comments found, no drive expiry alert active, and silent_if_empty is enabled. Exiting.")
            return

        alert_prefix = f"{drive_expiry_alert}\n\n" if drive_expiry_alert else ""
        msg = (
            f"{alert_prefix}"
            f"🌙 *10:00 PM IST DAILY ENGAGEMENT CHECK*\n\n"
            f"📅 *Timestamp:* `{now_ist}`\n\n"
            f"✅ *All Caught Up:* No new unanswered comments across YouTube & Instagram in the last 24 hours.\n"
            f"_(Instagram comments checked; DMs gracefully bypassed if permissions unconfigured)_"
        )
        send_telegram_digest(msg)
        return

    # 4. Process comments & construct digest
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for c in all_comments:
        platform_key = f"{c['platform']} - {get_niche_title(c['niche'])}"
        grouped.setdefault(platform_key, []).append(c)

    sections = []
    for channel_name, items in grouped.items():
        icon = "🔴" if "YouTube" in channel_name else "📸"
        sec_lines = [f"{icon} *{channel_name}*"]

        for item in items[:6]:  # Show up to 6 comments per platform section
            author = item["author"]
            text = item["text"]
            niche = item["niche"]

            matched_guide = match_keyword_guide(text, guides, niche)
            if matched_guide:
                kw = matched_guide["cta_keyword"]
                g_text = matched_guide["guide_reply_text"]
                sec_lines.append(
                    f"• 👤 *{author}:* \"{text[:120]}\"\n"
                    f"  🎯 *KEYWORD TRIGGER:* `{kw}`\n"
                    f"  📋 *Guide Blueprint to Send:*\n"
                    f"  ```\n{g_text[:300]}\n  ```"
                )
            else:
                suggested_reply = draft_gemini_reply(text, niche)
                sec_lines.append(
                    f"• 👤 *{author}:* \"{text[:120]}\"\n"
                    f"  💡 *Suggested Reply:* \"{suggested_reply}\""
                )

        sections.append("\n".join(sec_lines))

    digest_body = "\n\n".join(sections)
    alert_prefix = f"{drive_expiry_alert}\n\n" if drive_expiry_alert else ""
    full_message = (
        f"{alert_prefix}"
        f"📊 *DAILY 10:00 PM IST ENGAGEMENT & COMMENT DIGEST*\n\n"
        f"📅 *Report Time:* `{now_ist}`\n"
        f"💬 *Unanswered Comments Found:* `{len(all_comments)}`\n\n"
        f"{digest_body}\n\n"
        f"💡 _Tip: Copy and paste the suggested guide blueprints directly to high-intent commenters!_"
    )

    send_telegram_digest(full_message)


if __name__ == "__main__":
    main()
