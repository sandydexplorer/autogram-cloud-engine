"""
src/publish_handler.py

Automated Multi-Platform Publishing CLI Handler for AutoGram Cloud Engine:
- Invoked via GitHub Actions repository_dispatch when operator taps Telegram button.
- Actions: approve | regen | reject
- Simultaneous publishing to Instagram Reels & YouTube Shorts with synthetic disclosures
- Permanent 5 TB Google Drive archiving
- Immediate Cloudinary temporary buffer purge (keeps storage near 0 MB)
- Master Sheet synchronization & Telegram status reporting
"""

import os
import sys
import time
import argparse
import logging
import tempfile
import requests
from typing import Dict, Any, Optional, List, Tuple

from storage_utils import (
    find_row_by_post_id,
    update_content_schedule_status,
    upload_temp_to_cloudinary,
    delete_from_cloudinary,
    upload_to_google_drive,
    archive_to_google_drive,
    get_token_for_niche,
    get_master_spreadsheet
)

STORY_TEASER_SLOTS = {"midday", "night"}

logger = logging.getLogger("autogram.publisher")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


# ------------------------------------------------------------------------------
# 1. Instagram Reels Publisher via Meta Graph API v21.0
# ------------------------------------------------------------------------------
def publish_to_instagram_reels(
    ig_user_id: str,
    access_token: str,
    video_url: str,
    caption: str,
    cover_url: Optional[str] = None
) -> str:
    """
    Publishes a Reel to Instagram Creator Account via Graph API:
    1. Creates Reel Container with direct HTTPS .mp4 URL (from Cloudinary) and optional cover_url.
    2. Polls container status until FINISHED.
    3. Publishes container.
    Returns Instagram Media ID.
    """
    ig_user_id = (ig_user_id or "").strip()
    access_token = (access_token or "").strip()

    if not ig_user_id or not access_token or access_token == "INITIAL_SETUP_REQUIRED" or "your_" in access_token:
        logger.warning("Instagram credentials not configured for this niche; skipping Instagram publish")
        return ""

    logger.info(f"Initiating Instagram Reel creation for IG User: {ig_user_id}...")

    # Step 1: Create Container
    create_url = f"https://graph.facebook.com/v21.0/{ig_user_id}/media"
    payload = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "access_token": access_token
    }
    if cover_url:
        logger.info(f"Attaching custom cover URL to Instagram Reel container: {cover_url}")
        payload["cover_url"] = cover_url

    resp = requests.post(create_url, data=payload, timeout=60)
    if resp.status_code != 200:
        raise RuntimeError(f"Instagram Container creation failed: {resp.text}")

    container_id = resp.json().get("id")
    if not container_id:
        raise RuntimeError(f"Instagram Container ID missing in response: {resp.text}")
    logger.info(f"Reel Container created (ID: {container_id}). Waiting for Meta encoding...")

    # Step 2: Poll Container Status (capped at 24 iterations / 2 minutes max)
    status_url = f"https://graph.facebook.com/v21.0/{container_id}"
    status_params = {"fields": "status_code,status", "access_token": access_token}

    for attempt in range(24):
        time.sleep(5)
        st_resp = requests.get(status_url, params=status_params, timeout=60)
        if st_resp.status_code == 200:
            st_data = st_resp.json()
            st_code = st_data.get("status_code", "")
            logger.info(f"Encoding status check #{attempt+1}/24: {st_code}")
            if st_code == "FINISHED":
                break
            elif st_code in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Instagram media encoding returned {st_code}: {st_resp.text}")
        else:
            logger.warning(f"Status check failed: {st_resp.text}")
    else:
        raise TimeoutError(f"Instagram media container {container_id} did not finish encoding within 2 minutes (24 checks).")

    # Step 3: Publish Container
    publish_url = f"https://graph.facebook.com/v21.0/{ig_user_id}/media_publish"
    pub_payload = {
        "creation_id": container_id,
        "access_token": access_token
    }
    pub_resp = requests.post(publish_url, data=pub_payload, timeout=60)
    if pub_resp.status_code != 200:
        raise RuntimeError(f"Instagram Reel publish failed: {pub_resp.text}")

    ig_media_id = pub_resp.json().get("id")
    if not ig_media_id:
        raise RuntimeError(f"Instagram Reel Media ID missing in publish response: {pub_resp.text}")
    logger.info(f"[SUCCESS] Reel published live on Instagram! Media ID: {ig_media_id}")
    return ig_media_id


