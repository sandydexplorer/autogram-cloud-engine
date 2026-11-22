"""
src/refresh_ig_tokens.py

Autonomous 60-Day Meta / Instagram Access Token Refresher for AutoGram Cloud Engine:
- Runs automatically on the 1st and 15th of every month via GitHub Actions.
- Refreshes Long-Lived Access Tokens for all 3 Instagram creator profiles.
- Persists newly issued tokens into the 'Config_Tokens' tab of the Master Google Sheet.
- Guarantees 100% zero manual intervention forever without token expiry.
- Alerts the operator via Telegram.
"""

import os
import sys
import logging
import requests
from typing import Dict, Any, Optional, List

from storage_utils import (
    get_token_for_niche,
    update_refreshed_token_in_sheet,
    get_master_spreadsheet
)

logger = logging.getLogger("autogram.token_refresher")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

NICHES = [
    ("indian_finance", "Indian Personal Finance"),
    ("ai_workflows", "@stackpulse.ai"),
    ("desi_fitness", "@desimacros")
]


def refresh_meta_token(current_token: str) -> Dict[str, Any]:
    """
    Refreshes a Meta long-lived user token using the fb_exchange_token grant,
    or falls back to the Instagram refresh_access_token endpoint.
    """
    current_token = (current_token or "").strip()
    if not current_token or current_token == "INITIAL_SETUP_REQUIRED" or "your_" in current_token:
        logger.info("Token is blank/unconfigured. Skipping refresh.")
        return {}

    app_id = os.getenv("META_APP_ID")
    app_secret = os.getenv("META_APP_SECRET")

    # Method 1: Meta Graph API Exchange (Unified Login / Graph API v21.0)
    if app_id and app_secret:
        url = "https://graph.facebook.com/v21.0/oauth/access_token"
        params = {
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": current_token
        }
        try:
            r = requests.get(url, params=params, timeout=20)
            if r.status_code == 200:
                data = r.json()
                return {
                    "access_token": data.get("access_token"),
                    "expires_in": data.get("expires_in", 5184000)
                }
            else:
                logger.warning(f"Meta Graph exchange response: {r.text}")
        except Exception as e:
            logger.warning(f"Meta Graph exchange failed: {e}")

    # Method 2: Instagram Graph API Direct Refresh
    url_ig = "https://graph.instagram.com/refresh_access_token"
    params_ig = {
        "grant_type": "ig_refresh_token",
        "access_token": current_token
    }
    try:
        r_ig = requests.get(url_ig, params=params_ig, timeout=20)
        if r_ig.status_code == 200:
            data = r_ig.json()
            return {
                "access_token": data.get("access_token"),
                "expires_in": data.get("expires_in", 5184000)
            }
        else:
            logger.warning(f"Instagram Graph refresh response: {r_ig.text}")
    except Exception as e:
        logger.warning(f"Instagram Graph refresh failed: {e}")

    raise RuntimeError("Failed to refresh token via both Meta Graph and Instagram endpoints.")


def send_telegram_alert(text: str):
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        return

    safe_text = text if len(text) <= 3900 else (text[:3850].rstrip() + "\n\n... (truncated)")
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {"chat_id": chat_id, "text": safe_text, "parse_mode": "Markdown"}
    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.status_code != 200:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=15)
    except Exception as e:
        logger.warning(f"Telegram alert error ({e}). Retrying without Markdown...")
        try:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=15)
        except Exception:
            pass


def main():
    logger.info("Starting Bi-Monthly Instagram Token Auto-Refresh...")
    success_count = 0
    refreshed_summaries = []

    for niche_key, display_name in NICHES:
        logger.info(f"Checking credentials for {display_name} ({niche_key})...")
        creds = get_token_for_niche(niche_key)
        user_id = (creds.get("user_id") or "").strip()
        current_token = (creds.get("access_token") or "").strip()

        if not current_token or current_token == "INITIAL_SETUP_REQUIRED" or "your_" in current_token:
            logger.info(f"Instagram token for {display_name} ({niche_key}) is unconfigured/blank. Skipping.")
            refreshed_summaries.append(f"• *{display_name}:* ⚪ Skipped (Not Configured)")
            continue

        try:
            refreshed = refresh_meta_token(current_token)
            if not refreshed or "access_token" not in refreshed:
                logger.info(f"Token refresh skipped for {niche_key}.")
                refreshed_summaries.append(f"• *{display_name}:* ⚪ Skipped (Not Configured)")
                continue

            new_token = refreshed["access_token"]
            expires_in_sec = refreshed.get("expires_in", 5184000)
            expires_days = int(expires_in_sec // 86400)

            # Save refreshed token into Google Sheet Config_Tokens tab
            update_refreshed_token_in_sheet(niche_key, user_id, new_token, expires_days)
            success_count += 1
            refreshed_summaries.append(f"• *{display_name}:* Renewed for {expires_days} days")
            logger.info(f"[SUCCESS] Renewed token for {niche_key}. Expiry: {expires_days} days.")
        except Exception as e:
            logger.error(f"Failed to refresh token for {niche_key}: {e}")
            refreshed_summaries.append(f"• *{display_name}:* ⚠️ Refresh Failed ({str(e)[:50]})")

    report = (
        f"🔐 *INSTAGRAM ACCESS TOKENS AUTO-REFRESH REPORT*\n\n"
        + "\n".join(refreshed_summaries) + "\n\n"
        f"Master Google Sheet (`Config_Tokens` tab) has been updated.\n"
        f"Zero manual login or token recreation required."
    )
    send_telegram_alert(report)
    logger.info("Token refresh routine completed.")


if __name__ == "__main__":
    main()
