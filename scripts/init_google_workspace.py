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
    "Error_Log"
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


def create_or_get_drive_folder(drive_service, folder_name, parent_id=None):
    query = f"name = '{folder_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    if parent_id:
        query += f" and '{parent_id}' in parents"

    results = drive_service.files().list(q=query, spaces='drive', fields='files(id, name)').execute()
    items = results.get('files', [])

    if items:
        print(f"    [*] Found existing folder '{folder_name}' (ID: {items[0]['id']})")
        return items[0]['id']

    file_metadata = {
        'name': folder_name,
        'mimeType': 'application/vnd.google-apps.folder'
    }
    if parent_id:
        file_metadata['parents'] = [parent_id]

    folder = drive_service.files().create(body=file_metadata, fields='id').execute()
    print(f"    [+] Created folder '{folder_name}' (ID: {folder.get('id')})")
    return folder.get('id')


def setup_drive_structure(drive_service):
    print("\n[*] Initializing 5 TB Google Drive directory hierarchy...")
    root_id = create_or_get_drive_folder(drive_service, "AutoGram_Engine")
    archive_id = create_or_get_drive_folder(drive_service, "archive", parent_id=root_id)

    niche_folder_ids = {}
    for niche in NICHES:
        n_id = create_or_get_drive_folder(drive_service, niche, parent_id=archive_id)
        niche_folder_ids[niche] = n_id

    return root_id, archive_id, niche_folder_ids


def create_master_sheet(sheets_service, drive_service, parent_folder_id):
    print("\n[*] Setting up Master Google Sheet (Content_Schedule, Config_Tokens, System_Audit_Logs)...")
    
    query = f"name = 'AutoGram Master Content Tracker' and mimeType = 'application/vnd.google-apps.spreadsheet' and trashed = false and '{parent_folder_id}' in parents"
    results = drive_service.files().list(q=query, spaces='drive', fields='files(id, name)').execute()
    items = results.get('files', [])

    if items:
        sheet_id = items[0]['id']
        print(f"    [*] Found existing Master Sheet (ID: {sheet_id})")
        return sheet_id

    spreadsheet_body = {
        'properties': {
            'title': 'AutoGram Master Content Tracker'
        },
        'sheets': [
            {
                'properties': {
                    'sheetId': 0,
                    'title': 'Content_Schedule',
                    'gridProperties': {
                        'rowCount': 1000,
                        'columnCount': len(SHEET_COLUMNS),
                        'frozenRowCount': 1
                    }
                }
            },
            {
                'properties': {
                    'sheetId': 1,
                    'title': 'Config_Tokens',
                    'gridProperties': {
                        'rowCount': 20,
                        'columnCount': len(CONFIG_TOKEN_COLUMNS),
                        'frozenRowCount': 1
                    }
                }
            },
            {
                'properties': {
                    'sheetId': 2,
                    'title': 'System_Audit_Logs',
                    'gridProperties': {
                        'rowCount': 500,
                        'columnCount': 6,
                        'frozenRowCount': 1
                    }
                }
            }
        ]
    }

    spreadsheet = sheets_service.spreadsheets().create(
        body=spreadsheet_body,
        fields='spreadsheetId'
    ).execute()
    sheet_id = spreadsheet.get('spreadsheetId')
    print(f"    [+] Created Master Sheet (ID: {sheet_id})")

    # Move sheet into AutoGram_Engine root folder
    file = drive_service.files().get(fileId=sheet_id, fields='parents').execute()
    previous_parents = ",".join(file.get('parents', []))
    drive_service.files().update(
        fileId=sheet_id,
        addParents=parent_folder_id,
        removeParents=previous_parents,
        fields='id, parents'
    ).execute()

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
            'range': 'Config_Tokens!A2:F4',
            'values': [
                ["indian_finance", "", "", "", "60", "INITIAL_SETUP_REQUIRED"],
                ["ai_workflows", "", "", "", "60", "INITIAL_SETUP_REQUIRED"],
                ["desi_fitness", "", "", "", "60", "INITIAL_SETUP_REQUIRED"]
            ]
        },
        {
            'range': 'System_Audit_Logs!A1:F1',
            'values': [["Timestamp_UTC", "Event_Type", "Niche", "Job_ID", "Status", "Details"]]
        }
    ]

    sheets_service.spreadsheets().values().batchUpdate(
        spreadsheetId=sheet_id,
        body={'valueInputOption': 'RAW', 'data': header_data}
    ).execute()

    # Format Headers (Dark Teal background, Bold White text)
    format_requests = [
        {
            'repeatCell': {
                'range': {
                    'sheetId': 0,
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
                    'sheetId': 1,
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
    print("=" * 70)
    print("AutoGram Cloud Engine - Google Workspace Initializer (Serverless Edition)")
    print("=" * 70)

    creds = get_credentials()
    drive_service = build('drive', 'v3', credentials=creds)
    sheets_service = build('sheets', 'v4', credentials=creds)

    root_id, archive_id, niche_folder_ids = setup_drive_structure(drive_service)
    sheet_id = create_master_sheet(sheets_service, drive_service, root_id)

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
