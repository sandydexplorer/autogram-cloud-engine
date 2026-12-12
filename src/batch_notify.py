"""
src/batch_notify.py

Synchronized Multi-Niche Telegram Batch Notifier for AutoGram Cloud Engine:
- Reads Master Google Sheet ('Content_Schedule') for pre-rendered videos queued for a slot
  (Status == 'QUEUED_MORNING', 'QUEUED_MIDDAY', 'QUEUED_EVENING', or 'QUEUED_NIGHT').
- Sends approval notifications for all 3 niches (desi_fitness, indian_finance, ai_workflows)
  together back-to-back with inline Approve / Regenerate / Reject buttons.
- Updates each row's Status -> 'PENDING_APPROVAL' and stores Telegram_Message_ID.
"""

import os
import sys
import time
import argparse
import logging
import tempfile
from datetime import datetime, timezone
from typing import List, Optional

import requests

from storage_utils import (
    get_queued_rows_for_slot,
    update_content_schedule_status,
    has_today_slot_entry
)
try:
    from telegram_utils import send_telegram_approval, send_telegram_banner
except ImportError:
    from src.telegram_utils import send_telegram_approval, send_telegram_banner

logger = logging.getLogger("autogram.batch_notify")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

SLOT_DISPLAY = {
    "morning": "MORNING BATCH (STOCK • 07:00 AM IST)",
    "midday": "MIDDAY BATCH (WHITEBOARD • 12:00 PM IST)",
    "evening": "EVENING BATCH (STOCK • 06:00 PM IST)",
    "night": "NIGHT BATCH (STOCK • 09:00 PM IST)"
}

CANONICAL_NICHES = ["desi_fitness", "indian_finance", "ai_workflows"]


def _download_temp_mp4(public_mp4_url: str, job_id: str) -> Optional[str]:
    """Downloads rendered MP4 from Cloudinary for direct Telegram sendVideo upload (with 1x retry)."""
    if not public_mp4_url or not public_mp4_url.startswith("http"):
        return None
    tmp_path = os.path.join(tempfile.gettempdir(), f"tg_{job_id}.mp4")
    for attempt in range(2):
        try:
            resp = requests.get(public_mp4_url, stream=True, timeout=60)
            if resp.status_code == 200:
                with open(tmp_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=65536):
                        f.write(chunk)
                if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 2048:
                    return tmp_path
            else:
                logger.warning(f"Cloudinary download attempt {attempt + 1}/2 returned HTTP {resp.status_code} for {public_mp4_url}")
        except Exception as e:
            logger.warning(f"Cloudinary download attempt {attempt + 1}/2 error ({public_mp4_url}): {e}")
        if attempt == 0:
            time.sleep(2)
    if os.path.exists(tmp_path):
        os.remove(tmp_path)
    return None