def _build_story_teaser_image(
    cover_url: Optional[str],
    topic_title: str,
    cta_keyword: str,
    niche: str,
    out_path: str
) -> bool:
    """
    Generates a clean 1080x1920 Story teaser card overlaid on the Reel cover image:
    - Top banner: 'NEW REEL JUST DROPPED'
    - Bottom CTA pill: 'COMMENT <CTA_KEYWORD> ON MY NEW REEL'
    Falls back cleanly to False if Pillow is unavailable.
    """
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        logger.warning("Pillow not available for Story teaser overlay.")
        return False

    width, height = 1080, 1920
    canvas = None
    if cover_url and cover_url.startswith("http"):
        try:
            r = requests.get(cover_url, timeout=20)
            if r.status_code == 200 and len(r.content) > 1024:
                with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp_cov:
                    tmp_cov.write(r.content)
                    tmp_cov_path = tmp_cov.name
                try:
                    canvas = Image.open(tmp_cov_path).convert("RGBA").resize((width, height), Image.Resampling.LANCZOS)
                finally:
                    if os.path.exists(tmp_cov_path):
                        os.remove(tmp_cov_path)
        except Exception as e:
            logger.warning(f"Could not download cover image for Story teaser ({e}); using clean branded backdrop.")

    if canvas is None:
        canvas = Image.new("RGBA", (width, height), (15, 23, 42, 255))

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    accent_map = {
        "indian_finance": (16, 185, 129, 240),
        "ai_workflows": (59, 130, 246, 240),
        "desi_fitness": (249, 115, 22, 240),
    }
    accent = accent_map.get(niche, (16, 185, 129, 240))

    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    font_lg = None
    font_md = None
    for fp in font_paths:
        if os.path.exists(fp):
            font_lg = ImageFont.truetype(fp, 44)
            font_md = ImageFont.truetype(fp, 34)
            break
    if font_lg is None:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()

    # Top announcement pill
    draw.rounded_rectangle([140, 170, 940, 265], radius=24, fill=accent)
    draw.text((540, 217), "NEW REEL JUST DROPPED", font=font_lg, fill=(255, 255, 255, 255), anchor="mm")

    # Bottom interactive-style prompt banner (drives viewers directly to the new Reel)
    draw.rounded_rectangle([80, 1520, 1000, 1740], radius=28, fill=(15, 23, 42, 235), outline=accent, width=5)
    kw = (cta_keyword or "GUIDE").strip().upper()
    draw.text((540, 1595), f"COMMENT '{kw}' ON THE NEW REEL", font=font_lg, fill=(250, 204, 21, 255), anchor="mm")
    draw.text((540, 1675), "TAP PROFILE ABOVE TO WATCH NOW", font=font_md, fill=(226, 232, 240, 255), anchor="mm")

    composed = Image.alpha_composite(canvas, overlay).convert("RGB")
    composed.save(out_path, quality=92)
    return True


def publish_to_instagram_story_teaser(
    ig_user_id: str,
    access_token: str,
    row_id: str,
    niche: str,
    topic_title: str,
    cta_keyword: str,
    cover_url: Optional[str] = None
) -> str:
    """
    Publishes a crisp 1080x1920 Story teaser card via Meta Graph API v21.0 (media_type=STORIES)
    using the Reel's cover image with a CTA overlay, then purges the temporary Cloudinary upload.
    """
    ig_user_id = (ig_user_id or "").strip()
    access_token = (access_token or "").strip()
    if not ig_user_id or not access_token:
        return ""

    tmp_story_path = os.path.join(tempfile.gettempdir(), f"story_{row_id}.jpg")
    story_cld_public_id = ""
    story_image_url = cover_url or ""

    try:
        built_card = _build_story_teaser_image(cover_url, topic_title, cta_keyword, niche, tmp_story_path)
        if built_card and os.path.exists(tmp_story_path):
            cld_story = upload_temp_to_cloudinary(
                tmp_story_path,
                public_id=f"story_{row_id}",
                resource_type="image"
            )
            story_image_url = cld_story.get("public_url", "") or story_image_url
            story_cld_public_id = cld_story.get("public_id", "")

        if not story_image_url:
            logger.warning("No Story teaser image URL available; skipping Story publish.")
            return ""

        create_url = f"https://graph.facebook.com/v21.0/{ig_user_id}/media"
        payload = {
            "media_type": "STORIES",
            "image_url": story_image_url,
            "access_token": access_token
        }
        resp = requests.post(create_url, data=payload, timeout=45)
        if resp.status_code != 200:
            raise RuntimeError(f"Story container creation failed: {resp.text}")

        container_id = resp.json().get("id")
        if not container_id:
            raise RuntimeError(f"Story container ID missing: {resp.text}")

        status_url = f"https://graph.facebook.com/v21.0/{container_id}"
        status_params = {"fields": "status_code,status", "access_token": access_token}
        for _ in range(12):
            time.sleep(3)
            st_resp = requests.get(status_url, params=status_params, timeout=30)
            if st_resp.status_code == 200:
                code = st_resp.json().get("status_code", "")
                if code == "FINISHED":
                    break
                if code in ("ERROR", "EXPIRED"):
                    raise RuntimeError(f"Story container failed with {code}: {st_resp.text}")

        pub_url = f"https://graph.facebook.com/v21.0/{ig_user_id}/media_publish"
        pub_resp = requests.post(pub_url, data={"creation_id": container_id, "access_token": access_token}, timeout=45)
        if pub_resp.status_code != 200:
            raise RuntimeError(f"Story publish failed: {pub_resp.text}")

        story_id = pub_resp.json().get("id", "")
        logger.info(f"[SUCCESS] Published Instagram Story teaser! Story ID: {story_id}")
        return story_id
    finally:
        if os.path.exists(tmp_story_path):
            os.remove(tmp_story_path)
        if story_cld_public_id:
            delete_from_cloudinary(story_cld_public_id, resource_type="image")


