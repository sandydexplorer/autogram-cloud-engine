"""
src/storage_utils.py

Cloud Storage & Persistence Handlers for AutoGram Cloud Engine:
1. Cloudinary (Free Tier):
   - Fast, direct, redirect-free HTTPS video URL generation for Instagram Graph API ingestion.
   - Immediate post-publish/reject deletion to maintain ~0% Cloudinary storage usage.
2. Google Drive (5 TB Workspace Archive):
   - Permanent multi-platform archive to AutoGram_Engine/archive/{niche} via Service Account.
3. Master Google Sheet Interface (via gspread):
   - Content_Schedule row lookups, appends, and updates.
   - Config_Tokens retrieval and automated token persistence.
"""

import os
import sys
import json
import time
import random
import logging
from typing import Dict, Any, Optional, List, Tuple, Callable, TypeVar

from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
import gspread

logger = logging.getLogger("autogram.storage")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

# ------------------------------------------------------------------------------
# 1. Cloudinary Integration (Temporary Public Buffer for Instagram Reels)
# ------------------------------------------------------------------------------
def init_cloudinary():
    """Initializes Cloudinary configuration from environment."""
    import cloudinary

    cloud_name = os.getenv("CLOUDINARY_CLOUD_NAME")
    api_key = os.getenv("CLOUDINARY_API_KEY")
    api_secret = os.getenv("CLOUDINARY_API_SECRET")

    if not cloud_name or not api_key or not api_secret:
        logger.warning("Cloudinary credentials missing in environment variables.")

    cloudinary.config(
        cloud_name=cloud_name,
        api_key=api_key,
        api_secret=api_secret,
        secure=True
    )


def upload_temp_to_cloudinary(
    file_path: str,
    public_id: Optional[str] = None,
    resource_type: Optional[str] = None
) -> Dict[str, str]:
    """
    Uploads a video or image to Cloudinary to obtain a direct HTTPS URL
    required by the Instagram Graph API. Automatically detects media type
    from extension if resource_type is not explicitly specified.
    """
    import cloudinary.uploader

    init_cloudinary()

    ext = os.path.splitext(file_path)[1].lower()
    image_extensions = {".jpg", ".jpeg", ".png", ".webp"}
    if not resource_type:
        if ext in image_extensions:
            resource_type = "image"
        else:
            resource_type = "video"

    media_label = "image" if resource_type == "image" else "video"
    logger.info(f"Uploading temporary {media_label} to Cloudinary: {file_path}")

    upload_options = {
        "resource_type": resource_type,
        "folder": "autogram_temp",
        "overwrite": True
    }
    if public_id:
        upload_options["public_id"] = public_id

    response = cloudinary.uploader.upload(file_path, **upload_options)
    secure_url = response.get("secure_url", "")
    returned_public_id = response.get("public_id", "")

    logger.info(f"Cloudinary upload successful ({media_label}). Public ID: {returned_public_id}")
    return {
        "public_url": secure_url,
        "public_id": returned_public_id
    }


def delete_from_cloudinary(public_id: str, resource_type: Optional[str] = None) -> bool:
    """
    Immediately purges the temporary asset (video or image cover) from Cloudinary once
    published or rejected, keeping free tier storage usage at virtually 0 MB.
    """
    if not public_id:
        return False
    try:
        import cloudinary.uploader
        init_cloudinary()
        if not resource_type:
            if public_id.startswith("cover_") or "cover" in public_id:
                resource_type = "image"
            else:
                resource_type = "video"

        media_label = "image" if resource_type == "image" else "video"
        logger.info(f"Purging temporary {media_label} from Cloudinary: {public_id}")
        res = cloudinary.uploader.destroy(public_id, resource_type=resource_type)
        logger.info(f"Cloudinary purge result: {res}")
        return res.get("result") == "ok"
    except Exception as e:
        logger.warning(f"Failed deleting from Cloudinary ({public_id}): {e}")
        return False


