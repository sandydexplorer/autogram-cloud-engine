"""
src/trend_and_render.py

India-First Trend Scout, Original Script Synthesis, and Video Rendering CLI.
Usage:
    python src/trend_and_render.py --niche indian_finance
    python src/trend_and_render.py --niche ai_workflows
    python src/trend_and_render.py --niche desi_fitness
"""

import os
import sys
import json
import uuid
import time
import argparse
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional

import requests
import feedparser

from storage_utils import (
    get_last_30_titles,
    append_content_schedule_row,
    upload_temp_to_cloudinary,
    get_master_spreadsheet
)
from video_renderer import render_video

logger = logging.getLogger("autogram.scout_and_render")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

NICHE_CONFIGS = {
    "indian_finance": {
        "niche": "indian_finance",
        "display_name": "Indian Personal Finance, Tax Rules & Smart Investing",
        "voice": "en-IN-PrabhatNeural",
        "news_query": "site:instagram.com/reel personalfinanceindia OR tax saving 2026 OR mutual fund SIP calculation",
        "reddit_sub": "personalfinanceindia",
        "persona_rule": (
            "Strictly prohibit claiming to be a SEBI-registered investment advisor or CA. "
            "Frame all finance scripts as general educational concepts, public data, or practical calculations. "
            "Include an educational disclaimer."
        ),
        "disclaimer": "Educational concept only. Not SEBI registered investment advice. Consult a certified financial planner for individual advice."
    },
    "ai_workflows": {
        "niche": "ai_workflows",
        "display_name": "AI Tools, Automation & Career Productivity (@stackpulse.ai)",
        "voice": "en-IN-NeerjaNeural",
        "news_query": "site:instagram.com/reel aitoolsindia OR AI workflows automation productivity OR software tools career",
        "reddit_sub": "developersIndia",
        "persona_rule": (
            "Frame all scripts as modern tech productivity shortcuts and hands-on workflow blueprints. "
            "Never guarantee hiring, placement, or miracle career outcomes."
        ),
        "disclaimer": "For educational and productivity purposes only. Tool features and pricing subject to provider terms."
    },
    "desi_fitness": {
        "niche": "desi_fitness",
        "display_name": "High-Protein Indian Nutrition, Meal Prep & Fitness (@desimacros)",
        "voice": "en-IN-PrabhatNeural",
        "news_query": "site:instagram.com/reel indianfitness OR high protein vegetarian indian diet meal prep macros",
        "reddit_sub": "Fitness_India",
        "persona_rule": (
            "Strictly prohibit claiming to be a doctor or certified clinical nutritionist. "
            "Frame all fitness scripts as everyday food comparisons, macro breakdowns, and home meal prep comparisons."
        ),
        "disclaimer": "General fitness education. Not clinical or medical nutrition advice. Consult a healthcare professional before dietary changes."
    }
}


# ------------------------------------------------------------------------------
# 1. India-First Trend Discovery Engine
# ------------------------------------------------------------------------------
def fetch_india_trends(niche: str) -> str:
    """
    Fetches raw trend signals across Google Trends India, Google News (site-targeted),
    and Reddit India context, truncating snippets to stay strictly within token budget.
    """
    cfg = NICHE_CONFIGS[niche]
    signals = []

    # A. Google Trends India RSS
    try:
        trends_feed = feedparser.parse("https://trends.google.com/trending/rss?geo=IN")
        for entry in trends_feed.entries[:5]:
            title = entry.get("title", "").strip()
            if title:
                signals.append(f"Trend: {title}")
    except Exception as e:
        logger.warning(f"Google Trends RSS warning: {e}")

    # B. Google News Site-Targeted RSS
    try:
        encoded_q = requests.utils.quote(cfg["news_query"])
        news_url = f"https://news.google.com/rss/search?q={encoded_q}&hl=en-IN&gl=IN&ceid=IN:en"
        news_feed = feedparser.parse(news_url)
        for entry in news_feed.entries[:5]:
            t = entry.get("title", "").strip()
            if t and "Google News" not in t:
                # Truncate snippet to 180 chars
                signals.append(f"Reel Signal: {t[:180]}")
    except Exception as e:
        logger.warning(f"Google News RSS warning: {e}")

    # C. Reddit India Niche Subreddit Context
    try:
        reddit_url = f"https://www.reddit.com/r/{cfg['reddit_sub']}/hot.json?limit=5"
        headers = {"User-Agent": "AutoGramCloudEngine/2.0 (Trend Scout)"}
        resp = requests.get(reddit_url, headers=headers, timeout=10)
        if resp.status_code == 200:
            posts = resp.json().get("data", {}).get("children", [])
            for p in posts[:4]:
                p_title = p.get("data", {}).get("title", "")
                if p_title:
                    signals.append(f"Community Discussion: {p_title[:180]}")
    except Exception as e:
        logger.warning(f"Reddit India context warning: {e}")

    # Limit to top 8 signals to maintain strict token budget (<850 tokens prompt)
    compact = " | ".join(signals[:8])
    return compact if compact else "Indian everyday practical questions and calculations"