def post_instagram_initial_comment(
    ig_media_id: str,
    access_token: str,
    cta_keyword: str
) -> str:
    """Posts an engaging initial CTA comment on the newly published Reel to spark comment triggers."""
    if not ig_media_id or not access_token:
        return ""
    kw = (cta_keyword or "GUIDE").strip().upper()
    comment_text = f"Comment '{kw}' below and I'll send you the exact step-by-step guide! 👇🔥"
    url = f"https://graph.facebook.com/v21.0/{ig_media_id}/comments"
    resp = requests.post(url, data={"message": comment_text, "access_token": access_token}, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"IG initial comment failed ({resp.status_code}): {resp.text}")
    comment_id = resp.json().get("id", "")
    logger.info(f"Posted initial CTA comment '{kw}' on IG Reel {ig_media_id} (Comment ID: {comment_id}).")
    return comment_id


# ------------------------------------------------------------------------------
# 2. YouTube Shorts Publisher via Data API v3 (Dual-GCP Quota Balancer)
# ------------------------------------------------------------------------------
def count_today_published_for_niche(niche: str) -> int:
    """Counts how many rows for this niche were marked PUBLISHED or PARTIAL_PUBLISH today (IST)."""
    try:
        sh = get_master_spreadsheet()
        ws = sh.worksheet("Content_Schedule")
        records = ws.get_all_values()
        if len(records) <= 1:
            return 0
        from datetime import datetime, timezone, timedelta
        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        today_ist_prefix = ist_now.strftime("%Y-%m-%d")
        count = 0
        for row in records[1:]:
            if len(row) > 11:
                row_time = row[1]
                row_niche = row[2]
                row_status = row[11]
                if row_niche == niche and row_status in ("PUBLISHED", "PARTIAL_PUBLISH"):
                    if today_ist_prefix in row_time:
                        count += 1
        return count
    except Exception as e:
        logger.warning(f"Could not check today's published count in Google Sheet: {e}")
        return 0


def get_youtube_oauth_credentials(niche: str, prefer_backup: bool = False) -> Tuple[str, str, str]:
    """
    Resolves YouTube OAuth credentials using Dual-GCP Quota Balancer:
    - Channel 3 (desi_fitness): Uses secondary GCP project (YT_CLIENT_ID_2 / YT_CLIENT_SECRET_2) when configured.
    - Channel 2 (ai_workflows): Uses primary credentials, or secondary backup if prefer_backup=True.
    - Channel 1 (indian_finance): Always uses primary credentials.
    """
    client_id_1 = (os.getenv("YT_CLIENT_ID") or "").strip()
    client_secret_1 = (os.getenv("YT_CLIENT_SECRET") or "").strip()
    client_id_2 = (os.getenv("YT_CLIENT_ID_2") or "").strip()
    client_secret_2 = (os.getenv("YT_CLIENT_SECRET_2") or "").strip()

    refresh_token_1 = (os.getenv("YT_REFRESH_TOKEN_1") or "").strip()
    refresh_token_2 = (os.getenv("YT_REFRESH_TOKEN_2") or "").strip()
    refresh_token_3 = (os.getenv("YT_REFRESH_TOKEN_3") or "").strip()
    refresh_token_2_backup = (os.getenv("YT_REFRESH_TOKEN_2_BACKUP") or "").strip()

    if niche == "desi_fitness":
        if client_id_2 and client_secret_2 and refresh_token_3:
            logger.info("Channel 3 (desi_fitness): Routing to secondary GCP project (YT_CLIENT_ID_2).")
            return client_id_2, client_secret_2, refresh_token_3
        logger.info("Channel 3 (desi_fitness): Using primary GCP project.")
        return client_id_1, client_secret_1, refresh_token_3

    elif niche == "ai_workflows":
        if prefer_backup and client_id_2 and client_secret_2 and refresh_token_2_backup:
            logger.info("Channel 2 (ai_workflows): Routing to secondary GCP project backup credentials.")
            return client_id_2, client_secret_2, refresh_token_2_backup
        return client_id_1, client_secret_1, refresh_token_2

    else:
        # indian_finance
        return client_id_1, client_secret_1, refresh_token_1


def refresh_youtube_access_token_with_creds(client_id: str, client_secret: str, refresh_token: str) -> str:
    """Exchanges YouTube OAuth2 refresh token for a short-lived access token."""
    if not client_id or not client_secret or not refresh_token:
        raise ValueError("YouTube OAuth credentials missing in environment.")

    token_url = "https://oauth2.googleapis.com/token"
    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token"
    }
    resp = requests.post(token_url, data=payload, timeout=60)
    if resp.status_code != 200:
        raise RuntimeError(f"YouTube token refresh failed ({resp.status_code}): {resp.text}")

    token_data = resp.json()
    access_token = token_data.get("access_token")
    if not access_token:
        raise RuntimeError(f"access_token missing in YouTube token response: {token_data}")
    return access_token


