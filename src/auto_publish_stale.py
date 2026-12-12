"""
src/auto_publish_stale.py

30-Minute Review Timer & Catch-Up Auto-Publisher for AutoGram Cloud Engine:
- Primary Rule (Notified_UTC):
  Tracks the exact UTC timestamp when a Telegram notification was sent (row[24]: Notified_UTC).
  If a PENDING_APPROVAL video has NOT been manually approved, regenerated, or rejected within
  --grace-minutes (default 30 minutes) of its Telegram message, it is automatically published.
- Catch-Up Queued Rescue (when --catch-up is enabled):
  Also rescues rows stuck in QUEUED_<SLOT> ONLY after that slot's notification time + 45 min
  grace period has passed in IST (morning >= 07:45, midday >= 12:45, evening >= 18:45, night >= 21:45),
  so pre-rendered videos are never published early before their scheduled notification time.
- Built-in Duplicate Guard & Expiry Cleanup:
  Skips any row already PUBLISHED/REJECTED/has YouTube or Instagram ID, verifies Cloudinary
  reachability first, and marks 404/410 assets as EXPIRED instead of crashing.
"""

import os
import sys
import time
import argparse
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple

import requests

from storage_utils import (
    get_master_spreadsheet,
    update_content_schedule_status
)
from publish_handler import handle_action, send_telegram_feedback

logger = logging.getLogger("autogram.auto_publish")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

IST_TZ = timezone(timedelta(hours=5, minutes=30))
SLOT_ORDER = ["morning", "midday", "evening", "night"]

# Earliest IST minute of day when an un-notified QUEUED_<SLOT> can be rescued (45m past notification time):
# morning: 07:45 IST (465), midday: 12:45 IST (765), evening: 18:45 IST (1125), night: 21:45 IST (1305)
SLOT_RESCUE_CUTOFF_IST_MIN = {
    "morning": 7 * 60 + 45,
    "midday": 12 * 60 + 45,
    "evening": 18 * 60 + 45,
    "night": 21 * 60 + 45,
}


def _parse_row_created_utc(timestamp_ist_str: str, job_id: str) -> Optional[datetime]:
    """
    Parses creation timestamp as UTC datetime from Timestamp_IST ('YYYY-MM-DD HH:MM:SS IST'),
    falling back to the Unix epoch embedded in job_id ('<niche>_<epoch>_<hex>').
    """
    if timestamp_ist_str:
        clean_ts = timestamp_ist_str.replace("IST", "").strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt_ist = datetime.strptime(clean_ts, fmt).replace(tzinfo=IST_TZ)
                return dt_ist.astimezone(timezone.utc)
            except ValueError:
                continue

    if job_id and "_" in job_id:
        parts = job_id.split("_")
        if len(parts) >= 2 and parts[-2].isdigit():
            try:
                epoch_val = int(parts[-2])
                return datetime.fromtimestamp(epoch_val, tz=timezone.utc)
            except (ValueError, OSError):
                pass
    return None


