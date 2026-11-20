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
        "news_query": "income tax OR mutual funds OR personal finance India",
        "reddit_sub": "personalfinanceindia",
        "persona_rule": (
            "Strictly prohibit claiming to be a SEBI-registered investment advisor or CA. "
            "Cover latest Indian tax news/rules, Old vs. New Tax Regime sections (80CCD(1B), 80D, 24(b)), "
            "Indian financial instruments (Index Funds, Gold ETFs, NPS, VPF, Sovereign Gold Bonds), "
            "and Loan/EMI prepayment mathematical comparisons. Include an educational disclaimer."
        ),
        "disclaimer": "Educational concept only. Not SEBI registered investment advice. Consult a certified financial planner for individual advice."
    },
    "ai_workflows": {
        "niche": "ai_workflows",
        "display_name": "AI Tools, Automation & Career Productivity (@stackpulse.ai)",
        "voice": "en-IN-NeerjaNeural",
        "news_query": "artificial intelligence OR AI tools OR tech automation",
        "reddit_sub": "developersIndia",
        "persona_rule": (
            "Frame all scripts as modern tech productivity shortcuts and hands-on workflow blueprints. "
            "Alternate between: "
            "(a) Breaking AI/Tech News & New Tools (e.g. Claude 3.7/Sonnet, DeepSeek R1, Ollama, n8n, Whisper, v0, Cursor). "
            "(b) Bite-Sized DIY Tech Builds & Workflows explained and understood within 35–55 seconds "
            "(e.g., quick 3-step automations, handy PC/phone tech tricks, free AI tool setups, copy-paste prompts with real time saved). "
            "Never guarantee hiring, placement, or miracle career outcomes."
        ),
        "disclaimer": "For educational and productivity purposes only. Tool features and pricing subject to provider terms."
    },
    "desi_fitness": {
        "niche": "desi_fitness",
        "display_name": "High-Protein Indian Nutrition, Meal Prep & Fitness (@desimacros)",
        "voice": "en-IN-PrabhatNeural",
        "news_query": "health fitness nutrition hairfall posture India",
        "reddit_sub": "Fitness_India",
        "persona_rule": (
            "Strictly prohibit claiming to be a doctor or certified clinical nutritionist. "
            "Rotate across: "
            "(a) Desk/Phone Posture Fixes (neck chin-tuck, upper/lower back, wrist relief). "
            "(b) Daily Rep/Habit Checklists. "
            "(c) Indian Weight Loss/Gain & Protein Math (exact grams per ₹100, paneer vs soya vs sattu vs whey, calories). "
            "(d) Daily Health & Wellness Topics (hairfall causes & practical fixes, eye health/screen strain 20-20-20 rule, skin health routines, everyday Indian foods good for skin and hair like amla, curd, walnuts). "
            "Frame as everyday comparisons, practical routines, and macro breakdowns."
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
# 2. Gemini Script Generation with 2026 Compliance & High-Retention Framework
# ------------------------------------------------------------------------------
def generate_script_with_gemini(niche: str, trend_signals: str, past_titles: List[str]) -> Dict[str, Any]:
    """
    Calls Gemini Flash-Lite to craft a concrete, high-retention 35-55s script (75-115 words, no fluff):
    - 0-3s Pattern-Interrupt Hook with real numbers
    - 3-18s Exact Mechanism (real tools, exact prompts, exact formulas, or rules/sections)
    - 18-28s Concrete Example / Before-After Result (real input -> output numbers)
    - 28-33s Save/Comment CTA with specific keyword
    - 8-10 distinct visual b-roll queries
    - Video-matched youtube_title (<60 chars), category_pill, key_callout, caption (3 bullets + CTA), and 8-10 specific hashtags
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

MANDATORY 4-PART SCRIPT STRUCTURE (Total: 75 to 115 words, tightly paced for 35 to 55 seconds spoken at natural Indian pace):
- 0–3s Pattern-Interrupt Hook: Specific bold claim with real numbers (e.g. "93% of Indian investors lose ₹14,000 every year to this one expense ratio trap.", or "Stop manually writing meeting minutes—this 2-minute n8n webhook extracts action items instantly.").
- 3–18s Exact Mechanism: Name real tools, exact prompts, exact formulas, or exact Section numbers (e.g. Section 80CCD(1B), Claude 3.7 Sonnet Artifacts, Ollama + DeepSeek R1, 100-Age equity rule). NEVER use vague fluff like "use an automation tool" or "invest smartly".
- 18–28s Concrete Example / Before-After Result: Real input -> output numbers (e.g. "₹10,000 monthly SIP: At 1% expense ratio you get ₹98 Lakhs, at 0.1% you get ₹1.18 Crore—a ₹20 Lakh difference.", or "Input 45-minute Hindi audio -> Output structured Notion table in 12 seconds.").
- 28–35s "Comment KEYWORD for Guide" CTA: For all scripts (especially ai_workflows and DIY/tech/career guides), the final 5-second spoken call-to-action MUST instruct viewers to comment a specific 1-word keyword to receive the exact guide, blueprint, template, or checklist (e.g., "Comment 'GUIDE' and I'll send you the exact setup steps and free link", "Comment 'RESUME' for the complete checklist", "Comment 'PROMPT' for the raw template", or "Comment 'TAX' for the calculation sheet").

VISUAL & METADATA REQUIREMENTS:
1. Output exactly 8-10 distinct, specific visual search queries (broll_queries) matching script beats (NO brand logos, NO celebrities, NO identifiable people; prefer vertical-friendly actions).
2. Output a curiosity-driven youtube_title strictly under 60 characters.
3. Output a 2-3 word category_pill badge in ALL CAPS (e.g. "DIY TECH", "HAIR & SKIN", "TAX SAVER", "POSTURE FIX", "SIP MATH", "AI SHORTCUT").
4. Output a 4-6 word key_callout takeaway in ALL CAPS with real numbers/steps (e.g. "SAVE ₹24,000 IN 2026", "3-MIN CHIN TUCK DAILY", "AUTOMATE IN 3 STEPS").
5. Output cta_keyword: exactly 1 uppercase trigger keyword (e.g. "GUIDE", "RESUME", "PROMPT", "WORKFLOW", "TAX", "STEPS").
6. Output guide_reply_text: a copy-pasteable reply of 3–5 concise, punchy bullet points or steps for that exact video that can be directly replied to commenters who type the keyword.
7. Output a high-converting caption with 3 bullet takeaways + Save/Comment CTA.
8. Output 8-10 specific tiered hashtags (broad + niche + exact topic).

Return valid JSON strictly matching schema:
{{
  "youtube_title": "Curiosity-driven hook title under 60 chars",
  "topic_title": "Short 4-6 word title",
  "category_pill": "DIY TECH",
  "key_callout": "AUTOMATE IN 3 STEPS",
  "cta_keyword": "GUIDE",
  "guide_reply_text": "Here is the exact setup blueprint:\n1. Open n8n cloud or run docker n8n locally\n2. Add Webhook trigger + Gemini 2.5 Flash API node\n3. Paste prompt: 'Extract key action items as markdown table'\n4. Connect to Notion/Google Sheets output node!",
  "script_hook": "First 3-second hook with real numbers",
  "full_script": "75 to 115 word spoken script following the 4-part structure",
  "caption": "• Key takeaway 1\n• Exact mechanism 2\n• Concrete outcome 3\n\nComment GUIDE below and I'll send the complete step-by-step blueprint straight to your comments/DMs!",
  "hashtags": ["#IndianFinance", "#MutualFunds", "#SIPInvesting", "#TaxSaving2026", "#WealthBuilding", "#MoneyHacks", "#ReelsIndia", "#PersonalFinance"],
  "broll_queries": ["query 1", "query 2", "query 3", "query 4", "query 5", "query 6", "query 7", "query 8"]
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
    cloudinary_url: str,
    caption_text: str = "",
    hashtags_str: str = "",
    cover_url: str = "",
    cta_keyword: str = ""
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

    cover_line = f"🖼️ *Cover Preview:* [Direct Cover Link]({cover_url})\n\n" if cover_url else ""
    cta_line = f"🔑 *CTA Keyword:* `{cta_keyword}`\n\n" if cta_keyword else ""
    caption = (
        f"🎬 *NEW SHORT/REEL READY FOR APPROVAL*\n\n"
        f"📌 *Niche:* `{niche}`\n"
        f"🏷️ *YouTube Title:* *{title}*\n"
        f"⏱️ *Duration:* {duration}s\n\n"
        f"{cta_line}"
        f"🗣️ *Hook:* \"{hook}\"\n\n"
        f"📜 *Full Script:*\n{script}\n\n"
        f"📝 *Caption:*\n{caption_text}\n\n"
        f"🏷️ *Tags:* `{hashtags_str}`\n\n"
        f"{cover_line}"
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

    # 3. Gemini Flash-Lite Script Generation (35-55s No-Fluff Structure with Comment KEYWORD Funnel)
    script_data = generate_script_with_gemini(niche, trend_signals, past_titles)
    youtube_title = script_data.get("youtube_title") or script_data.get("topic_title", "Smart Indian Guide 2026")
    if len(youtube_title) > 58:
        youtube_title = youtube_title[:55] + "..."
    category_pill = script_data.get("category_pill", "SMART GUIDE")
    key_callout = script_data.get("key_callout", "")
    cta_keyword = (script_data.get("cta_keyword") or "GUIDE").strip().upper()
    guide_reply_text = (script_data.get("guide_reply_text") or "Here is the complete step-by-step setup and resources for this video.").strip()
    script_hook = script_data.get("script_hook", "")
    full_script = script_data.get("full_script", "")
    caption_text = script_data.get("caption", "")
    raw_tags = script_data.get("hashtags", ["#Shorts", "#ReelsIndia"])
    hashtags_str = " ".join([t if t.startswith("#") else f"#{t}" for t in raw_tags])
    broll_queries = script_data.get("broll_queries", [
        "indian professional smiling portrait", "calculator money numbers office",
        "stock market chart trading", "indian business laptop",
        "smartphone app mobile banking", "rupee money counting"
    ])
    visual_cards = script_data.get("visual_cards", [{"title": "KEY POINT", "body": "Practical daily takeaway"}])

    job_id = f"{niche}_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    logger.info(f"Generated Script: [{youtube_title}] | Pill: [{category_pill}] | CTA: [{cta_keyword}] | Job ID: {job_id}")

    # 4. Render Video using Standalone Renderer (Kinetic Subtitles, Conditional Framing, Custom Cover)
    render_result = render_video(
        job_id=job_id,
        niche=niche,
        topic_title=youtube_title,
        full_script=full_script,
        broll_queries=broll_queries,
        visual_cards=visual_cards,
        voice=cfg["voice"],
        category_pill=category_pill,
        key_callout=key_callout
    )
    video_path = render_result["video_path"]
    cover_path = render_result["cover_path"]
    duration = render_result["duration"]
    media_license_log = render_result["media_license_log"]

    # 5. Upload temporary video buffer and custom cover to Cloudinary
    cld_result = upload_temp_to_cloudinary(video_path, public_id=f"reel_{job_id}")
    public_mp4_url = cld_result["public_url"]
    cloudinary_public_id = cld_result["public_id"]

    cover_cld = upload_temp_to_cloudinary(cover_path, public_id=f"cover_{job_id}")
    cover_url = cover_cld["public_url"]

    # 6. Send to Telegram Mobile Gate
    tg_msg_id = send_telegram_approval(
        video_path=video_path,
        job_id=job_id,
        niche=niche,
        title=youtube_title,
        hook=script_hook,
        script=full_script,
        duration=duration,
        license_log=media_license_log,
        cloudinary_url=public_mp4_url,
        caption_text=caption_text,
        hashtags_str=hashtags_str,
        cover_url=cover_url,
        cta_keyword=cta_keyword
    )

    # 7. Append Row to Master Google Sheet (Stores YouTube Title, Caption, Hashtags, Cover URL, CTA Keyword & Reply Text)
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist_tz).strftime("%Y-%m-%d %H:%M:%S IST")

    row_data = [
        job_id,                                # 0: Post_ID
        now_ist,                               # 1: Timestamp_IST
        niche,                                 # 2: Niche
        youtube_title,                         # 3: Topic_Title (Curiosity-driven, under 60 chars)
        script_hook,                           # 4: Script_Hook
        full_script,                           # 5: Full_Script
        ", ".join(broll_queries),              # 6: Broll_Queries
        caption_text,                          # 7: Visual_Card_1_Title -> Stored as Caption
        hashtags_str,                          # 8: Visual_Card_1_Body -> Stored as Hashtags
        cover_url,                             # 9: Visual_Card_2_Title -> Stored as Cover_URL
        category_pill,                         # 10: Visual_Card_2_Body -> Stored as Category_Pill
        "PENDING_APPROVAL",                    # 11: Status
        str(tg_msg_id or ""),                  # 12: Telegram_Message_ID
        public_mp4_url,                        # 13: Public_MP4_URL (Cloudinary direct HTTPS)
        cloudinary_public_id,                  # 14: Cloudinary_Public_ID
        media_license_log,                     # 15: Media_License_Log
        "",                                    # 16: Drive_Archive_ID (filled on approve)
        "",                                    # 17: YouTube_Video_ID (filled on approve)
        "",                                    # 18: Instagram_Media_ID (filled on approve)
        "",                                    # 19: Error_Log
        cta_keyword,                           # 20: CTA_Keyword
        guide_reply_text                       # 21: Guide_Reply_Text
    ]

    append_content_schedule_row(row_data)
    logger.info(f"[SUCCESS] Generation complete! Status: PENDING_APPROVAL for Job: {job_id}")


if __name__ == "__main__":
    main()
