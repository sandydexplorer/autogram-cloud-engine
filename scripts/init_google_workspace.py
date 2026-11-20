#!/usr/bin/env python3
"""
scripts/init_google_workspace.py

Autonomous initialization script for AutoGram Cloud Engine (Serverless Edition):
1. Authenticates using Google Service Account credentials (from file or GOOGLE_SERVICE_ACCOUNT_JSON env).
2. Creates the required Google Drive folder hierarchy:
   AutoGram_Engine/
     └── archive/
           ├── indian_finance/
           ├── ai_workflows/
           └── desi_fitness/
3. Creates the Master Google Spreadsheet with:
   - 'Content_Schedule': Complete schema with Cloudinary_Public_ID & Media_License_Log
   - 'Config_Tokens': Dedicated store for 60-day auto-refreshing Instagram tokens
   - 'System_Audit_Logs': Operational audit logs
4. Emits ready-to-copy GitHub Secrets & .env variable snippets.
"""

import os
import sys
import json
import argparse
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets"
]

NICHES = [
    "indian_finance",
    "ai_workflows",
    "desi_fitness"
]

SHEET_COLUMNS = [
    "Post_ID",
    "Timestamp_IST",
    "Niche",
    "Topic_Title",
    "Script_Hook",
    "Full_Script",
    "Broll_Queries",
    "Visual_Card_1_Title",
    "Visual_Card_1_Body",
    "Visual_Card_2_Title",
    "Visual_Card_2_Body",
    "Status",
    "Telegram_Message_ID",
    "Public_MP4_URL",
    "Cloudinary_Public_ID",
    "Media_License_Log",
    "Drive_Archive_ID",
    "YouTube_Video_ID",
    "Instagram_Media_ID",
    "Error_Log",
    "CTA_Keyword",
    "Guide_Reply_Text"
]

CONFIG_TOKEN_COLUMNS = [
    "Niche",
    "IG_User_ID",
    "IG_Access_Token",
    "Last_Refreshed_UTC",
    "Expiry_Days",
    "Status"
]


def get_credentials(key_path="google_service_account.json"):
    # 1. Check environment variable (used by GitHub Actions)
    json_env = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    if json_env:
        try:
            info = json.loads(json_env)
            return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        except Exception as e:
            print(f"[!] Warning: Could not parse GOOGLE_SERVICE_ACCOUNT_JSON from environment: {e}")

    # 2. Check local file
    if not os.path.exists(key_path):
        alt_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", key_path)
        if os.path.exists(alt_path):
            key_path = alt_path
        else:
            print(f"[!] Error: Service account JSON file not found at '{key_path}'.")
            print("    Please place your 'google_service_account.json' file in the root of 'autogram-cloud-engine/'")
            print("    or set the GOOGLE_SERVICE_ACCOUNT_JSON environment variable.")
            sys.exit(1)

    try:
        return service_account.Credentials.from_service_account_file(key_path, scopes=SCOPES)
    except Exception as e:
        print(f"[!] Failed to parse service account JSON file: {e}")
        sys.exit(1)


def find_drive_folder(drive_service, folder_name, parent_ids=None):
    """Find an existing folder in one or more parent IDs without creating."""
    query = f"name = '{folder_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    if parent_ids:
        if isinstance(parent_ids, str):
            parent_ids = [parent_ids]
        valid_parents = [pid for pid in parent_ids if pid]
        if valid_parents:
            parent_conditions = " or ".join([f"'{pid}' in parents" for pid in valid_parents])
            query += f" and ({parent_conditions})"

    results = drive_service.files().list(
        q=query,
        spaces='drive',
        fields='files(id, name)',
        supportsAllDrives=True,
        includeItemsFromAllDrives=True
    ).execute()
    items = results.get('files', [])
    if items:
        print(f"    [*] Found existing folder '{folder_name}' (ID: {items[0]['id']})")
        return items[0]['id']
    return None