def _parse_notified_utc(notified_utc_str: str) -> Optional[datetime]:
    """Parses Notified_UTC ('YYYY-MM-DD HH:MM:SS UTC') into a timezone-aware UTC datetime."""
    if not notified_utc_str:
        return None
    clean_ts = notified_utc_str.replace("UTC", "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(clean_ts, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _is_slot_rescue_due(row_slot: str, created_utc: datetime, now_utc: datetime) -> bool:
    """
    Returns True if a QUEUED_<SLOT> video is overdue for rescue:
    - Always False if rendered < 45 min ago.
    - Otherwise True if today's IST clock has passed the slot's notification + 45m cutoff
      OR if the row was created on an earlier IST calendar date (missed yesterday).
    """
    age_minutes = (now_utc - created_utc).total_seconds() / 60.0
    if age_minutes < 45.0:
        return False

    now_ist = now_utc.astimezone(IST_TZ)
    created_ist = created_utc.astimezone(IST_TZ)
    if created_ist.date() < now_ist.date():
        return True

    cutoff_min = SLOT_RESCUE_CUTOFF_IST_MIN.get(row_slot)
    if cutoff_min is None:
        return False
    now_ist_min = now_ist.hour * 60 + now_ist.minute
    return now_ist_min >= cutoff_min


def _check_url_reachable(url: str) -> int:
    """Checks if Cloudinary asset URL is still available. Returns HTTP status code or 0 on error."""
    if not url or not url.startswith("http"):
        return 404
    try:
        r = requests.head(url, allow_redirects=True, timeout=15)
        if r.status_code == 405:
            with requests.get(url, stream=True, timeout=15) as r_get:
                return r_get.status_code
        return r.status_code
    except Exception as e:
        logger.warning(f"URL reachability check failed for {url}: {e}")
        return 0


def run_auto_publish(
    slot: str = "",
    grace_minutes: float = 30.0,
    max_age_hours: float = 18.0,
    max_per_niche: Optional[int] = None,
    catch_up: bool = False,
    dry_run: bool = False
) -> int:
    """
    Auto-publishes any PENDING_APPROVAL post untouched for >= grace_minutes (default 30 min)
    after its Telegram notification was sent, plus overdue QUEUED_<SLOT> rows when catch_up=True.
    Returns count of auto-published videos.
    """
    slot_clean = (slot or "").strip().lower()
    if max_per_niche is None:
        max_per_niche = 1 if (slot_clean or catch_up) else 2

    if slot_clean and catch_up and slot_clean in SLOT_ORDER:
        target_slots = SLOT_ORDER[:SLOT_ORDER.index(slot_clean) + 1]
    elif slot_clean:
        target_slots = [slot_clean]
    else:
        target_slots = []

    sh = get_master_spreadsheet()
    ws = sh.worksheet("Content_Schedule")
    rows = ws.get_all_values()

    if len(rows) <= 1:
        logger.info("Content_Schedule is empty; nothing to auto-publish.")
        return 0

    now_utc = datetime.now(timezone.utc)
    published_count_by_key: Dict[Tuple[str, str], int] = {}
    auto_published = 0

    # Iterate newest-first so latest daily slot row wins
    indexed_rows = list(enumerate(rows[1:], start=2))
    indexed_rows.reverse()

    for idx, row in indexed_rows:
        if len(row) < 14:
            continue

        job_id = row[0].strip()
        ts_str = row[1].strip()
        niche = row[2].strip()
        topic_title = row[3].strip()
        status = row[11].strip().upper()
        public_mp4_url = row[13].strip()
        existing_yt_id = row[17].strip() if len(row) > 17 else ""
        existing_ig_id = row[18].strip() if len(row) > 18 else ""
        row_slot = row[23].strip().lower() if len(row) > 23 else ""
        notified_utc_str = row[24].strip() if len(row) > 24 else ""
        if not row_slot and status.startswith("QUEUED_"):
            row_slot = status.replace("QUEUED_", "").lower()

        # Never touch rows that already have a live platform ID
        if existing_yt_id or existing_ig_id:
            if status in ("PENDING_APPROVAL", "QUEUED_MORNING", "QUEUED_MIDDAY", "QUEUED_EVENING", "QUEUED_NIGHT"):
                logger.info(f"Skipping row #{idx} ({job_id}): already has platform ID (YT={existing_yt_id}, IG={existing_ig_id}).")
            continue

        created_utc = _parse_row_created_utc(ts_str, job_id)
        if not created_utc:
            logger.debug(f"Could not determine age for row #{idx} ({job_id}); skipping.")
            continue

        age_hours = (now_utc - created_utc).total_seconds() / 3600.0
        notified_dt = _parse_notified_utc(notified_utc_str)
        is_overdue_queued = False

        if status == "PENDING_APPROVAL":
            if age_hours > 36.0 and slot_clean:
                continue

            if notified_dt is not None:
                # Primary 30-minute review window from exact Telegram notification timestamp
                elapsed_min = (now_utc - notified_dt).total_seconds() / 60.0
                if elapsed_min < grace_minutes:
                    logger.info(
                        f"Holding '{job_id}' ({niche}): notified {elapsed_min:.1f}m ago < {grace_minutes:.0f}m grace window."
                    )
                    continue
                if target_slots and row_slot and row_slot not in target_slots and not catch_up:
                    continue
                trigger_reason = f"{elapsed_min:.0f}m after Telegram notification (>= {grace_minutes:.0f}m)"
            else:
                # Legacy row without Notified_UTC
                if target_slots:
                    if row_slot not in target_slots or age_hours > 24.0:
                        continue
                    trigger_reason = f"slot '{row_slot}' auto-publish"
                else:
                    if age_hours < max_age_hours:
                        continue
                    trigger_reason = f"age={age_hours:.1f}h >= {max_age_hours}h"

        elif catch_up and status.startswith("QUEUED_") and age_hours <= 24.0:
            if target_slots and row_slot not in target_slots:
                continue
            if not _is_slot_rescue_due(row_slot, created_utc, now_utc):
                continue
            is_overdue_queued = True
            trigger_reason = f"catch-up queued rescue ({row_slot})"

        else:
            continue

        cap_key = (niche, row_slot or "manual")
        if published_count_by_key.get(cap_key, 0) >= max_per_niche:
            logger.info(f"Reached cap ({max_per_niche}) for {cap_key}; skipping {job_id}.")
            continue

        logger.info(f"Found unreviewed post '{job_id}' ({niche}, {trigger_reason}).")

        if dry_run:
            logger.info(f"[DRY-RUN] Would auto-publish {job_id} ({topic_title}).")
            auto_published += 1
            published_count_by_key[cap_key] = published_count_by_key.get(cap_key, 0) + 1
            continue

        http_status = _check_url_reachable(public_mp4_url)
        if http_status in (404, 410):
            logger.warning(f"Asset for '{job_id}' returned HTTP {http_status}; marking row #{idx} as EXPIRED.")
            update_content_schedule_status(
                idx,
                status="EXPIRED",
                error_log=f"Auto-publish skipped: Cloudinary asset returned HTTP {http_status}."
            )
            send_telegram_feedback(
                f"⌛ *UNREVIEWED POST EXPIRED*\n\n"
                f"📌 *Niche:* `{niche}`\n"
                f"🏷️ *Title:* *{topic_title}*\n"
                f"🆔 *Job ID:* `{job_id}`\n\n"
                f"Asset was no longer available on Cloudinary (HTTP {http_status}). Marked `EXPIRED`."
            )
            continue

        if http_status not in (200, 206):
            logger.warning(f"Cloudinary reachability returned HTTP {http_status} for '{job_id}'; skipping this cycle.")
            continue

        slot_tag = f" ({row_slot.upper()} SLOT)" if row_slot else ""
        if is_overdue_queued:
            notice = (
                f"🤖 *CATCH-UP AUTO-PUBLISHING MISSED SLOT{slot_tag}*\n\n"
                f"📌 *Niche:* `{niche}`\n"
                f"🏷️ *Title:* *{topic_title}*\n"
                f"🆔 *Job ID:* `{job_id}`\n"
                f"⏱️ Slot notification was missed/delayed — rescuing and publishing automatically now."
            )
        else:
            notice = (
                f"🤖 *AUTO-PUBLISHING AFTER {grace_minutes:.0f}-MIN REVIEW WINDOW{slot_tag}*\n\n"
                f"📌 *Niche:* `{niche}`\n"
                f"🏷️ *Title:* *{topic_title}*\n"
                f"🆔 *Job ID:* `{job_id}`\n"
                f"⏱️ Not approved within {grace_minutes:.0f} min of Telegram message — publishing automatically now."
            )
        send_telegram_feedback(notice)

        try:
            handle_action("approve", job_id)
            auto_published += 1
            published_count_by_key[cap_key] = published_count_by_key.get(cap_key, 0) + 1
            time.sleep(2.0)
        except Exception as e:
            logger.error(f"Auto-publish failed for '{job_id}': {e}")

    logger.info(f"[DONE] Auto-publish sweep complete. Total auto-published: {auto_published}")
    return auto_published


def main():
    parser = argparse.ArgumentParser(description="AutoGram 30-Min Timer & Catch-Up Auto-Publisher")
    parser.add_argument(
        "--slot",
        choices=["morning", "midday", "evening", "night"],
        default="",
        help="Optional target posting slot filter"
    )
    parser.add_argument(
        "--grace-minutes",
        type=float,
        default=30.0,
        help="Minutes to wait after Telegram notification before auto-publishing (default: 30)"
    )
    parser.add_argument(
        "--catch-up",
        action="store_true",
        help="Check all PENDING_APPROVAL videos >= grace_minutes and rescue overdue QUEUED_<SLOT> rows"
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=18.0,
        help="Fallback age threshold (hours) for legacy rows without Notified_UTC"
    )
    parser.add_argument(
        "--max-per-niche",
        type=int,
        default=None,
        help="Max videos to auto-publish per (niche, slot) in one run (defaults to 1 in slot mode, 2 in sweep mode)"
    )
    parser.add_argument("--dry-run", action="store_true", help="Log candidates without publishing")
    args = parser.parse_args()

    run_auto_publish(
        slot=args.slot,
        grace_minutes=args.grace_minutes,
        max_age_hours=args.max_age_hours,
        max_per_niche=args.max_per_niche,
        catch_up=args.catch_up,
        dry_run=args.dry_run
    )


if __name__ == "__main__":
    main()
