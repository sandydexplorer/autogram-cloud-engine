"""
src/failure_doctor.py

Automated Autonomous Failure Doctor for AutoGram Cloud Engine:
- Invoked on GitHub Actions workflow failure (if: failure()).
- Diagnoses root cause via Gemini Flash or falls back to raw log tail.
- Checks for missing required environment variables without ever printing secret values.
- Sends concise, actionable Telegram triage alerts with What Broke, Why It Broke, and Exact Steps to Fix.
"""

import os
import sys
import json
import argparse
import logging
from typing import List, Dict, Any, Optional

import requests
try:
    from gemini_client import generate_text
except ImportError:
    from src.gemini_client import generate_text

logger = logging.getLogger("autogram.failure_doctor")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

CRITICAL_ENV_VARS: Dict[str, List[str]] = {
    "01_daily_trend_and_render": [
        "GEMINI_API_KEY",
        "PIXABAY_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "CLOUDINARY_CLOUD_NAME",
        "CLOUDINARY_API_KEY",
        "CLOUDINARY_API_SECRET",
        "GOOGLE_SHEET_ID",
        "GOOGLE_SERVICE_ACCOUNT_JSON"
    ],
    "01b_telegram_batch_notifier": [
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "GOOGLE_SHEET_ID",
        "GOOGLE_SERVICE_ACCOUNT_JSON"
    ],
    "02_publish_handler": [
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "CLOUDINARY_CLOUD_NAME",
        "CLOUDINARY_API_KEY",
        "CLOUDINARY_API_SECRET",
        "GOOGLE_SHEET_ID",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "YT_CLIENT_ID",
        "YT_CLIENT_SECRET",
        "DRIVE_OAUTH_REFRESH_TOKEN"
    ],
    "02b_auto_publish_stale": [
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "CLOUDINARY_CLOUD_NAME",
        "CLOUDINARY_API_KEY",
        "CLOUDINARY_API_SECRET",
        "GOOGLE_SHEET_ID",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "YT_CLIENT_ID",
        "YT_CLIENT_SECRET",
        "DRIVE_OAUTH_REFRESH_TOKEN"
    ],
    "03_daily_engagement_digest": [
        "GEMINI_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "GOOGLE_SHEET_ID",
        "GOOGLE_SERVICE_ACCOUNT_JSON"
    ]
}


def check_missing_env_vars(workflow: str) -> List[str]:
    """
    Checks if any critical environment variables are unset or empty.
    CRITICAL: Only reports variable names; never prints or leaks variable values.
    """
    required = CRITICAL_ENV_VARS.get(workflow, [
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "GOOGLE_SHEET_ID",
        "GOOGLE_SERVICE_ACCOUNT_JSON"
    ])
    missing = []
    for var in required:
        val = os.getenv(var)
        if not val or not val.strip() or "your_" in val:
            missing.append(var)
    return missing