# Backward-compatible alias for Cloudinary upload
upload_to_cloudinary = upload_temp_to_cloudinary


# ------------------------------------------------------------------------------
# 2. Google Workspace Authentication (Drive OAuth 2.0 & Sheets Service Account)
# ------------------------------------------------------------------------------
SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets"
]

def get_google_credentials():
    """Resolves credentials from GOOGLE_SERVICE_ACCOUNT_JSON env var or local file for Sheets."""
    json_env = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    if json_env:
        try:
            info = json.loads(json_env)
            return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        except Exception as e:
            logger.warning(f"Could not parse GOOGLE_SERVICE_ACCOUNT_JSON: {e}")

    candidates = [
        "google_service_account.json",
        os.path.join(os.path.dirname(__file__), "..", "google_service_account.json"),
        os.path.join(os.getcwd(), "google_service_account.json")
    ]
    for p in candidates:
        if os.path.exists(p):
            return service_account.Credentials.from_service_account_file(p, scopes=SCOPES)

    raise RuntimeError("Google Service Account credentials not found in env or file.")


def get_drive_oauth_credentials() -> Credentials:
    """
    Builds Google OAuth 2.0 user credentials using personal
    YT_CLIENT_ID, YT_CLIENT_SECRET, and DRIVE_OAUTH_REFRESH_TOKEN.
    Refreshes access token via Request() to bypass the service account 0 GB personal Drive quota.
    """
    client_id = os.getenv("YT_CLIENT_ID")
    client_secret = os.getenv("YT_CLIENT_SECRET")
    refresh_token = os.getenv("DRIVE_OAUTH_REFRESH_TOKEN")

    if not client_id or not client_secret or not refresh_token:
        raise ValueError(
            "Drive OAuth credentials missing. Ensure YT_CLIENT_ID, "
            "YT_CLIENT_SECRET, and DRIVE_OAUTH_REFRESH_TOKEN are set in environment."
        )

    creds = Credentials(
        None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/drive"]
    )
    creds.refresh(Request())
    return creds


def get_gspread_client() -> gspread.Client:
    """Returns an authorized gspread client (uses Service Account, consuming 0 bytes Drive quota)."""
    creds = get_google_credentials()
    return gspread.authorize(creds)


def get_drive_service():
    """
    Returns an authorized Google Drive v3 API service.
    Uses personal Google OAuth 2.0 credentials if DRIVE_OAUTH_REFRESH_TOKEN is present
    to avoid storageQuotaExceeded (0 GB quota) on Service Accounts.
    """
    from googleapiclient.discovery import build

    if os.getenv("DRIVE_OAUTH_REFRESH_TOKEN"):
        try:
            creds = get_drive_oauth_credentials()
            return build("drive", "v3", credentials=creds)
        except Exception as e:
            logger.warning(f"Could not authenticate Drive via OAuth: {e}. Falling back to Service Account.")

    creds = get_google_credentials()
    return build("drive", "v3", credentials=creds)


# ------------------------------------------------------------------------------
# 3. Permanent Google Drive Archiving (OAuth 2.0 User Storage)
# ------------------------------------------------------------------------------
def upload_to_google_drive(
    file_path: str,
    niche: str,
    custom_filename: Optional[str] = None
) -> Tuple[str, str]:
    """
    Permanently uploads the approved video directly into the target niche folder
    (DRIVE_FOLDER_INDIAN_FINANCE, DRIVE_FOLDER_AI_WORKFLOWS, or DRIVE_FOLDER_DESI_FITNESS)
    in Google Drive using personal OAuth 2.0 credentials to eliminate storageQuotaExceeded errors.
    Returns a tuple of (file_id, web_view_link).
    """
    from googleapiclient.http import MediaFileUpload

    drive_service = get_drive_service()

    env_map = {
        "indian_finance": "DRIVE_FOLDER_INDIAN_FINANCE",
        "ai_workflows": "DRIVE_FOLDER_AI_WORKFLOWS",
        "desi_fitness": "DRIVE_FOLDER_DESI_FITNESS"
    }
    folder_id = os.getenv(env_map.get(niche, "DRIVE_ARCHIVE_FOLDER_ID"))
    if not folder_id:
        folder_id = os.getenv("DRIVE_ARCHIVE_FOLDER_ID")

    filename = custom_filename or os.path.basename(file_path)
    logger.info(f"Archiving {filename} to Google Drive folder '{folder_id}' via OAuth 2.0...")

    file_metadata = {
        "name": filename,
        "parents": [folder_id] if folder_id else []
    }
    media = MediaFileUpload(file_path, mimetype="video/mp4", resumable=True)

    file_obj = drive_service.files().create(
        body=file_metadata,
        media_body=media,
        fields="id, webViewLink",
        supportsAllDrives=True
    ).execute()

    drive_id = file_obj.get("id", "")
    web_view_link = file_obj.get("webViewLink", "")
    logger.info(f"Video archived successfully to Google Drive. File ID: {drive_id}, Link: {web_view_link}")
    return drive_id, web_view_link