def _execute_youtube_upload(access_token: str, video_path: str, metadata: dict) -> str:
    """Performs 2-step resumable upload to YouTube Data API v3."""
    init_url = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "video/mp4"
    }
    init_resp = requests.post(init_url, headers=headers, json=metadata, timeout=60)
    if init_resp.status_code != 200:
        raise RuntimeError(f"YouTube resumable upload init failed ({init_resp.status_code}): {init_resp.text}")

    upload_location = init_resp.headers.get("Location")
    if not upload_location:
        raise RuntimeError(f"YouTube resumable upload location header missing: {init_resp.headers}")

    file_size = os.path.getsize(video_path)
    with open(video_path, "rb") as f:
        put_headers = {
            "Content-Type": "video/mp4",
            "Content-Length": str(file_size)
        }
        upload_resp = requests.put(upload_location, headers=put_headers, data=f, timeout=120)

    if upload_resp.status_code not in (200, 201):
        raise RuntimeError(f"YouTube binary upload failed ({upload_resp.status_code}): {upload_resp.text}")

    yt_id = upload_resp.json().get("id")
    if not yt_id:
        raise RuntimeError(f"YouTube upload ID missing in response: {upload_resp.text}")
    logger.info(f"[SUCCESS] Video published live to YouTube Shorts! ID: {yt_id}")
    return yt_id


def publish_to_youtube_shorts(
    niche: str,
    video_path: str,
    title: str,
    description: str,
    tags: Optional[list] = None
) -> str:
    """
    Uploads vertical video as YouTube Short with video-matched metadata and 2026 Altered/Synthetic disclosures.
    Uses Dual-GCP Quota Balancer:
    - Channel 3 (desi_fitness): Uses secondary GCP project when configured.
    - Channel 2 (ai_workflows): Switches to secondary GCP project if >= 2 videos published today or on 403 quotaExceeded.
    Returns YouTube Video ID.
    """
    tag_elements = tags or ["Shorts", "India", niche]
    tags_line = " ".join([f"#{t}" if not t.startswith("#") else t for t in tag_elements])
    full_description = (
        f"{description}\n\n"
        f"{tags_line}\n\n"
        "─── 2026 TRANSPARENCY & EDUCATIONAL NOTICE ───\n"
        "This content includes educational comparisons and synthetically assisted visuals.\n"
        "#Shorts #India"
    )

    clean_title = title if len(title) <= 52 else title[:50] + "..."
    metadata = {
        "snippet": {
            "title": f"{clean_title} #Shorts",
            "description": full_description,
            "categoryId": "27",  # Education
            "tags": [t.replace("#", "") for t in tag_elements]
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False
        }
    }

    # Determine whether to proactively prefer backup GCP project
    prefer_backup = False
    has_backup_for_ch2 = bool(os.getenv("YT_CLIENT_ID_2") and os.getenv("YT_REFRESH_TOKEN_2_BACKUP"))
    if niche == "ai_workflows" and has_backup_for_ch2:
        today_published = count_today_published_for_niche("ai_workflows")
        if today_published >= 2:
            logger.info(f"Channel 2 (ai_workflows) already has {today_published} published videos today. Proactively using secondary GCP quota balancer.")
            prefer_backup = True

    cid, csec, rtoken = get_youtube_oauth_credentials(niche, prefer_backup=prefer_backup)
    try:
        access_token = refresh_youtube_access_token_with_creds(cid, csec, rtoken)
    except Exception as e_refresh:
        # If Channel 3 (desi_fitness) failed with invalid_client/unauthorized on Project 2, safely fallback to Project 1
        cid_2 = (os.getenv("YT_CLIENT_ID_2") or "").strip()
        if niche == "desi_fitness" and cid == cid_2:
            logger.warning(f"Channel 3 (desi_fitness) token refresh failed on Project 2 ({e_refresh}). Falling back to primary GCP credentials...")
            cid_1 = (os.getenv("YT_CLIENT_ID") or "").strip()
            csec_1 = (os.getenv("YT_CLIENT_SECRET") or "").strip()
            access_token = refresh_youtube_access_token_with_creds(cid_1, csec_1, rtoken)
            cid, csec = cid_1, csec_1
        else:
            raise

    try:
        return _execute_youtube_upload(access_token, video_path, metadata)
    except Exception as e:
        err_msg = str(e).lower()
        is_quota = "quotaexceeded" in err_msg or "403" in err_msg or "quota" in err_msg
        if is_quota and niche == "ai_workflows" and not prefer_backup and has_backup_for_ch2:
            logger.warning("YouTube quotaExceeded on primary credentials for Channel 2. Automatically failing over to secondary GCP project...")
            cid_b, csec_b, rtoken_b = get_youtube_oauth_credentials(niche, prefer_backup=True)
            token_backup = refresh_youtube_access_token_with_creds(cid_b, csec_b, rtoken_b)
            return _execute_youtube_upload(token_backup, video_path, metadata)
        raise


