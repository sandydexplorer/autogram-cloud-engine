"""
src/auto_publish_stale.py

Slot-Aligned & Stale Auto-Publisher for AutoGram Cloud Engine:
- Slot Mode (--slot morning|midday|evening|night):
  Triggered ~35 minutes after each batch notification (07:35 AM, 12:35 PM, 06:35 PM, 09:35 PM IST).
  If the operator did not manually Approve/Reject/Regenerate a video in that slot, automatically
  publishes it at that slot's peak posting time (capped at 1 per niche per slot).
- Stale Sweep Mode (no --slot, uses --max-age-hours):
  Fallback sweep for unslotted or older PENDING_APPROVAL videos untouched for >= max_age_hours.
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
from typing import Dict, List, Optional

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
    max_age_hours: float = 18.0,
    max_per_niche: Optional[int] = None,
    dry_run: bool = False
) -> int:
    """
    Finds unreviewed PENDING_APPROVAL posts for `slot` (or >= `max_age_hours` when slot is empty)
    and auto-publishes them cleanly. Returns count of auto-published videos.
    """
    slot_clean = (slot or "").strip().lower()
    if max_per_niche is None:
        max_per_niche = 1 if slot_clean else 2

    sh = get_master_spreadsheet()
    ws = sh.worksheet("Content_Schedule")
    rows = ws.get_all_values()

    if len(rows) <= 1:
        logger.info("Content_Schedule is empty; nothing to auto-publish.")
        return 0

    now_utc = datetime.now(timezone.utc)
    published_count_by_niche: Dict[str, int] = {}
    auto_published = 0

    # In slot mode, iterate newest-first so the latest daily video for that slot wins
    indexed_rows = list(enumerate(rows[1:], start=2))
    if slot_clean:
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

        if status != "PENDING_APPROVAL":
            continue

        # Extra safety: never touch rows that already have a live platform ID
        if existing_yt_id or existing_ig_id:
            logger.info(f"Skipping row #{idx} ({job_id}): already has platform ID (YT={existing_yt_id}, IG={existing_ig_id}).")
            continue

        created_utc = _parse_row_created_utc(ts_str, job_id)
        if not created_utc:
            logger.debug(f"Could not determine age for row #{idx} ({job_id}); skipping.")
            continue

        age_hours = (now_utc - created_utc).total_seconds() / 3600.0

        if slot_clean:
            if row_slot != slot_clean:
                continue
            if age_hours > 24.0:
                logger.info(f"Skipping old row #{idx} ({job_id}, age={age_hours:.1f}h > 24h) in '{slot_clean}' slot run.")
                continue
        else:
            if age_hours < max_age_hours:
                continue

        if published_count_by_niche.get(niche, 0) >= max_per_niche:
            logger.info(f"Reached cap ({max_per_niche}) for niche '{niche}'; skipping {job_id}.")
            continue

        trigger_reason = (
            f"slot '{slot_clean}' best-time auto-publish"
            if slot_clean else f"age={age_hours:.1f}h >= {max_age_hours}h"
        )
        logger.info(f"Found unreviewed PENDING_APPROVAL post '{job_id}' ({niche}, {trigger_reason}).")

        if dry_run:
            logger.info(f"[DRY-RUN] Would auto-publish {job_id} ({topic_title}).")
            auto_published += 1
            published_count_by_niche[niche] = published_count_by_niche.get(niche, 0) + 1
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

        slot_tag = f" ({slot_clean.upper()} SLOT)" if slot_clean else ""
        send_telegram_feedback(
            f"🤖 *AUTO-PUBLISHING AT BEST SLOT TIME{slot_tag}*\n\n"
            f"📌 *Niche:* `{niche}`\n"
            f"🏷️ *Title:* *{topic_title}*\n"
            f"🆔 *Job ID:* `{job_id}`\n"
            f"⏱️ No manual action received before the slot deadline — publishing automatically now."
        )
        try:
            handle_action("approve", job_id)
            auto_published += 1
            published_count_by_niche[niche] = published_count_by_niche.get(niche, 0) + 1
            time.sleep(2.0)
        except Exception as e:
            logger.error(f"Auto-publish failed for '{job_id}': {e}")

    logger.info(f"[DONE] Auto-publish sweep complete. Total auto-published: {auto_published}")
    return auto_published


def main():
    parser = argparse.ArgumentParser(description="AutoGram Slot-Aligned & Stale Video Auto-Publisher")
    parser.add_argument(
        "--slot",
        choices=["morning", "midday", "evening", "night"],
        default="",
        help="Target posting slot to auto-publish if unreviewed"
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=18.0,
        help="Fallback age threshold (hours) when --slot is not provided"
    )
    parser.add_argument(
        "--max-per-niche",
        type=int,
        default=None,
        help="Max videos to auto-publish per niche in one run (defaults to 1 in slot mode, 2 in sweep mode)"
    )
    parser.add_argument("--dry-run", action="store_true", help="Log candidates without publishing")
    args = parser.parse_args()

    run_auto_publish(
        slot=args.slot,
        max_age_hours=args.max_age_hours,
        max_per_niche=args.max_per_niche,
        dry_run=args.dry_run
    )


if __name__ == "__main__":
    main()