def archive_to_google_drive(file_path: str, niche: str, custom_filename: Optional[str] = None) -> str:
    """Backward-compatible wrapper returning only the Drive File ID."""
    drive_id, _ = upload_to_google_drive(file_path, niche, custom_filename)
    return drive_id


# ------------------------------------------------------------------------------
# 4. Master Google Sheet Helpers (With Transient 5xx / 429 Retry & Backoff)
# ------------------------------------------------------------------------------
T = TypeVar("T")
TRANSIENT_GSHEETS_CODES = {429, 500, 502, 503, 504}


def _is_transient_sheets_error(err: Exception) -> bool:
    """Detects transient Google Sheets HTTP 429/5xx or network errors safe to retry."""
    if isinstance(err, (ConnectionError, TimeoutError)):
        return True
    resp = getattr(err, "response", None)
    status_code = getattr(resp, "status_code", None)
    if status_code in TRANSIENT_GSHEETS_CODES:
        return True
    msg = str(err).lower()
    if any(code in msg for code in ("[503]", "[502]", "[504]", "[500]", "[429]", "unavailable", "rate limit", "quota", "timed out", "connection reset")):
        return True
    return False


def _retry_gspread_call(fn: Callable[[], T], op_name: str = "Google Sheets call", max_attempts: int = 4) -> T:
    """Executes a Google Sheets operation with exponential backoff + jitter on transient 5xx/429 failures."""
    last_err: Optional[Exception] = None
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as err:
            last_err = err
            if attempt >= max_attempts or not _is_transient_sheets_error(err):
                raise
            delay = (2.0 ** attempt) + random.uniform(0.1, 1.0)
            logger.warning(
                f"{op_name} hit transient error (attempt {attempt}/{max_attempts}): {err}. "
                f"Retrying in {delay:.1f}s..."
            )
            time.sleep(delay)
    raise last_err  # type: ignore[misc]


def get_master_spreadsheet():
    """Opens the master spreadsheet by GOOGLE_SHEET_ID with automatic transient error retries."""
    sheet_id = os.getenv("GOOGLE_SHEET_ID")
    if not sheet_id:
        raise ValueError("GOOGLE_SHEET_ID is not configured.")

    def _open():
        gc = get_gspread_client()
        return gc.open_by_key(sheet_id)

    return _retry_gspread_call(_open, op_name="open_master_spreadsheet")


def get_all_sheet_rows(worksheet_name: str = "Content_Schedule") -> List[List[str]]:
    """Reads all rows from a Master Sheet tab with automatic transient error retries."""
    def _read():
        sh = get_master_spreadsheet()
        ws = sh.worksheet(worksheet_name)
        return ws.get_all_values()

    return _retry_gspread_call(_read, op_name=f"read_{worksheet_name}")