# ------------------------------------------------------------------------------
# 3. Telegram Feedback
# ------------------------------------------------------------------------------
def send_telegram_feedback(text: str):
    """Sends confirmation text message to operator's Telegram with fallback."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        return

    safe_text = text if len(text) <= 3900 else (text[:3850].rstrip() + "...")
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": safe_text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": False
    }
    try:
        resp = requests.post(url, json=payload, timeout=30)
        if resp.status_code != 200:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=30)
    except Exception as e:
        logger.warning(f"Could not send Telegram feedback ({e}). Retrying without Markdown...")
        try:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=30)
        except Exception:
            pass


# ------------------------------------------------------------------------------
# 4. Main Action Processing
# ------------------------------------------------------------------------------
def handle_action(action: str, row_id: str):
    logger.info(f"Processing action '{action}' for Post_ID: {row_id}...")

    row_info = find_row_by_post_id(row_id)
    if not row_info:
        logger.error(f"Post_ID '{row_id}' not found in Google Sheets.")
        send_telegram_feedback(f"⚠️ Error: Post `{row_id}` not found in Google Sheet.")
        return

    row_num = row_info["row_number"]
    row = row_info["values"]

    # Schema mapping:
    # 0: Post_ID, 1: Timestamp_IST, 2: Niche, 3: Topic_Title, 4: Script_Hook,
    # 5: Full_Script, 6: Broll_Queries, 7: Caption, 8: Hashtags, 9: Cover_URL,
    # 10: Category_Pill, 11: Status, 12: Telegram_Msg_ID, 13: Public_MP4_URL,
    # 14: Cloudinary_Public_ID, 15: Media_License_Log
    niche = row[2]
    topic_title = row[3]
    full_script = row[5]
    caption_text = row[7] if len(row) > 7 and row[7] else ""
    hashtags_str = row[8] if len(row) > 8 and row[8] else ""
    cover_url = row[9] if len(row) > 9 and row[9].startswith("http") else None
    row_status = (row[11] if len(row) > 11 else "").strip().upper()
    public_mp4_url = row[13] if len(row) > 13 else ""
    cloudinary_public_id = row[14] if len(row) > 14 else ""
    existing_drive_id = (row[16] if len(row) > 16 else "").strip()
    existing_yt_id = (row[17] if len(row) > 17 else "").strip()
    existing_ig_id = (row[18] if len(row) > 18 else "").strip()
    cta_keyword = (row[20] if len(row) > 20 and row[20] else "GUIDE").strip().upper()
    row_slot = (row[23] if len(row) > 23 else "").strip().lower()

    # --------------------------------------------------------------------------
    # IDEMPOTENCY & DUPLICATE-PUBLISH GUARD
    # --------------------------------------------------------------------------
    ig_creds = get_token_for_niche(niche)
    ig_user_id = (ig_creds.get("user_id") or "").strip()
    ig_token = (ig_creds.get("access_token") or "").strip()
    ig_configured = bool(ig_user_id and ig_token and ig_token != "INITIAL_SETUP_REQUIRED" and "your_" not in ig_token)

    is_fully_published = (
        row_status == "PUBLISHED"
        or (bool(existing_yt_id) and (not ig_configured or bool(existing_ig_id)))
    )

    if is_fully_published:
        logger.info(
            f"Idempotency guard: Post_ID '{row_id}' is already PUBLISHED "
            f"(Status={row_status}, YT={existing_yt_id}, IG={existing_ig_id}). Skipping action '{action}'."
        )
        yt_line = f"📺 *YouTube Shorts:* https://youtube.com/shorts/{existing_yt_id}\n" if existing_yt_id else ""
        ig_line = f"📸 *Instagram Media ID:* `{existing_ig_id}`\n" if existing_ig_id else ""
        send_telegram_feedback(
            f"ℹ️ *ALREADY PUBLISHED — DUPLICATE ACTION BLOCKED*\n\n"
            f"📌 *Niche:* `{niche}`\n"
            f"🏷️ *Title:* *{topic_title}*\n"
            f"🆔 *Job ID:* `{row_id}`\n\n"
            f"This video was already posted earlier, so `{action}` was safely skipped to prevent duplicate uploads.\n"
            f"{yt_line}{ig_line}".strip()
        )
        return

    if row_status == "PUBLISHING" and action == "approve":
        logger.info(f"Concurrent publish lock active for '{row_id}'; ignoring duplicate tap.")
        send_telegram_feedback(
            f"⏳ *PUBLISH ALREADY IN PROGRESS*\n\n"
            f"`{row_id}` is currently being published. Ignoring duplicate tap."
        )
        return

    if row_status in ("REJECTED", "REGENERATING", "SUPERSEDED", "EXPIRED") and action == "approve":
        logger.info(f"Blocked 'approve' for '{row_id}' because status is '{row_status}'.")
        send_telegram_feedback(
            f"ℹ️ *CANNOT PUBLISH — STATUS IS {row_status}*\n\n"
            f"🆔 *Job ID:* `{row_id}`\n"
            f"This draft was already marked `{row_status}` and its temporary buffer is no longer active."
        )
        return

    if row_status == "REJECTED" and action == "reject":
        logger.info(f"Post '{row_id}' is already REJECTED; skipping duplicate reject.")
        return

    # --------------------------------------------------------------------------
    # ACTION: REJECT
    # --------------------------------------------------------------------------
    if action == "reject":
        delete_from_cloudinary(cloudinary_public_id, resource_type="video")
        if cloudinary_public_id:
            delete_from_cloudinary(f"cover_{cloudinary_public_id.replace('reel_', '')}", resource_type="image")
        update_content_schedule_status(row_num, status="REJECTED")
        send_telegram_feedback(
            f"❌ *POST REJECTED & DISCARDED*\n\n"
            f"📌 *Niche:* `{niche}`\n"
            f"🏷️ *Title:* {topic_title}\n\n"
            f"Temporary Cloudinary storage has been purged."
        )
        return

    # --------------------------------------------------------------------------
    # ACTION: REGENERATE
    # --------------------------------------------------------------------------
    if action == "regen":
        delete_from_cloudinary(cloudinary_public_id, resource_type="video")
        if cloudinary_public_id:
            delete_from_cloudinary(f"cover_{cloudinary_public_id.replace('reel_', '')}", resource_type="image")
        update_content_schedule_status(row_num, status="REGENERATING")
        send_telegram_feedback(
            f"🔄 *REGENERATING CONCEPT & SCRIPT*\n\n"
            f"Scouting fresh Indian trend signals for `{niche}` now..."
        )
        import subprocess
        subprocess.run([sys.executable, "src/trend_and_render.py", "--niche", niche], check=True)
        return

    # --------------------------------------------------------------------------
    # ACTION: APPROVE & PUBLISH (With Smart Resume & Cloudinary Retry)
    # --------------------------------------------------------------------------
    if action == "approve":
        # Lock row immediately so double-clicks cannot trigger parallel double uploads
        update_content_schedule_status(row_num, status="PUBLISHING")
        send_telegram_feedback(f"⏳ *Publishing Post:* \"{topic_title}\" to Instagram Reels & YouTube Shorts...")

        # 1. Download video from Cloudinary to temp file (with 3x retry & HTTP status diagnostics)
        tmp_vid_path = ""
        last_status = None
        last_err = ""
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp_vid:
            tmp_vid_path = tmp_vid.name

        downloaded_ok = False
        if public_mp4_url and public_mp4_url.startswith("http"):
            for attempt in range(3):
                try:
                    logger.info(f"Downloading video from Cloudinary (attempt {attempt + 1}/3): {public_mp4_url}")
                    r = requests.get(public_mp4_url, stream=True, timeout=60)
                    last_status = r.status_code
                    if r.status_code == 200:
                        with open(tmp_vid_path, "wb") as f_out:
                            for chunk in r.iter_content(chunk_size=65536):
                                f_out.write(chunk)
                        if os.path.exists(tmp_vid_path) and os.path.getsize(tmp_vid_path) > 2048:
                            downloaded_ok = True
                            break
                        last_err = f"Downloaded file too small ({os.path.getsize(tmp_vid_path)} bytes)"
                    elif r.status_code in (404, 410):
                        last_err = f"HTTP {r.status_code} (Asset no longer on Cloudinary)"
                        logger.error(f"Cloudinary returned HTTP {r.status_code} for {public_mp4_url}")
                        break
                    else:
                        last_err = f"HTTP {r.status_code}: {r.text[:150]}"
                        logger.warning(f"Cloudinary download attempt {attempt + 1}/3 failed: {last_err}")
                except Exception as dl_err:
                    last_err = str(dl_err)
                    logger.warning(f"Cloudinary download attempt {attempt + 1}/3 exception: {dl_err}")
                if attempt < 2:
                    time.sleep(2 ** (attempt + 1))
        else:
            last_err = "Public_MP4_URL missing or invalid in Google Sheet"

        if not downloaded_ok:
            if os.path.exists(tmp_vid_path):
                os.remove(tmp_vid_path)
            expired_or_missing = last_status in (404, 410)
            new_status = "EXPIRED" if expired_or_missing else (
                "PARTIAL_PUBLISH" if (existing_yt_id or existing_ig_id) else "PUBLISH_FAILED"
            )
            update_content_schedule_status(
                row_num,
                status=new_status,
                error_log=f"Cloudinary download failed: {last_err}"[:250]
            )
            send_telegram_feedback(
                f"❌ *CANNOT DOWNLOAD VIDEO FOR PUBLISHING*\n\n"
                f"📌 *Niche:* `{niche}`\n"
                f"🏷️ *Title:* *{topic_title}*\n"
                f"🆔 *Job ID:* `{row_id}`\n"
                f"⚠️ *Reason:* `{last_err}`\n"
                f"📊 *Sheet Status Updated:* `{new_status}`"
            )
            raise RuntimeError(f"Could not download video from Cloudinary URL ({last_err}): {public_mp4_url}")

        status_committed = False
        try:
            # 2. Instagram Reels Publish (Skip if unconfigured OR already published in a prior PARTIAL_PUBLISH)
            ig_media_id = existing_ig_id
            ig_error = ""

            if not ig_configured:
                logger.warning("Instagram credentials not configured for this niche; skipping Instagram publish")
            elif existing_ig_id:
                logger.info(f"Smart Resume: Instagram Reel already published (ID: {existing_ig_id}); skipping duplicate IG upload.")
            else:
                try:
                    if caption_text:
                        ig_caption = f"{topic_title}\n\n{caption_text}\n\n{hashtags_str}".strip()
                    else:
                        default_tags = hashtags_str or "#Shorts #ReelsIndia #Creator"
                        ig_caption = f"{topic_title}\n\n{full_script}\n\n{default_tags}".strip()
                    ig_media_id = publish_to_instagram_reels(
                        ig_user_id=ig_user_id,
                        access_token=ig_token,
                        video_url=public_mp4_url,
                        caption=ig_caption,
                        cover_url=cover_url
                    )
                except Exception as e_ig:
                    logger.exception(f"Instagram publishing failed: {e_ig}")
                    ig_error = str(e_ig)

            # 3. YouTube Shorts Publish (Skip if already published in a prior PARTIAL_PUBLISH)
            yt_id = existing_yt_id
            yt_error = ""
            if existing_yt_id:
                logger.info(f"Smart Resume: YouTube Short already published (ID: {existing_yt_id}); skipping duplicate YT upload.")
            else:
                try:
                    tag_list = [t.replace("#", "").strip() for t in hashtags_str.split() if t.strip()]
                    yt_description = f"{caption_text}\n\n{full_script}" if caption_text else full_script
                    yt_id = publish_to_youtube_shorts(
                        niche=niche,
                        video_path=tmp_vid_path,
                        title=topic_title,
                        description=yt_description,
                        tags=tag_list or ["Shorts", "India", niche]
                    )
                except Exception as e_yt:
                    logger.exception(f"YouTube Shorts publishing failed: {e_yt}")
                    yt_error = str(e_yt)

            # 4. Permanent 5 TB Google Drive Archive (Skip if already archived)
            drive_id, web_view_link = existing_drive_id, ""
            drive_error = ""
            if not existing_drive_id:
                try:
                    drive_id, web_view_link = upload_to_google_drive(tmp_vid_path, niche, f"{row_id}.mp4")
                except Exception as e_drive:
                    drive_error = str(e_drive)
                    logger.warning(f"Google Drive archiving encountered non-fatal error: {e_drive}")

            # Determine Platform Outcomes
            # If IG was configured, it must have succeeded; if not configured, it's considered skipped/ok
            ig_ok = bool(ig_media_id) if ig_configured else True
            yt_ok = bool(yt_id)

            if ig_ok and yt_ok:
                # 4b. Smart Story Teaser (Peak slots: midday & night) + Initial CTA Comment (non-fatal)
                ig_story_status = "Skipped (non-peak slot)"
                ig_comment_status = "Skipped"
                if ig_media_id:
                    try:
                        cmt_id = post_instagram_initial_comment(ig_media_id, ig_token, cta_keyword)
                        ig_comment_status = f"Posted (`{cmt_id}`)" if cmt_id else "Posted"
                    except Exception as e_cmt:
                        logger.warning(f"Non-fatal initial CTA comment warning: {e_cmt}")
                        ig_comment_status = f"Skipped ({str(e_cmt)[:60]})"

                    publish_all_stories = os.getenv("IG_STORY_ALL_SLOTS", "").strip().lower() == "true"
                    if row_slot in STORY_TEASER_SLOTS or publish_all_stories:
                        try:
                            story_id = publish_to_instagram_story_teaser(
                                ig_user_id=ig_user_id,
                                access_token=ig_token,
                                row_id=row_id,
                                niche=niche,
                                topic_title=topic_title,
                                cta_keyword=cta_keyword,
                                cover_url=cover_url
                            )
                            ig_story_status = f"Posted (`{story_id}`)" if story_id else "Skipped"
                        except Exception as e_story:
                            logger.warning(f"Non-fatal Instagram Story teaser warning: {e_story}")
                            ig_story_status = f"Failed ({str(e_story)[:60]})"

                # 5. Purge Cloudinary Temporary Buffer (Zero storage left behind)
                delete_from_cloudinary(cloudinary_public_id, resource_type="video")
                if cloudinary_public_id:
                    delete_from_cloudinary(f"cover_{cloudinary_public_id.replace('reel_', '')}", resource_type="image")

                # 6. Update Master Google Sheet
                update_content_schedule_status(
                    row_num,
                    status="PUBLISHED",
                    drive_id=drive_id,
                    yt_id=yt_id,
                    ig_id=ig_media_id
                )
                status_committed = True

                # 7. Notify Operator with Live Links
                if web_view_link:
                    drive_link_str = f"[View on Drive]({web_view_link}) (`{drive_id}`)"
                elif drive_id:
                    drive_link_str = f"`{drive_id}`"
                elif drive_error:
                    drive_link_str = f"Failed ({drive_error[:100]})"
                else:
                    drive_link_str = "Not Archived"
                ig_status_str = f"`{ig_media_id}`" if ig_media_id else "Skipped (Not Configured)"
                ig_growth_lines = (
                    f"📲 *IG Story Teaser:* {ig_story_status}\n"
                    f"💬 *IG CTA Comment:* {ig_comment_status}\n"
                ) if ig_media_id else ""
                confirmation_msg = (
                    f"🚀 *PUBLISHED LIVE TO ALL PLATFORMS!*\n\n"
                    f"📌 *Niche:* `{niche}`\n"
                    f"🏷️ *Title:* *{topic_title}*\n\n"
                    f"📺 *YouTube Shorts:* https://youtube.com/shorts/{yt_id}\n"
                    f"📸 *Instagram Reel ID:* {ig_status_str}\n"
                    f"{ig_growth_lines}\n"
                    f"💾 *5 TB Google Drive Archive:* {drive_link_str}\n"
                    f"🧹 *Cloudinary Buffer:* Purged (0 MB used)"
                )
                send_telegram_feedback(confirmation_msg)

            elif yt_ok or ig_media_id:
                # PARTIAL PUBLISH: Exactly one succeeded, one failed
                # DO NOT delete Cloudinary buffer so assets remain preserved for retry
                err_parts = []
                if ig_error:
                    err_parts.append(f"IG: {ig_error[:100]}")
                if yt_error:
                    err_parts.append(f"YT: {yt_error[:100]}")
                err_summary = "; ".join(err_parts)[:250]

                update_content_schedule_status(
                    row_num,
                    status="PARTIAL_PUBLISH",
                    drive_id=drive_id,
                    yt_id=yt_id,
                    ig_id=ig_media_id,
                    error_log=err_summary
                )
                status_committed = True

                yt_status_str = f"https://youtube.com/shorts/{yt_id}" if yt_id else f"FAILED ({yt_error[:120]})"
                ig_status_str = f"`{ig_media_id}`" if ig_media_id else f"FAILED ({ig_error[:120]})"
                drive_link_str = f"[View on Drive]({web_view_link})" if web_view_link else f"`{drive_id}`"

                partial_msg = (
                    f"⚠️ *PARTIAL PUBLISH ALERT!*\n\n"
                    f"📌 *Niche:* `{niche}`\n"
                    f"🏷️ *Title:* *{topic_title}*\n\n"
                    f"📺 *YouTube Shorts:* {yt_status_str}\n"
                    f"📸 *Instagram Reel:* {ig_status_str}\n\n"
                    f"💾 *Drive Archive:* {drive_link_str}\n"
                    f"🔒 *Cloudinary Buffer:* Preserved for retry without re-rendering.\n"
                    f"🔗 *Video URL:* {public_mp4_url}"
                )
                send_telegram_feedback(partial_msg)

            else:
                # BOTH FAILED
                err_parts = []
                if ig_error:
                    err_parts.append(f"IG: {ig_error[:100]}")
                if yt_error:
                    err_parts.append(f"YT: {yt_error[:100]}")
                err_summary = "; ".join(err_parts)[:250] or "Publishing failed on both platforms"

                update_content_schedule_status(
                    row_num,
                    status="PUBLISH_FAILED",
                    drive_id=drive_id,
                    yt_id=yt_id,
                    ig_id=ig_media_id,
                    error_log=err_summary
                )
                status_committed = True
                failure_msg = (
                    f"❌ *PUBLISH FAILED ON ALL PLATFORMS*\n\n"
                    f"📌 *Niche:* `{niche}`\n"
                    f"🏷️ *Title:* *{topic_title}*\n\n"
                    f"⚠️ *Errors:*\n"
                    f"• YouTube: {yt_error[:150] or 'N/A'}\n"
                    f"• Instagram: {ig_error[:150] or 'N/A'}\n\n"
                    f"🔒 *Cloudinary Buffer:* Preserved.\n"
                    f"🔗 *Video URL:* {public_mp4_url}"
                )
                send_telegram_feedback(failure_msg)
                raise RuntimeError(f"Publish failed on all platforms: {err_summary}")

        except Exception as e:
            if not status_committed:
                try:
                    update_content_schedule_status(
                        row_num,
                        status="PUBLISH_FAILED",
                        error_log=f"Unexpected error: {str(e)}"[:250]
                    )
                except Exception as sheet_err:
                    logger.warning(f"Could not revert PUBLISHING status on row #{row_num}: {sheet_err}")
            if "status=" not in str(e):
                logger.exception(f"Unexpected publishing handler failure: {e}")
            raise
        finally:
            if tmp_vid_path and os.path.exists(tmp_vid_path):
                os.remove(tmp_vid_path)


def main():
    parser = argparse.ArgumentParser(description="AutoGram Multi-Platform Publish Handler")
    parser.add_argument("--action", choices=["approve", "regen", "reject"], required=True)
    parser.add_argument("--row_id", required=True, help="Post_ID / Job ID")
    args = parser.parse_args()

    handle_action(args.action, args.row_id)


if __name__ == "__main__":
    main()
