"""
src/telegram_utils.py

Shared Telegram approval formatting and resilient delivery helpers used by:
- src/trend_and_render.py (immediate / manual / regenerate flow)
- src/batch_notify.py (synchronized multi-niche batch notification flow)
"""

import os
import json
import logging
from typing import Optional

import requests

logger = logging.getLogger("autogram.telegram")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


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
    slot_label: str = "",
    max_length: int = 950
) -> str:
    """
    Builds a structured Telegram caption strictly bounded to max_length (default 950 chars,
    well below Telegram's 1,024 sendVideo limit). Preserves the critical header (niche, Job ID,
    title, duration, CTA, hook) and footer links intact, while cleanly truncating preview script/caption.
    """
    slot_prefix = f" [{slot_label.upper()}]" if slot_label else ""
    header_parts = [
        f"🎬 *NEW SHORT/REEL READY FOR APPROVAL{slot_prefix}*",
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

    footer_parts = []
    if cover_url:
        footer_parts.append(f"🖼️ *Cover:* [Preview]({cover_url})")
    if license_log:
        lic_snippet = license_log[:70] + ("..." if len(license_log) > 70 else "")
        footer_parts.append(f"⚖️ *License:* `{lic_snippet}`")
    footer_parts.append(f"🌐 *Cloudinary:* [Direct Link]({cloudinary_url})")

    footer = "\n\n" + "\n".join(footer_parts)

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
        trunc_script = (script[:script_allowance - 3].rstrip() + "...") if len(script) > script_allowance else script
        trunc_caption = (caption_text[:caption_allowance - 3].rstrip() + "...") if len(caption_text) > caption_allowance else caption_text
        body = f"📜 *Script:*\n{trunc_script}\n\n📝 *Caption:*\n{trunc_caption}\n\n"
    else:
        trunc_script = (script[:available_for_text - 3].rstrip() + "...") if len(script) > available_for_text else script
        body = f"📜 *Script:*\n{trunc_script}\n\n"

    result = f"{header}{body}{tags_line}{footer}".strip()
    if len(result) > max_length:
        result = f"{header}📜 *Script:*\n{script[:80]}...\n\n{footer}".strip()
    if len(result) > max_length:
        cut_limit = max_length - 3 - len(footer) - 2
        if cut_limit > 0:
            result = result[:cut_limit].rstrip() + "...\n\n" + footer
        else:
            result = result[:max_length - 3].rstrip() + "..."
    return result


def send_telegram_approval(
    video_path: Optional[str],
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
    slot_label: str = ""
) -> Optional[int]:
    """
    Sends the rendered video to Telegram with an inline approval keyboard.
    Enforces a strict <=950 char caption cap so Telegram 400 'caption is too long'
    is never triggered.
    Tries local multipart video upload first (if video_path exists), then direct URL sendVideo,
    and finally falls back to sendMessage containing the Cloudinary video URL and the exact
    same inline approval buttons so approval requests are never dropped.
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
        slot_label=slot_label,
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

    # 1. Attempt primary sendVideo from local file if available
    if video_path and os.path.exists(video_path):
        try:
            with open(video_path, "rb") as video_file:
                files = {"video": video_file}
                data = {
                    "chat_id": chat_id,
                    "caption": caption,
                    "parse_mode": "Markdown",
                    "reply_markup": json.dumps(inline_keyboard)
                }
                logger.info(f"Uploading video to Telegram approval gate (sendVideo file) for {niche}...")
                resp = requests.post(url_video, data=data, files=files, timeout=60)
                if resp.status_code == 200:
                    msg_id = resp.json().get("result", {}).get("message_id")
                    logger.info(f"Telegram notification sent via sendVideo! Message ID: {msg_id}")
                    return msg_id
                else:
                    logger.warning(
                        f"Telegram sendVideo (file) failed with HTTP {resp.status_code}: {resp.text}. "
                        f"Triggering fallback..."
                    )
        except Exception as e:
            logger.warning(f"Exception during Telegram sendVideo ({e}). Triggering fallback...")

    # 2. Secondary attempt: sendVideo via Cloudinary URL (e.g. if local download failed)
    if cloudinary_url:
        try:
            url_payload = {
                "chat_id": chat_id,
                "video": cloudinary_url,
                "caption": caption,
                "parse_mode": "Markdown",
                "reply_markup": json.dumps(inline_keyboard)
            }
            logger.info(f"Sending video to Telegram approval gate via Cloudinary URL for {niche}...")
            resp_url = requests.post(url_video, json=url_payload, timeout=45)
            if resp_url.status_code == 200:
                msg_id = resp_url.json().get("result", {}).get("message_id")
                logger.info(f"Telegram notification sent via sendVideo URL! Message ID: {msg_id}")
                return msg_id
            else:
                logger.warning(
                    f"Telegram sendVideo (URL) failed with HTTP {resp_url.status_code}: {resp_url.text}. "
                    f"Triggering sendMessage fallback..."
                )
        except Exception as e_url:
            logger.warning(f"Exception during Telegram sendVideo (URL): {e_url}")

    # 3. Resilient Fallback: sendMessage with direct Cloudinary video link + approval keyboard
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


def send_telegram_banner(text: str) -> Optional[int]:
    """Sends a clean informational Markdown notification to Telegram."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        return None

    url_message = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text[:3900],
        "parse_mode": "Markdown",
        "disable_web_page_preview": True
    }
    try:
        resp = requests.post(url_message, json=payload, timeout=20)
        if resp.status_code == 200:
            return resp.json().get("result", {}).get("message_id")
        payload.pop("parse_mode", None)
        resp2 = requests.post(url_message, json=payload, timeout=20)
        if resp2.status_code == 200:
            return resp2.json().get("result", {}).get("message_id")
    except Exception as e:
        logger.warning(f"Failed sending Telegram banner: {e}")
    return None