def create_or_get_drive_folder(drive_service, folder_name, parent_id=None, search_parent_ids=None):
    search_parents = search_parent_ids or ([parent_id] if parent_id else None)
    existing_id = find_drive_folder(drive_service, folder_name, parent_ids=search_parents)
    if existing_id:
        return existing_id

    file_metadata = {
        'name': folder_name,
        'mimeType': 'application/vnd.google-apps.folder'
    }
    if parent_id:
        file_metadata['parents'] = [parent_id]

    folder = drive_service.files().create(
        body=file_metadata,
        fields='id',
        supportsAllDrives=True
    ).execute()
    print(f"    [+] Created folder '{folder_name}' (ID: {folder.get('id')})")
    return folder.get('id')


def setup_drive_structure(drive_service, root_folder_id=None):
    print("\n[*] Initializing 5 TB Google Drive directory hierarchy...")
    if root_folder_id:
        root_id = root_folder_id.strip()
        print(f"    [*] Using existing root folder ID: {root_id}")
    else:
        root_id = create_or_get_drive_folder(drive_service, "AutoGram_Engine")

    # Check env first, then reuse existing 'archive' folder inside root_id if present
    archive_id = os.getenv("DRIVE_ARCHIVE_FOLDER_ID")
    if archive_id:
        print(f"    [*] Using existing archive folder from env (ID: {archive_id})")
    else:
        archive_id = create_or_get_drive_folder(drive_service, "archive", parent_id=root_id)

    env_niche_map = {
        "indian_finance": "DRIVE_FOLDER_INDIAN_FINANCE",
        "ai_workflows": "DRIVE_FOLDER_AI_WORKFLOWS",
        "desi_fitness": "DRIVE_FOLDER_DESI_FITNESS"
    }

    niche_folder_ids = {}
    for niche in NICHES:
        env_var = env_niche_map.get(niche)
        n_id = os.getenv(env_var) if env_var else None
        if n_id:
            print(f"    [*] Using existing {niche} folder from env (ID: {n_id})")
        else:
            # Check inside archive_id or root_id before creating new subfolder
            search_parents = list(dict.fromkeys([archive_id, root_id]))
            n_id = create_or_get_drive_folder(
                drive_service,
                niche,
                parent_id=archive_id,
                search_parent_ids=search_parents
            )
        niche_folder_ids[niche] = n_id

    return root_id, archive_id, niche_folder_ids