def get_last_30_titles(niche: str) -> List[str]:
    """Reads the last 30 Topic_Title entries for a niche to prevent duplicates."""
    try:
        all_records = get_all_sheet_rows("Content_Schedule")
        if len(all_records) <= 1:
            return []

        # Row schema: [Post_ID, Timestamp_IST, Niche, Topic_Title, ...]
        niche_titles = [row[3] for row in all_records[1:] if len(row) > 3 and row[2] == niche]
        return niche_titles[-30:]
    except Exception as e:
        logger.warning(f"Error fetching last 30 titles from sheet: {e}")
        return []


def append_content_schedule_row(row_data: List[Any]):
    """Appends a row to Content_Schedule tab with automatic transient error retries."""
    def _append():
        sh = get_master_spreadsheet()
        ws = sh.worksheet("Content_Schedule")
        ws.append_row(row_data, value_input_option="USER_ENTERED")

    _retry_gspread_call(_append, op_name="append_content_schedule_row")


def find_row_by_post_id(post_id: str) -> Optional[Dict[str, Any]]:
    """Locates a row by Post_ID and returns its 1-based index and values."""
    all_values = get_all_sheet_rows("Content_Schedule")

    for idx, row in enumerate(all_values):
        if row and row[0] == post_id:
            return {
                "row_number": idx + 1,
                "values": row
            }
    return None


def update_content_schedule_status(
    row_number: int,
    status: str,
    drive_id: str = "",
    yt_id: str = "",
    ig_id: str = "",
    error_log: str = "",
    telegram_msg_id: str = "",
    notified_utc: str = ""
):
    """Updates status, Telegram message ID, Notified_UTC, and platform IDs on a given row with retries."""
    def _update():
        sh = get_master_spreadsheet()
        ws = sh.worksheet("Content_Schedule")

        # Column 12: Status
        ws.update_cell(row_number, 12, status)
        if telegram_msg_id:
            ws.update_cell(row_number, 13, str(telegram_msg_id))
        if drive_id:
            ws.update_cell(row_number, 17, drive_id)
        if yt_id:
            ws.update_cell(row_number, 18, yt_id)
        if ig_id:
            ws.update_cell(row_number, 19, ig_id)
        if error_log:
            ws.update_cell(row_number, 20, error_log)
        if notified_utc:
            try:
                curr_cols = getattr(ws, "col_count", 24)
                if isinstance(curr_cols, int) and curr_cols < 25:
                    logger.info(f"Expanding Content_Schedule grid from {curr_cols} to 25 columns for Notified_UTC...")
                    ws.add_cols(25 - curr_cols)
                ws.update_cell(row_number, 25, notified_utc)
            except Exception as col_err:
                if _is_transient_sheets_error(col_err):
                    raise
                logger.warning(f"Could not write Notified_UTC to column 25 (Y{row_number}): {col_err}")

    _retry_gspread_call(_update, op_name=f"update_status_row_{row_number}")


def get_queued_rows_for_slot(
    slot: str,
    niche_order: Optional[List[str]] = None
) -> Tuple[List[Dict[str, Any]], List[int]]:
    """
    Finds all rows queued for a given batch slot (Status == 'QUEUED_<SLOT>').
    Returns:
      - selected_rows: up to 1 latest row per niche ordered by niche_order
      - superseded_row_numbers: older duplicate queued row numbers for the same niche & slot
    """
    target_status = f"QUEUED_{slot.strip().upper()}"
    ordered_niches = niche_order or ["desi_fitness", "indian_finance", "ai_workflows"]

    all_values = get_all_sheet_rows("Content_Schedule")

    by_niche: Dict[str, List[Dict[str, Any]]] = {}
    for idx, row in enumerate(all_values[1:], start=2):
        if len(row) > 14 and row[11].strip().upper() == target_status:
            niche = row[2].strip()
            entry = {"row_number": idx, "values": row}
            by_niche.setdefault(niche, []).append(entry)

    selected_rows: List[Dict[str, Any]] = []
    superseded_row_numbers: List[int] = []

    seen_niches = set()
    for niche in ordered_niches + [n for n in by_niche.keys() if n not in ordered_niches]:
        if niche in seen_niches or niche not in by_niche:
            continue
        seen_niches.add(niche)
        candidates = by_niche[niche]
        # Keep the newest row for this niche & slot; mark older ones as superseded
        selected_rows.append(candidates[-1])
        for older in candidates[:-1]:
            superseded_row_numbers.append(older["row_number"])

    return selected_rows, superseded_row_numbers