# ------------------------------------------------------------------------------
# 2. Gemini Script Generation with 2026 Compliance Safeguards
# ------------------------------------------------------------------------------
def generate_script_with_gemini(niche: str, trend_signals: str, past_titles: List[str]) -> Dict[str, Any]:
    """
    Calls Gemini Flash-Lite (with automatic fallback) enforcing all 2026 safeguards:
    - Never copy or read headlines aloud; extract 1 underlying topic keyword only.
    - 100% original educational calculation / breakdown.
    - No fake doctor / SEBI / CA personas.
    - Outputs 5-6 generic B-roll queries and 2 Pillow visual cards.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    cfg = NICHE_CONFIGS[niche]
    avoid_titles = " ; ".join(past_titles[-30:]) if past_titles else "None"

    prompt_text = f"""You are a senior copyright-compliance short-form script architect for Indian creators in 2026.
NICHE: {cfg['display_name']}
POLICY & PERSONA CONSTRAINTS: {cfg['persona_rule']}
RECENT 30 TITLES TO AVOID DUPLICATING: {avoid_titles}
RAW TREND SIGNALS: {trend_signals}

MANDATORY 2026 SAFEGUARDS:
1. Anti-Plagiarism: NEVER copy, paraphrase, or read aloud any headline or post. Use trend signals ONLY to pick 1 underlying topic keyword.
2. 100% Original Educational Value: Fresh Indian-context hook, 1 concrete original calculation/comparison, 1 actionable takeaway.
3. No Fake Personas: Do NOT claim to be a doctor, certified nutritionist, CA, or SEBI advisor. Frame as practical concepts, public figures, or daily life.
4. Output exactly 5-6 distinct, generic visual search queries (broll_queries) matching script beats (NO brand logos, NO celebrities, NO identifiable people).
5. Output exactly 2 Pillow visual data cards:
   - Card 1: title (max 4 words uppercase), body (max 12 words highlighting calculation/stat)
   - Card 2: title (max 4 words uppercase), body (max 12 words highlighting action step)
6. Spoken script MUST be 65 to 85 words (30-45 seconds at natural pace).