def create_master_sheet(sheets_service, drive_service, parent_folder_id, sheet_id=None):
    print("\n[*] Setting up Master Google Sheet (Content_Schedule, Config_Tokens, System_Audit_Logs)...")
    
    if sheet_id:
        sheet_id = sheet_id.strip()
        print(f"    [*] Using provided Master Sheet (ID: {sheet_id})")
    else:
        query = f"(name = 'AutoGram_Master_Engine_2026' or name = 'AutoGram Master Content Tracker') and mimeType = 'application/vnd.google-apps.spreadsheet' and trashed = false and '{parent_folder_id}' in parents"
        results = drive_service.files().list(
            q=query,
            spaces='drive',
            fields='files(id, name)',
            supportsAllDrives=True,
            includeItemsFromAllDrives=True
        ).execute()
        items = results.get('files', [])

        if items:
            sheet_id = items[0]['id']
            print(f"    [*] Found existing Master Sheet (ID: {sheet_id})")
        else:
            # Create blank spreadsheet directly inside parent_folder_id to avoid 0 GB service account quota HttpError 403
            file_metadata = {
                "name": "AutoGram_Master_Engine_2026",
                "mimeType": "application/vnd.google-apps.spreadsheet",
                "parents": [parent_folder_id]
            }
            sheet_file = drive_service.files().create(
                body=file_metadata,
                fields="id",
                supportsAllDrives=True
            ).execute()
            sheet_id = sheet_file.get("id")
            print(f"    [+] Created Master Sheet (ID: {sheet_id})")

    # Configure tabs: Content_Schedule (update Sheet1), Config_Tokens (addSheet), System_Audit_Logs (addSheet)
    spreadsheet = sheets_service.spreadsheets().get(spreadsheetId=sheet_id).execute()
    existing_sheets = spreadsheet.get('sheets', [])
    first_sheet_id = existing_sheets[0]['properties']['sheetId'] if existing_sheets else 0
    existing_sheet_titles = [s['properties']['title'] for s in existing_sheets]

    config_requests = []
    content_schedule_sheet_id = first_sheet_id
    if "Content_Schedule" not in existing_sheet_titles:
        config_requests.append({
            'updateSheetProperties': {
                'properties': {
                    'sheetId': first_sheet_id,
                    'title': 'Content_Schedule',
                    'gridProperties': {
                        'rowCount': 1000,
                        'columnCount': len(SHEET_COLUMNS),
                        'frozenRowCount': 1
                    }
                },
                'fields': 'title,gridProperties.rowCount,gridProperties.columnCount,gridProperties.frozenRowCount'
            }
        })
    else:
        for s in existing_sheets:
            if s['properties']['title'] == "Content_Schedule":
                content_schedule_sheet_id = s['properties']['sheetId']

    config_tokens_sheet_id = 1 if first_sheet_id != 1 else 101
    if "Config_Tokens" not in existing_sheet_titles:
        config_requests.append({
            'addSheet': {
                'properties': {
                    'sheetId': config_tokens_sheet_id,
                    'title': 'Config_Tokens',
                    'gridProperties': {
                        'rowCount': 20,
                        'columnCount': len(CONFIG_TOKEN_COLUMNS),
                        'frozenRowCount': 1
                    }
                }
            }
        })
    else:
        for s in existing_sheets:
            if s['properties']['title'] == "Config_Tokens":
                config_tokens_sheet_id = s['properties']['sheetId']

    audit_logs_sheet_id = 2 if first_sheet_id != 2 else 102
    if "System_Audit_Logs" not in existing_sheet_titles:
        config_requests.append({
            'addSheet': {
                'properties': {
                    'sheetId': audit_logs_sheet_id,
                    'title': 'System_Audit_Logs',
                    'gridProperties': {
                        'rowCount': 500,
                        'columnCount': 6,
                        'frozenRowCount': 1
                    }
                }
            }
        })
    else:
        for s in existing_sheets:
            if s['properties']['title'] == "System_Audit_Logs":
                audit_logs_sheet_id = s['properties']['sheetId']

    if config_requests:
        sheets_service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={'requests': config_requests}
        ).execute()
        print("    [+] Configured tabs: Content_Schedule, Config_Tokens, System_Audit_Logs")

    # Prepopulate Header Rows and Initial Config Rows
    header_data = [
        {
            'range': 'Content_Schedule!A1:T1',
            'values': [SHEET_COLUMNS]
        },
        {
            'range': 'Config_Tokens!A1:F1',
            'values': [CONFIG_TOKEN_COLUMNS]
        },
        {
            'range': 'System_Audit_Logs!A1:F1',
            'values': [["Timestamp_UTC", "Event_Type", "Niche", "Job_ID", "Status", "Details"]]
        }
    ]

    tokens_need_init = True
    if "Config_Tokens" in existing_sheet_titles:
        try:
            res = sheets_service.spreadsheets().values().get(spreadsheetId=sheet_id, range='Config_Tokens!A2:A4').execute()
            if res.get('values'):
                tokens_need_init = False
        except Exception:
            pass

    if tokens_need_init:
        header_data.append({
            'range': 'Config_Tokens!A2:F4',
            'values': [
                ["indian_finance", "", "", "", "60", "INITIAL_SETUP_REQUIRED"],
                ["ai_workflows", "", "", "", "60", "INITIAL_SETUP_REQUIRED"],
                ["desi_fitness", "", "", "", "60", "INITIAL_SETUP_REQUIRED"]
            ]
        })

    sheets_service.spreadsheets().values().batchUpdate(
        spreadsheetId=sheet_id,
        body={'valueInputOption': 'RAW', 'data': header_data}
    ).execute()

    # Format Headers (Dark Teal background, Bold White text)
    format_requests = [
        {
            'repeatCell': {
                'range': {
                    'sheetId': content_schedule_sheet_id,
                    'startRowIndex': 0,
                    'endRowIndex': 1,
                    'startColumnIndex': 0,
                    'endColumnIndex': len(SHEET_COLUMNS)
                },
                'cell': {
                    'userEnteredFormat': {
                        'backgroundColor': {'red': 0.12, 'green': 0.25, 'blue': 0.35},
                        'textFormat': {'bold': True, 'foregroundColor': {'red': 1.0, 'green': 1.0, 'blue': 1.0}}
                    }
                },
                'fields': 'userEnteredFormat(backgroundColor,textFormat)'
            }
        },
        {
            'repeatCell': {
                'range': {
                    'sheetId': config_tokens_sheet_id,
                    'startRowIndex': 0,
                    'endRowIndex': 1,
                    'startColumnIndex': 0,
                    'endColumnIndex': len(CONFIG_TOKEN_COLUMNS)
                },
                'cell': {
                    'userEnteredFormat': {
                        'backgroundColor': {'red': 0.2, 'green': 0.15, 'blue': 0.35},
                        'textFormat': {'bold': True, 'foregroundColor': {'red': 1.0, 'green': 1.0, 'blue': 1.0}}
                    }
                },
                'fields': 'userEnteredFormat(backgroundColor,textFormat)'
            }
        }
    ]
    sheets_service.spreadsheets().batchUpdate(
        spreadsheetId=sheet_id,
        body={'requests': format_requests}
    ).execute()

    return sheet_id