def has_today_slot_entry(niche: str, slot: str) -> bool:
    """
    Returns True if Content_Schedule already has an active row from today (IST) for (niche, slot).
    Prevents duplicate renders when backup pre-render crons run.
    """
    from datetime import datetime, timezone, timedelta
    ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    today_prefix = ist_now.strftime("%Y-%m-%d")
    slot_clean = (slot or "").strip().lower()
    queued_status = f"QUEUED_{slot_clean.upper()}"
    active_statuses = {queued_status, "PENDING_APPROVAL", "PUBLISHING", "PUBLISHED", "PARTIAL_PUBLISH"}

    try:
        all_values = get_all_sheet_rows("Content_Schedule")
        for row in all_values[1:]:
            if len(row) < 12:
                continue
            row_ts = row[1].strip()
            row_niche = row[2].strip()
            row_status = row[11].strip().upper()
            row_slot = row[23].strip().lower() if len(row) > 23 else ""
            if row_niche == niche and today_prefix in row_ts and row_status in active_statuses:
                if row_slot == slot_clean or row_status == queued_status:
                    return True
    except Exception as e:
        logger.warning(f"Could not check existing today slot entry for ({niche}, {slot}): {e}")
    return False


def get_token_for_niche(niche: str) -> Dict[str, str]:
    """
    Fetches the active Instagram token and user ID for a niche.
    First checks 'Config_Tokens' tab; falls back to environment secrets if empty.
    """
    token = ""
    user_id = ""

    try:
        rows = get_all_sheet_rows("Config_Tokens")
        for r in rows[1:]:
            if r and r[0] == niche:
                user_id = r[1] if len(r) > 1 else ""
                token = r[2] if len(r) > 2 else ""
                break
    except Exception as e:
        logger.warning(f"Could not read Config_Tokens tab: {e}")

    # Fallback to environment secrets
    env_token_map = {
        "indian_finance": ("IG_USER_ID_1", "IG_ACCESS_TOKEN_1"),
        "ai_workflows": ("IG_USER_ID_2", "IG_ACCESS_TOKEN_2"),
        "desi_fitness": ("IG_USER_ID_3", "IG_ACCESS_TOKEN_3")
    }
    if not token or not user_id:
        uid_key, tok_key = env_token_map.get(niche, ("", ""))
        user_id = user_id or os.getenv(uid_key, "")
        token = token or os.getenv(tok_key, "")

    return {
        "user_id": user_id,
        "access_token": token
    }


def update_refreshed_token_in_sheet(niche: str, user_id: str, new_token: str, expiry_days: int = 60):
    """Saves the auto-refreshed token to the Config_Tokens tab with retries."""
    from datetime import datetime, timezone
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    def _save():
        sh = get_master_spreadsheet()
        ws = sh.worksheet("Config_Tokens")
        rows = ws.get_all_values()

        target_row = None
        for idx, r in enumerate(rows):
            if r and r[0] == niche:
                target_row = idx + 1
                break

        if target_row:
            # Schema: Niche, IG_User_ID, IG_Access_Token, Last_Refreshed_UTC, Expiry_Days, Status
            ws.update(f"A{target_row}:F{target_row}", [[niche, user_id, new_token, now_utc, str(expiry_days), "ACTIVE"]])
        else:
            ws.append_row([niche, user_id, new_token, now_utc, str(expiry_days), "ACTIVE"])

    _retry_gspread_call(_save, op_name=f"update_refreshed_token_{niche}")
    logger.info(f"Updated persistent Instagram token in Google Sheet for niche '{niche}'.")