Return valid JSON strictly matching schema:
{{
  "topic_title": "Concise 4-7 word title",
  "script_hook": "First 3-second hook question or statement",
  "full_script": "65-85 word spoken script text",
  "broll_queries": ["query 1", "query 2", "query 3", "query 4", "query 5"],
  "visual_cards": [
    {{"title": "CALCULATION", "body": "50k SIP at 12% gives 1.7 Cr in 15 yrs"}},
    {{"title": "ACTION STEP", "body": "Prioritize low-cost index funds first"}}
  ],
  "hashtags": ["#Shorts", "#ReelsIndia", "#IndianFinance"]
}}
"""

    models_to_try = [
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-1.5-flash"
    ]

    payload = {
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "maxOutputTokens": 1000,
            "temperature": 0.7
        }
    }

    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
        try:
            logger.info(f"Querying Gemini model: {model_name}...")
            resp = requests.post(url, json=payload, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                raw_json = data["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(raw_json)
            elif resp.status_code in (429, 503):
                logger.warning(f"Model {model_name} returned HTTP {resp.status_code}, falling back...")
                time.sleep(2)
                continue
            else:
                logger.warning(f"Model {model_name} error: {resp.text}")
        except Exception as e:
            logger.warning(f"Error querying {model_name}: {e}")

    raise RuntimeError("All Gemini model endpoints failed or rate limited.")


# ------------------------------------------------------------------------------
# 3. Telegram Approval Push
# ------------------------------------------------------------------------------
def send_telegram_approval(
    video_path: str,
    job_id: str,
    niche: str,
    title: str,
    hook: str,
    script: str,
    duration: float,
    license_log: str,
    cloudinary_url: str
) -> Optional[int]:
    """
    Sends the rendered video directly to Telegram with an inline approval keyboard.
    Returns the Telegram message ID.
    """
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        logger.warning("Telegram bot credentials not configured; skipping Telegram alert.")
        return None

    caption = (
        f"🎬 *NEW SHORT/REEL READY FOR APPROVAL*\n\n"
        f"📌 *Niche:* `{niche}`\n"
        f"🏷️ *Title:* *{title}*\n"
        f"⏱️ *Duration:* {duration}s\n\n"
        f"🗣️ *Hook:* \"{hook}\"\n\n"
        f"📜 *Full Script:*\n{script}\n\n"
        f"⚖️ *License Provenance:*\n`{license_log[:140]}...`\n\n"
        f"🌐 *Cloudinary Preview:* [Direct MP4 Link]({cloudinary_url})"
    )

    inline_keyboard = {
        "inline_keyboard": [
            [{"text": "✅ Approve & Publish", "callback_data": f"approve:{job_id}"}],
            [
                {"text": "🔄 Regenerate", "callback_data": f"regen:{job_id}"},
                {"text": "❌ Reject", "callback_data": f"reject:{job_id}"}
            ]
        ]
    }

    url = f"https://api.telegram.org/bot{bot_token}/sendVideo"
    try:
        with open(video_path, "rb") as video_file:
            files = {"video": video_file}
            data = {
                "chat_id": chat_id,
                "caption": caption,
                "parse_mode": "Markdown",
                "reply_markup": json.dumps(inline_keyboard)
            }
            logger.info("Uploading video to Telegram approval gate...")
            resp = requests.post(url, data=data, files=files, timeout=60)
            if resp.status_code == 200:
                msg_id = resp.json().get("result", {}).get("message_id")
                logger.info(f"Telegram notification sent! Message ID: {msg_id}")
                return msg_id
            else:
                logger.warning(f"Telegram sendVideo error: {resp.text}")
    except Exception as e:
        logger.warning(f"Failed sending video to Telegram: {e}")

    return None


# ------------------------------------------------------------------------------
# 4. Main CLI Runner
# ------------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="AutoGram India Trend Scout & Render")
    parser.add_argument(
        "--niche",
        choices=["indian_finance", "ai_workflows", "desi_fitness"],
        required=True,
        help="Target niche channel pair"
    )
    args = parser.parse_args()
    niche = args.niche
    cfg = NICHE_CONFIGS[niche]

    logger.info(f"============================================================")
    logger.info(f"Starting Trend Scout & Video Synthesis for: {cfg['display_name']}")
    logger.info(f"============================================================")

    # 1. Deduplication (Last 30 titles)
    past_titles = get_last_30_titles(niche)
    logger.info(f"Fetched {len(past_titles)} existing titles for 30-row deduplication.")

    # 2. India Trend Discovery
    trend_signals = fetch_india_trends(niche)
    logger.info(f"Aggregated Trend Signals: {trend_signals[:160]}...")

    # 3. Gemini Flash-Lite Script Generation
    script_data = generate_script_with_gemini(niche, trend_signals, past_titles)
    topic_title = script_data.get("topic_title", "Smart Indian Guide 2026")
    script_hook = script_data.get("script_hook", "")
    full_script = script_data.get("full_script", "")
    broll_queries = script_data.get("broll_queries", ["indian professional smiling portrait", "calculator money numbers"])
    visual_cards = script_data.get("visual_cards", [{"title": "KEY POINT", "body": "Practical daily takeaway"}])
    hashtags = " ".join(script_data.get("hashtags", ["#Shorts", "#ReelsIndia"]))

    job_id = f"{niche}_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    logger.info(f"Generated Script: [{topic_title}] | Job ID: {job_id}")

    # 4. Render Video using Standalone Renderer
    render_result = render_video(
        job_id=job_id,
        niche=niche,
        topic_title=topic_title,
        full_script=full_script,
        broll_queries=broll_queries,
        visual_cards=visual_cards,
        voice=cfg["voice"]
    )
    video_path = render_result["video_path"]
    duration = render_result["duration"]
    media_license_log = render_result["media_license_log"]

    # 5. Upload temporary buffer to Cloudinary for Instagram Graph API ingestion
    cld_result = upload_temp_to_cloudinary(video_path, public_id=f"reel_{job_id}")
    public_mp4_url = cld_result["public_url"]
    cloudinary_public_id = cld_result["public_id"]

    # 6. Send to Telegram Mobile Gate
    tg_msg_id = send_telegram_approval(
        video_path=video_path,
        job_id=job_id,
        niche=niche,
        title=topic_title,
        hook=script_hook,
        script=full_script,
        duration=duration,
        license_log=media_license_log,
        cloudinary_url=public_mp4_url
    )

    # 7. Append Row to Master Google Sheet
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist_tz).strftime("%Y-%m-%d %H:%M:%S IST")

    row_data = [
        job_id,                                # Post_ID
        now_ist,                               # Timestamp_IST
        niche,                                 # Niche
        topic_title,                           # Topic_Title
        script_hook,                           # Script_Hook
        full_script,                           # Full_Script
        ", ".join(broll_queries),              # Broll_Queries
        visual_cards[0].get("title", "") if len(visual_cards) > 0 else "",
        visual_cards[0].get("body", "") if len(visual_cards) > 0 else "",
        visual_cards[1].get("title", "") if len(visual_cards) > 1 else "",
        visual_cards[1].get("body", "") if len(visual_cards) > 1 else "",
        "PENDING_APPROVAL",                    # Status
        str(tg_msg_id or ""),                  # Telegram_Message_ID
        public_mp4_url,                        # Public_MP4_URL (Cloudinary direct HTTPS)
        cloudinary_public_id,                  # Cloudinary_Public_ID
        media_license_log,                     # Media_License_Log
        "",                                    # Drive_Archive_ID (filled on approve)
        "",                                    # YouTube_Video_ID (filled on approve)
        "",                                    # Instagram_Media_ID (filled on approve)
        ""                                     # Error_Log
    ]

    append_content_schedule_row(row_data)
    logger.info(f"[SUCCESS] Generation complete! Status: PENDING_APPROVAL for Job: {job_id}")


if __name__ == "__main__":
    main()