def main():
    parser = argparse.ArgumentParser(description="AutoGram Cloud Engine - Google Workspace Initializer")
    parser.add_argument(
        "--root-folder-id",
        default=os.getenv("DRIVE_ROOT_FOLDER_ID"),
        help="Existing shared Google Drive folder ID (or read from DRIVE_ROOT_FOLDER_ID env)"
    )
    parser.add_argument(
        "--sheet-id",
        default=os.getenv("GOOGLE_SHEET_ID"),
        help="Existing Google Sheet ID to configure (or read from GOOGLE_SHEET_ID env)"
    )
    args = parser.parse_args()

    print("=" * 70)
    print("AutoGram Cloud Engine - Google Workspace Initializer (Serverless Edition)")
    print("=" * 70)

    creds = get_credentials()
    drive_service = build('drive', 'v3', credentials=creds)
    sheets_service = build('sheets', 'v4', credentials=creds)

    root_id, archive_id, niche_folder_ids = setup_drive_structure(
        drive_service,
        root_folder_id=args.root_folder_id
    )
    sheet_id = create_master_sheet(
        sheets_service,
        drive_service,
        root_id,
        sheet_id=args.sheet_id
    )

    print("\n" + "=" * 70)
    print("[SUCCESS] Google Drive and Google Sheets Initialized Successfully!")
    print("=" * 70)
    print("\nConfigure these in GitHub Repository Secrets and your local .env:\n")
    print(f"GOOGLE_SHEET_ID={sheet_id}")
    print(f"DRIVE_ROOT_FOLDER_ID={root_id}")
    print(f"DRIVE_ARCHIVE_FOLDER_ID={archive_id}")
    print(f"DRIVE_FOLDER_INDIAN_FINANCE={niche_folder_ids['indian_finance']}")
    print(f"DRIVE_FOLDER_AI_WORKFLOWS={niche_folder_ids['ai_workflows']}")
    print(f"DRIVE_FOLDER_DESI_FITNESS={niche_folder_ids['desi_fitness']}")
    print("\n" + "=" * 70)
    print("Note: In Google Drive, share the 'AutoGram_Engine' folder with your personal Gmail")
    print("address so you can view and edit the sheet directly from Google Sheets mobile app.")
    print("=" * 70 + "\n")


if __name__ == "__main__":
    main()