def notify_slot(slot: str, quiet_if_empty: bool = False) -> int:
    """
    Sends Telegram notifications simultaneously for all niches queued in `slot`.
    When quiet_if_empty=True (catch-up check for earlier slots), skips Telegram warning if empty.
    Returns the number of videos notified.
    """
    slot_clean = slot.strip().lower()
    selected_rows, superseded_row_nums = get_queued_rows_for_slot(slot_clean, niche_order=CANONICAL_NICHES)

    for old_row_num in superseded_row_nums:
        try:
            update_content_schedule_status(old_row_num, status="SUPERSEDED")
            logger.info(f"Marked duplicate older queued row #{old_row_num} as SUPERSEDED.")
        except Exception as e:
            logger.warning(f"Could not mark row #{old_row_num} as SUPERSEDED: {e}")

    if not selected_rows:
        logger.warning(f"No QUEUED_{slot_clean.upper()} rows found in Content_Schedule.")
        already_handled_today = any(has_today_slot_entry(n, slot_clean) for n in CANONICAL_NICHES)
        if already_handled_today:
            logger.info(f"Slot '{slot_clean}' already has notified/published rows today; skipping empty-queue warning.")
        elif not quiet_if_empty:
            send_telegram_banner(
                f"⚠️ *{SLOT_DISPLAY.get(slot_clean, slot_clean.upper())}*\n\n"
                f"No pre-rendered videos were found in the queue (`QUEUED_{slot_clean.upper()}`). "
                f"Check the 04:17 AM pre-render workflow logs on GitHub Actions."
            )
        return 0

    found_niches = {item["values"][2].strip() for item in selected_rows if len(item["values"]) > 2}
    missing_niches = [n for n in CANONICAL_NICHES if n not in found_niches]
    missing_note = f"\n⚠️ Missing from queue: `{', '.join(missing_niches)}`" if missing_niches else ""

    send_telegram_banner(
        f"📬 *{SLOT_DISPLAY.get(slot_clean, slot_clean.upper())}*\n"
        f"Sending *{len(selected_rows)}/3* pre-rendered videos now for one-tap review.{missing_note}"
    )

    sent_count = 0
    for item in selected_rows:
        row_num = item["row_number"]
        row = item["values"]

        job_id = row[0]
        niche = row[2]
        topic_title = row[3]
        script_hook = row[4] if len(row) > 4 else ""
        full_script = row[5] if len(row) > 5 else ""
        caption_text = row[7] if len(row) > 7 else ""
        hashtags_str = row[8] if len(row) > 8 else ""
        cover_url = row[9] if len(row) > 9 and row[9].startswith("http") else ""
        public_mp4_url = row[13] if len(row) > 13 else ""
        media_license_log = row[15] if len(row) > 15 else ""
        cta_keyword = row[20] if len(row) > 20 else ""

        duration = 70.0
        if len(row) > 22 and row[22]:
            try:
                duration = float(row[22])
            except ValueError:
                duration = 70.0

        local_mp4 = _download_temp_mp4(public_mp4_url, job_id)
        try:
            tg_msg_id = send_telegram_approval(
                video_path=local_mp4,
                job_id=job_id,
                niche=niche,
                title=topic_title,
                hook=script_hook,
                script=full_script,
                duration=duration,
                license_log=media_license_log,
                cloudinary_url=public_mp4_url,
                caption_text=caption_text,
                hashtags_str=hashtags_str,
                cover_url=cover_url,
                cta_keyword=cta_keyword,
                slot_label=slot_clean
            )

            notified_utc_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            update_content_schedule_status(
                row_number=row_num,
                status="PENDING_APPROVAL",
                telegram_msg_id=str(tg_msg_id or ""),
                notified_utc=notified_utc_str
            )
            logger.info(f"Notified & moved row #{row_num} ({niche} / {job_id}) to PENDING_APPROVAL (msg_id={tg_msg_id}).")
            sent_count += 1
            time.sleep(1.0)
        finally:
            if local_mp4 and os.path.exists(local_mp4):
                os.remove(local_mp4)

    return sent_count


def main():
    parser = argparse.ArgumentParser(description="AutoGram Synchronized Telegram Batch Notifier")
    parser.add_argument(
        "--slot",
        choices=["morning", "midday", "evening", "night", "all"],
        required=True,
        help="Target batch slot to dispatch to Telegram"
    )
    parser.add_argument(
        "--catch-up",
        action="store_true",
        help="Also dispatch any earlier overdue slots still sitting in QUEUED_<SLOT>"
    )
    args = parser.parse_args()

    slot_order = ["morning", "midday", "evening", "night"]
    if args.slot == "all":
        slots_to_run = slot_order
        primary_slot = ""
    elif args.catch_up:
        end_idx = slot_order.index(args.slot)
        slots_to_run = slot_order[:end_idx + 1]
        primary_slot = args.slot
    else:
        slots_to_run = [args.slot]
        primary_slot = args.slot

    total_sent = 0
    for s in slots_to_run:
        is_catchup_earlier = bool(primary_slot and s != primary_slot)
        logger.info(f"=== Dispatching Telegram Batch for Slot: {s.upper()} (catchup_earlier={is_catchup_earlier}) ===")
        total_sent += notify_slot(s, quiet_if_empty=is_catchup_earlier)
        if is_catchup_earlier:
            time.sleep(1.5)

    logger.info(f"[DONE] Batch notifier completed. Total videos delivered to Telegram: {total_sent}")


if __name__ == "__main__":
    main()