def read_log_tail(log_file_path: str, max_lines: int = 100) -> str:
    """Reads the tail of the log file, or returns a helpful message if not available."""
    if not os.path.exists(log_file_path):
        return (
            f"Log file '{log_file_path}' was not created. "
            "The workflow likely failed during early setup (checkout, setup-python, apt-get, or pip install) "
            "before the main Python step started."
        )

    try:
        with open(log_file_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        if not lines:
            return "Log file is empty. The step terminated without emitting stdout/stderr."
        tail = lines[-max_lines:]
        return "".join(tail).strip()
    except Exception as e:
        return f"Could not read log file: {e}"


def get_gemini_diagnosis(
    workflow: str,
    niche: Optional[str],
    missing_vars: List[str],
    log_snippet: str
) -> str:
    """
    Queries Gemini Flash to diagnose the failure and provide structured,
    actionable fix instructions formatted in Telegram Markdown.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY missing; cannot query Gemini for diagnosis.")

    prompt_text = f"""You are an autonomous senior site reliability engineer & DevOps failure doctor for AutoGram Cloud Engine.
An automated CI/CD cloud workflow failed on GitHub Actions.
Analyze the following details and generate a concise Telegram diagnosis.

WORKFLOW: {workflow}
NICHE: {niche or 'Not specified / Multi-channel'}
MISSING/EMPTY SECRETS: {', '.join(missing_vars) if missing_vars else 'None'}
EXECUTION LOG TAIL:
{log_snippet[-4000:]}

Format your output strictly using Telegram Markdown with these exact section headers:
*What Broke:*
(1-2 clear sentences explaining the exact command, API call, or step that failed)

*Why It Broke:*
(1-2 sentences explaining the root technical cause, e.g. quota, expired token, network timeout, missing secret, ffmpeg codec error)

*Exact Steps to Fix:*
(2-4 numbered actionable bullet points detailing the exact fix, command, or secret to update)
"""

    return generate_text(
        prompt=prompt_text,
        api_key=api_key,
        generation_config={
            "temperature": 0.2,
            "maxOutputTokens": 600
        },
        timeout=20
    )


def send_telegram_alert(text: str):
    """Delivers the failure report directly to the operator's Telegram."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        logger.error("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not configured; cannot deliver failure alert.")
        return

    safe_text = text if len(text) <= 3900 else (text[:3850].rstrip() + "\n\n... (log tail truncated due to message length)")

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": safe_text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": False
    }

    try:
        resp = requests.post(url, json=payload, timeout=30)
        if resp.status_code == 200:
            logger.info("Failure Doctor alert successfully delivered to Telegram.")
        else:
            # Fallback if markdown parsing fails due to unescaped special characters
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=30)
            logger.info("Delivered plain text fallback alert to Telegram.")
    except Exception as e:
        logger.warning(f"Failed delivering Telegram alert ({e}). Retrying without Markdown...")
        try:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=30)
        except Exception as retry_err:
            logger.error(f"Plain text fallback also failed: {retry_err}")


def main():
    parser = argparse.ArgumentParser(description="AutoGram Failure Doctor CLI")
    parser.add_argument("--workflow", required=True, help="Name of failing GitHub Actions workflow")
    parser.add_argument("--niche", default="", help="Target niche if applicable")
    parser.add_argument("--log-file", default="/tmp/pipeline.log", help="Path to pipeline execution log")
    parser.add_argument("--run-url", default="", help="GitHub Actions run URL")
    args = parser.parse_args()

    workflow = args.workflow
    niche = args.niche
    log_file = args.log_file
    run_url = args.run_url

    logger.info(f"Diagnosing workflow failure for: {workflow} (Niche: {niche or 'All'})...")

    # 1. Check missing environment variables (Names only)
    missing_vars = check_missing_env_vars(workflow)

    # 2. Read log tail (last 100 lines)
    log_snippet = read_log_tail(log_file, max_lines=100)

    # 3. Formulate diagnosis with Gemini
    diagnosis_body = ""
    try:
        diagnosis_body = get_gemini_diagnosis(workflow, niche, missing_vars, log_snippet)
    except Exception as e:
        logger.warning(f"Gemini diagnosis failed ({e}); falling back to raw log tail.")
        # Fallback: Last 15 lines of log
        raw_tail_lines = log_snippet.strip().split("\n")[-15:]
        raw_tail_str = "\n".join(raw_tail_lines)
        diagnosis_body = (
            f"⚠️ *Gemini Diagnosis Unavailable:* `{str(e)[:100]}`\n\n"
            f"*Raw Log Tail (Last 15 Lines):*\n```\n{raw_tail_str[:1200]}\n```"
        )

    # 4. Construct complete Telegram message
    missing_notice = ""
    if missing_vars:
        missing_notice = f"⚠️ *Missing / Empty Secrets Detected:*\n`" + "`, `".join(missing_vars) + "`\n\n"

    run_link = f"[View GitHub Action Run]({run_url})" if run_url else "N/A"
    niche_line = f"📌 *Niche:* `{niche}`\n" if niche else ""

    alert_message = (
        f"🚨 *AUTOGRAM FAILURE DOCTOR ALERT*\n\n"
        f"🛠️ *Workflow:* `{workflow}`\n"
        f"{niche_line}"
        f"🔗 *Run Details:* {run_link}\n\n"
        f"{missing_notice}"
        f"{diagnosis_body}"
    )

    # 5. Deliver to Telegram
    send_telegram_alert(alert_message)


if __name__ == "__main__":
    main()
