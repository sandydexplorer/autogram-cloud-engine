#!/usr/bin/env python3
"""
cloudflare-worker/set_webhook.py

One-click helper to link your Cloudflare Worker URL to your Telegram Bot.
Usage:
    python cloudflare-worker/set_webhook.py --worker_url https://autogram-relay.<your-subdomain>.workers.dev
Or set TELEGRAM_BOT_TOKEN and CLOUDFLARE_WORKER_URL in your .env.
"""

import os
import sys
import argparse
import requests

def main():
    parser = argparse.ArgumentParser(description="Register Telegram Webhook with Cloudflare Worker")
    parser.add_argument("--worker_url", help="Your live Cloudflare Worker HTTPS URL")
    parser.add_argument("--bot_token", help="Telegram Bot Token from @BotFather")
    args = parser.parse_args()

    bot_token = args.bot_token or os.getenv("TELEGRAM_BOT_TOKEN")
    worker_url = args.worker_url or os.getenv("CLOUDFLARE_WORKER_URL")

    if not bot_token:
        print("[!] Error: TELEGRAM_BOT_TOKEN not provided as argument or in environment.")
        sys.exit(1)

    if not worker_url:
        print("[!] Error: Worker URL not provided. Please provide --worker_url https://....workers.dev")
        sys.exit(1)

    worker_url = worker_url.strip().rstrip("/")
    api_url = f"https://api.telegram.org/bot{bot_token}/setWebhook"
    payload = {
        "url": worker_url,
        "allowed_updates": ["callback_query"]
    }

    print(f"[*] Registering Telegram Webhook to: {worker_url}...")
    resp = requests.post(api_url, json=payload, timeout=15)
    data = resp.json()

    if data.get("ok"):
        print("[SUCCESS] Webhook registered successfully with Telegram Bot API!")
        print(f"          Description: {data.get('description')}")
    else:
        print(f"[!] Failed to register webhook: {data}")
        sys.exit(1)

if __name__ == "__main__":
    main()
