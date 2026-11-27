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
import random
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
try:
    from gemini_client import generate_json, clean_and_parse_json, discover_models
except ImportError:
    from src.gemini_client import generate_json, clean_and_parse_json, discover_models

logger = logging.getLogger("autogram.scout_and_render")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

NICHE_CONFIGS = {
    "indian_finance": {
        "niche": "indian_finance",
        "display_name": "Indian Personal Finance, Tax Rules & Smart Investing",
        "voice": "en-US-AndrewNeural",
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
        "voice": "en-US-AndrewNeural",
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
        "voice": "en-US-AndrewNeural",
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

FORMAT_ROTATION = [
    {
        "id": "listicle",
        "name": "Top 5 / Top 7 Listicle",
        "prompt_directive": (
            "MANDATORY FORMAT: TOP 5 / TOP 7 NUMBERED LISTICLE\n"
            "- Hook (0-5s): High-stakes interrupt hook naming the list (e.g. '5 silent money leaks draining ₹35,000 every year from your salary account.').\n"
            "- Numbered Points: Cover 5 concrete numbered items (#1, #2, #3, #4, #5) with exact real numbers, rules, tools, protein grams, or calculations.\n"
            "- Visual Scenes: Generate 9 to 11 visual queries corresponding sequentially to the hook, each numbered point (#1 to #5), and the final CTA.\n"
            "- Final 5s: 'Comment KEYWORD for the complete cheat sheet' call to action."
        )
    },
    {
        "id": "deep_breakdown",
        "name": "Step-by-Step Deep Breakdown",
        "prompt_directive": (
            "MANDATORY FORMAT: STEP-BY-STEP DEEP BREAKDOWN\n"
            "- Hook (0-5s): Bold problem hook with surprising metric or before/after benchmark.\n"
            "- 4-Step Actionable System: Step 1 (Diagnostic/Foundation), Step 2 (Exact Mechanism/Tool/Section), Step 3 (The Optimization/Calculation), Step 4 (The Real-World Outcome).\n"
            "- Visual Scenes: Generate 9 to 11 visual queries showing the step-by-step visual progression from problem to diagnosis to execution to final result.\n"
            "- Final 5s: 'Comment KEYWORD for the step-by-step blueprint' call to action."
        )
    },
    {
        "id": "myth_vs_reality",
        "name": "Myth vs. Reality",
        "prompt_directive": (
            "MANDATORY FORMAT: MYTH VS. REALITY BREAKDOWN\n"
            "- Hook (0-5s): Provocative widespread Indian misconception with real costs or wasted effort.\n"
            "- 3 Concrete Myth Debunks: For Myth #1, Myth #2, Myth #3, clearly contrast 'The Myth' vs 'The Ground Truth Math/Science' with verifiable data, real alternative foods/rules/tools.\n"
            "- Visual Scenes: Generate 9 to 11 visual queries alternating between the myth misconception and the practical reality truth.\n"
            "- Final 5s: 'Comment KEYWORD for the verified breakdown guide' call to action."
        )
    }
]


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
    Calls Gemini Flash-Lite to craft a high-retention 65-80s script (175-205 words, no fluff):
    - Randomly rotates across 3 proven formats:
        1. Top 5 / Top 7 Listicle (with #1-#5 visual callouts)
        2. Step-by-Step Deep Breakdown (4-step comprehensive system)
        3. Myth vs. Reality (debunking 3 common misconceptions)
    - 0-5s Pattern-Interrupt Hook with real numbers
    - Concrete mechanisms (real tools, prompts, formulas, or rules/sections)
    - 9-11 distinct visual scene queries
    - Video-matched youtube_title (<60 chars), category_pill, key_callout, caption, and 8-10 specific hashtags
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    cfg = NICHE_CONFIGS[niche]
    avoid_titles = " ; ".join(past_titles[-30:]) if past_titles else "None"
    chosen_format = random.choice(FORMAT_ROTATION)
    logger.info(f"Selected Content Format: [{chosen_format['name']}] for niche '{niche}'")

    prompt_text = f"""You are a senior copyright-compliance short-form script architect for Indian creators in 2026.
NICHE: {cfg['display_name']}
POLICY & PERSONA CONSTRAINTS: {cfg['persona_rule']}
RECENT 30 TITLES TO AVOID DUPLICATING: {avoid_titles}
RAW TREND SIGNALS: {trend_signals}

{chosen_format['prompt_directive']}

MANDATORY 2026 SAFEGUARDS:
1. Anti-Plagiarism: NEVER copy, paraphrase, or read aloud any headline or post. Use trend signals ONLY to pick 1 underlying topic keyword.
2. 100% Original Educational Value: Fresh Indian-context hook, concrete calculations/comparisons, and actionable takeaways.
3. No Fake Personas: Do NOT claim to be a doctor, certified nutritionist, CA, or SEBI advisor. Frame as practical concepts, public figures, or daily life comparisons.

MANDATORY SCRIPT LENGTH & TIMING (STRICT 65–80 SECONDS):
- Word Count: EXACTLY 175 to 205 words spoken naturally at conversational pace (strictly under 90 seconds for vertical Reels and YouTube Shorts).
- Do NOT output short 40-second scripts. Pack rich, actionable, high-signal information without filler.

STRICT CONTEXT-MATCHED VISUAL SUBJECT QUERIES (broll_queries):
- Output EXACTLY 9 to 11 concrete, literal 2-to-4 word physical visual subjects directly tied to each beat's exact topic.
- EXAMPLES: "bowl of roasted chana", "index fund growth chart", "python automation workflow", "dumbbell workout bench", "paneer protein cubes", "measuring tape waist", "calculator rupee cash", "smart posture stretch".
- NEVER output abstract long sentences (e.g. NEVER "Close Up Of Fresh Indian Amla Fruit On Table" or "Person thinking about investments in modern office").
- NEVER use generic filler words like "close up", "fresh", "indian", "table", "showing", "view". Name the isolated physical subject clearly.

VISUAL & METADATA REQUIREMENTS:
1. Output exactly 9-11 concrete, literal 2-4 word visual subject queries (broll_queries) matching script beats (NO brand logos, NO celebrities, NO identifiable people; isolated central subjects).
2. Output a curiosity-driven youtube_title strictly under 60 characters.
3. Output a 2-3 word category_pill badge in ALL CAPS (e.g. "DIY TECH", "HAIR & SKIN", "TAX SAVER", "POSTURE FIX", "SIP MATH", "AI SHORTCUT").
4. Output a 4-6 word key_callout takeaway in ALL CAPS with real numbers/steps (e.g. "SAVE ₹24,000 IN 2026", "3-MIN CHIN TUCK DAILY", "AUTOMATE IN 3 STEPS").
5. Output visual_cards: a list of 5-8 cards matching narrative beats, each with 'title' (e.g. "MYTH #1", "GROUND TRUTH #1", "STEP #1") and 'body' (a punchy 2-4 word key takeaway).
6. Output cta_keyword: exactly 1 uppercase trigger keyword (e.g. "GUIDE", "RESUME", "PROMPT", "WORKFLOW", "TAX", "STEPS").
7. Output guide_reply_text: a copy-pasteable reply of 3–5 concise, punchy bullet points or steps for that exact video that can be directly replied to commenters who type the keyword.
8. Output a high-converting caption with 3 bullet takeaways + Save/Comment CTA.
9. Output 8-10 specific tiered hashtags (broad + niche + exact topic).

Return valid JSON strictly matching schema:
{{
  "format_type": "{chosen_format['id']}",
  "youtube_title": "Curiosity-driven hook title under 60 chars",
  "topic_title": "Short 4-6 word title",
  "category_pill": "DIY TECH",
  "key_callout": "AUTOMATE IN 3 STEPS",
  "cta_keyword": "GUIDE",
  "guide_reply_text": "Here is the exact setup blueprint:\n1. Step one\n2. Step two\n3. Step three",
  "script_hook": "First 3-5 second hook with real numbers",
  "full_script": "175 to 205 word spoken script timed for 65 to 80 seconds following the format",
  "caption": "• Key takeaway 1\n• Exact mechanism 2\n• Concrete outcome 3\n\nComment GUIDE below and I'll send the complete blueprint!",
  "hashtags": ["#IndianFinance", "#MutualFunds", "#SIPInvesting", "#TaxSaving2026", "#WealthBuilding", "#MoneyHacks", "#ReelsIndia", "#PersonalFinance"],
  "broll_queries": ["bowl of roasted chana", "paneer protein cubes", "dumbbell weight lift", "measuring tape waist", "boiled eggs plate", "greek yogurt bowl", "running shoes track", "water bottle hydration", "protein shake shaker"],
  "visual_cards": [
    {{"title": "MYTH #1", "body": "Common belief"}},
    {{"title": "GROUND TRUTH #1", "body": "Real science fact"}},
    {{"title": "MYTH #2", "body": "Second misconception"}},
    {{"title": "GROUND TRUTH #2", "body": "Actual mechanism"}}
  ]
}}
"""

    generation_config = {
        "responseMimeType": "application/json",
        "maxOutputTokens": 4096,
        "temperature": 0.7
    }

    try:
        return generate_json(
            prompt=prompt_text,
            api_key=api_key,
            generation_config=generation_config,
            required_keys=[
                "youtube_title", "topic_title", "category_pill",
                "key_callout", "cta_keyword", "guide_reply_text",
                "script_hook", "full_script", "caption",
                "hashtags", "broll_queries"
            ],
            timeout=30
        )
    except Exception as e:
        logger.error(f"Gemini script generation failed across all discovered and fallback models: {e}")
        raise


# ------------------------------------------------------------------------------
# 3. Telegram Approval Push
# ------------------------------------------------------------------------------
def build_approval_caption(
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
    cta_keyword: str = "",
    max_length: int = 950
) -> str:
    """
    Builds a structured Telegram caption strictly bounded to max_length (default 950 chars,
    well below Telegram's 1,024 sendVideo limit). Preserves the critical header (niche, Job ID,
    title, duration, CTA, hook) and footer links intact, while cleanly truncating preview script/caption.
    """
    # 1. Header with critical metadata
    header_parts = [
        "🎬 *NEW SHORT/REEL READY FOR APPROVAL*",
        f"📌 *Niche:* `{niche}`",
        f"🆔 *Job ID:* `{job_id}`",
        f"🏷️ *Title:* *{title}*",
        f"⏱️ *Duration:* {duration}s",
    ]
    if cta_keyword:
        header_parts.append(f"🔑 *CTA Keyword:* `{cta_keyword}`")
    if hook:
        header_parts.append(f"🗣️ *Hook:* \"{hook}\"")

    header = "\n".join(header_parts) + "\n\n"

    # 2. Footer with essential links
    footer_parts = []
    if cover_url:
        footer_parts.append(f"🖼️ *Cover:* [Preview]({cover_url})")
    if license_log:
        lic_snippet = license_log[:70] + ("..." if len(license_log) > 70 else "")
        footer_parts.append(f"⚖️ *License:* `{lic_snippet}`")
    footer_parts.append(f"🌐 *Cloudinary:* [Direct Link]({cloudinary_url})")

    footer = "\n\n" + "\n".join(footer_parts)

    # 3. Check if full candidate fits without truncation
    caption_block = f"📝 *Caption:*\n{caption_text}\n\n" if caption_text else ""
    tags_block = f"🏷️ *Tags:* `{hashtags_str}`\n\n" if hashtags_str else ""

    full_candidate = (
        f"{header}"
        f"📜 *Full Script:*\n{script}\n\n"
        f"{caption_block}"
        f"{tags_block}"
        f"{footer}"
    ).strip()

    if len(full_candidate) <= max_length:
        return full_candidate

    # 4. Truncate script and caption body to fit within budget
    tags_line = f"🏷️ *Tags:* `{hashtags_str[:80]}`\n\n" if hashtags_str else ""
    fixed_overhead = len(header) + len(footer) + len(tags_line) + len("📜 *Script:*\n\n")
    if caption_text:
        fixed_overhead += len("📝 *Caption:*\n\n")

    available_for_text = max_length - fixed_overhead

    if available_for_text <= 60:
        short_script = script[:50] + "..." if len(script) > 50 else script
        body = f"📜 *Script:*\n{short_script}\n\n"
    elif caption_text:
        script_allowance = max(80, int(available_for_text * 0.65))
        caption_allowance = max(40, available_for_text - script_allowance)

        short_script = script if len(script) <= script_allowance else (script[:script_allowance - 3].rstrip() + "...")
        short_cap = caption_text if len(caption_text) <= caption_allowance else (caption_text[:caption_allowance - 3].rstrip() + "...")
        body = f"📜 *Script:*\n{short_script}\n\n📝 *Caption:*\n{short_cap}\n\n"
    else:
        short_script = script if len(script) <= available_for_text else (script[:available_for_text - 3].rstrip() + "...")
        body = f"📜 *Script:*\n{short_script}\n\n"

    final_caption = f"{header}{body}{tags_line}{footer}".strip()

    if len(final_caption) > max_length:
        final_caption = final_caption[:max_length - 3] + "..."

    return final_caption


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
    Sends the rendered video to Telegram with an inline approval keyboard.
    Enforces a strict <=950 char caption cap so Telegram 400 'caption is too long'
    is never triggered.
    If sendVideo still fails (HTTP 400 or network error), falls back to sending a
    sendMessage containing the Cloudinary video URL, truncated preview, and the
    exact same inline approval buttons so approval requests are never dropped.
    """
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        logger.warning("Telegram bot credentials not configured; skipping Telegram alert.")
        return None

    caption = build_approval_caption(
        job_id=job_id,
        niche=niche,
        title=title,
        hook=hook,
        script=script,
        duration=duration,
        license_log=license_log,
        cloudinary_url=cloudinary_url,
        caption_text=caption_text,
        hashtags_str=hashtags_str,
        cover_url=cover_url,
        cta_keyword=cta_keyword,
        max_length=950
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

    url_video = f"https://api.telegram.org/bot{bot_token}/sendVideo"
    url_message = f"https://api.telegram.org/bot{bot_token}/sendMessage"

    # 1. Attempt primary sendVideo
    try:
        with open(video_path, "rb") as video_file:
            files = {"video": video_file}
            data = {
                "chat_id": chat_id,
                "caption": caption,
                "parse_mode": "Markdown",
                "reply_markup": json.dumps(inline_keyboard)
            }
            logger.info("Uploading video to Telegram approval gate (sendVideo)...")
            resp = requests.post(url_video, data=data, files=files, timeout=60)
            if resp.status_code == 200:
                msg_id = resp.json().get("result", {}).get("message_id")
                logger.info(f"Telegram notification sent via sendVideo! Message ID: {msg_id}")
                return msg_id
            else:
                logger.warning(
                    f"Telegram sendVideo failed with HTTP {resp.status_code}: {resp.text}. "
                    f"Triggering sendMessage fallback..."
                )
    except Exception as e:
        logger.warning(f"Exception during Telegram sendVideo ({e}). Triggering sendMessage fallback...")

    # 2. Resilient Fallback: sendMessage with direct Cloudinary video link + approval keyboard
    logger.info("Sending approval notification via Telegram sendMessage fallback...")
    raw_fallback = (
        f"⚠️ *TELEGRAM VIDEO UPLOAD FALLBACK (Approval Gate)*\n\n"
        f"Direct video upload failed or timed out. Please review the render via Cloudinary below:\n\n"
        f"{caption}\n\n"
        f"▶️ *Watch Full Render:* {cloudinary_url}"
    )
    fallback_text = (
        raw_fallback if len(raw_fallback) <= 3900
        else (raw_fallback[:3850].rstrip() + f"\n\n...(truncated)\n\n▶️ *Watch Full Render:* {cloudinary_url}")
    )

    payload = {
        "chat_id": chat_id,
        "text": fallback_text,
        "parse_mode": "Markdown",
        "reply_markup": json.dumps(inline_keyboard),
        "disable_web_page_preview": False
    }

    try:
        resp = requests.post(url_message, json=payload, timeout=30)
        if resp.status_code == 200:
            msg_id = resp.json().get("result", {}).get("message_id")
            logger.info(f"Fallback approval message delivered to Telegram! Message ID: {msg_id}")
            return msg_id
        else:
            logger.warning(
                f"Fallback sendMessage with Markdown failed (HTTP {resp.status_code}: {resp.text}). "
                f"Retrying as plain text..."
            )
            # Remove Markdown parse_mode in case of unescaped special characters
            payload.pop("parse_mode", None)
            resp2 = requests.post(url_message, json=payload, timeout=30)
            if resp2.status_code == 200:
                msg_id = resp2.json().get("result", {}).get("message_id")
                logger.info(f"Plaintext fallback approval message delivered! Message ID: {msg_id}")
                return msg_id
            else:
                logger.error(f"Telegram plain text fallback also failed: {resp2.text}")
    except Exception as e:
        logger.error(f"Failed executing Telegram sendMessage fallback: {e}")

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
    parser.add_argument(
        "--style",
        choices=["stock", "whiteboard"],
        default="stock",
        help="Visual presentation style (stock video B-roll vs whiteboard pencil-sketch explainer)"
    )
    args = parser.parse_args()
    niche = args.niche
    presentation_style = args.style
    cfg = NICHE_CONFIGS[niche]

    logger.info(f"============================================================")
    logger.info(f"Starting Trend Scout & Video Synthesis for: {cfg['display_name']} [Style: {presentation_style.upper()}]")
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
    default_niche_subjects = {
        "desi_fitness": [
            "bowl of roasted chana", "paneer protein cubes", "dumbbell workout bench",
            "measuring tape waist", "boiled eggs plate", "greek yogurt bowl",
            "running shoes track", "water bottle hydration", "protein shake shaker"
        ],
        "indian_finance": [
            "index fund growth chart", "calculator rupee cash", "mutual fund portfolio",
            "tax filing document", "gold bullion investment", "compounding math graph",
            "bank interest savings", "smartphone investing app"
        ],
        "ai_workflows": [
            "python automation workflow", "code terminal screen", "data pipeline diagram",
            "cloud server technology", "robot process automation", "workflow webhook trigger",
            "api architecture chart", "deep learning neural net"
        ]
    }
    broll_queries = script_data.get("broll_queries", default_niche_subjects.get(niche, [
        "isolated educational subject", "growth progress chart", "workflow blueprint diagram"
    ]))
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
        key_callout=key_callout,
        style=presentation_style
    )
    video_path = render_result["video_path"]
    cover_path = render_result["cover_path"]
    duration = render_result["duration"]
    media_license_log = render_result["media_license_log"]

    # 5. Upload temporary video buffer and custom cover to Cloudinary
    cld_result = upload_temp_to_cloudinary(video_path, public_id=f"reel_{job_id}", resource_type="video")
    public_mp4_url = cld_result["public_url"]
    cloudinary_public_id = cld_result["public_id"]

    cover_cld = upload_temp_to_cloudinary(cover_path, public_id=f"cover_{job_id}", resource_type="image")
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
