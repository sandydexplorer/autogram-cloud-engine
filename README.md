# AutoGram Cloud Engine (Serverless Zero-Card Edition)

> **Autonomous, 100% ZERO-CARD Serverless Vertical Video Cloud Engine**  
> Runs 24/7 using **GitHub Actions + Cloudflare Workers (Free) + Cloudinary (Free) + 5 TB Google Drive**.  
> Requires **zero credit cards**, zero cloud virtual machines, zero Docker/n8n maintenance, and allows complete review and approval of daily short-form videos from your mobile phone via Telegram.

---

## 📑 Table of Contents
1. [Architecture Overview & 3 Niche Pairs](#1-architecture-overview--3-niche-pairs)
2. [Zero-Card Free-Tier Components](#2-zero-card-free-tier-components)
3. [Step 1: Collect Free API Credentials](#3-step-1-collect-free-api-credentials)
4. [Step 2: Initialize Google Drive & Master Google Sheet](#4-step-2-initialize-google-drive--master-google-sheet)
5. [Step 3: Configure GitHub Repository Secrets](#5-step-3-configure-github-repository-secrets)
6. [Step 4: Deploy Cloudflare Worker Telegram Relay](#6-step-4-deploy-cloudflare-worker-telegram-relay)
7. [Step 5: Daily Mobile Approval & Publishing](#7-step-5-daily-mobile-approval--publishing)
8. [2026 Copyright, Originality & Monetization Safeguards](#8-2026-copyright-originality--monetization-safeguards)
9. [Token Lifecycle & Google Sheet Storage](#9-token-lifecycle--google-sheet-storage)

---

## 1. Architecture Overview & 3 Niche Pairs

AutoGram Cloud Engine generates original, copyright-compliant vertical short-form videos (`1080x1920`, 30–45s) across 3 distinct niche pairs (6 total channels/profiles):

1. **Pair 1 (`indian_finance`):** Indian Personal Finance, Tax Rules & Smart Investing
   - *Voice:* `en-IN-PrabhatNeural` | *Theme:* Emerald Glass & Gold Accent
2. **Pair 2 (`ai_workflows`):** AI Tools, Automation & Career Productivity (`@stackpulse.ai`)
   - *Voice:* `en-IN-NeerjaNeural` | *Theme:* Cyber Navy & Electric Violet
3. **Pair 3 (`desi_fitness`):** High-Protein Indian Nutrition, Meal Prep & Fitness (`@desimacros`)
   - *Voice:* `en-IN-PrabhatNeural` | *Theme:* Dark Zinc & Sunset Orange

---

## 2. Zero-Card Free-Tier Components

Every component runs indefinitely on 100% free-tier services without entering credit card details:

| Service | Free Tier Allocation | No Credit Card Required? |
| :--- | :--- | :---: |
| **GitHub Actions** | 2,000 Linux runner minutes/month | ✅ YES |
| **Cloudflare Workers** | 100,000 requests/day | ✅ YES |
| **Cloudinary** | 25 monthly transformation/storage credits (temporary buffer only) | ✅ YES |
| **Google Drive** | Permanent video archive using your existing 5 TB Google Drive | ✅ YES |
| **Google Sheets** | Master database, 30-row deduplication & token store | ✅ YES |
| **Google AI Studio** | Gemini 3.5 / 2.5 Flash-Lite API | ✅ YES |
| **Pixabay** | Commercial-safe stock video & photo APIs | ✅ YES |
| **Microsoft edge-tts** | Indian English neural voices | ✅ YES |
| **Telegram Bot API** | Mobile push notifications & inline review buttons | ✅ YES |

---

## 3. Step 1: Collect Free API Credentials

Collect these free credentials:

1. **Google AI Studio (Gemini):** Visit [aistudio.google.com](https://aistudio.google.com/) and create a free API key (`GEMINI_API_KEY`).
2. **B-Roll API (Pixabay):**
   - Sign up at [pixabay.com/api/docs](https://pixabay.com/api/docs/) to copy your API key (`PIXABAY_API_KEY`).
3. **Cloudinary (No Card Needed):**
   - Sign up at [cloudinary.com](https://cloudinary.com/) (select the Free tier).
   - In Dashboard, copy: `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, and `CLOUDINARY_API_SECRET`.
4. **Telegram Bot:**
   - Message [@BotFather](https://t.me/BotFather) on Telegram to create your bot (`TELEGRAM_BOT_TOKEN`).
   - Message [@userinfobot](https://t.me/userinfobot) to get your numeric ID (`TELEGRAM_CHAT_ID`).
6. **Google Workspace & 5 TB Drive Storage:**
   - **Service Account (for Google Sheets):** Create a Service Account in [Google Cloud Console](https://console.cloud.google.com/), enable Drive & Sheets APIs, download key as `google_service_account.json` (`GOOGLE_SERVICE_ACCOUNT_JSON`). Editing existing sheets consumes 0 bytes of quota.
   - **Google OAuth 2.0 User Credentials (for 5 TB Drive Video Archiving):** Because Service Accounts have a 0 GB personal Drive quota and throw `storageQuotaExceeded` when uploading large `.mp4` binary files, video archiving uses personal OAuth 2.0 credentials (`YT_CLIENT_ID`, `YT_CLIENT_SECRET`, and `DRIVE_OAUTH_REFRESH_TOKEN` with `https://www.googleapis.com/auth/drive` scope). This uploads directly into your personal 5 TB Drive storage without quota issues.
7. **Instagram Creator Accounts (Meta Graph API):**
   - Create a Meta Developer App at [developers.facebook.com](https://developers.facebook.com/).
   - Obtain user IDs and long-lived tokens for your 3 profiles (`IG_USER_ID_1..3`, `IG_ACCESS_TOKEN_1..3`, `META_APP_ID`, `META_APP_SECRET`).
8. **YouTube Data API v3:**
   - Enable YouTube Data API v3 in Google Cloud Console.
   - Create OAuth 2.0 Web Client credentials (`YT_CLIENT_ID`, `YT_CLIENT_SECRET`) and refresh tokens for the 3 channels (`YT_REFRESH_TOKEN_1..3`).

---

## 4. Step 2: Initialize Google Drive & Master Google Sheet

Run the initialization script once on your local machine:

```bash
cd autogram-cloud-engine
pip install -r requirements.txt
python scripts/init_google_workspace.py
```

### What This Does:
- Creates the folder structure in your 5 TB Google Drive:
  ```text
  AutoGram_Engine/
    └── archive/
          ├── indian_finance/
          ├── ai_workflows/
          └── desi_fitness/
  ```
- Creates the **AutoGram Master Content Tracker** spreadsheet with three tabs:
  - `Content_Schedule`: Video records with Cloudinary public IDs and full `Media_License_Log`.
  - `Config_Tokens`: Persistent store for auto-renewing Instagram tokens.
  - `System_Audit_Logs`: Operational audit logs.
- Prints the exact IDs to paste into your GitHub Secrets.

---

## 5. Step 3: Configure GitHub Repository Secrets

Push this repository to your GitHub account (public or private):

```bash
git init
git add .
git commit -m "AutoGram Serverless Zero-Card Engine"
git branch -M main
git remote add origin https://github.com/<YOUR_USER>/autogram-cloud-engine.git
git push -u origin main
```

In GitHub, navigate to **Settings > Secrets and variables > Actions > New repository secret** and add:

- `GEMINI_API_KEY`
- `PIXABAY_API_KEY`
- `CLOUDINARY_CLOUD_NAME`
- `CLOUDINARY_API_KEY`
- `CLOUDINARY_API_SECRET`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `GOOGLE_SHEET_ID`
- `GOOGLE_SERVICE_ACCOUNT_JSON` *(paste the complete JSON file content as a string)*
- `DRIVE_ROOT_FOLDER_ID`
- `DRIVE_ARCHIVE_FOLDER_ID`
- `DRIVE_FOLDER_INDIAN_FINANCE`
- `DRIVE_FOLDER_AI_WORKFLOWS`
- `DRIVE_FOLDER_DESI_FITNESS`
- `DRIVE_OAUTH_REFRESH_TOKEN` *(Personal OAuth 2.0 refresh token for 5 TB Drive video uploads)*
- `META_APP_ID`
- `META_APP_SECRET`
- `IG_USER_ID_1`, `IG_ACCESS_TOKEN_1`
- `IG_USER_ID_2`, `IG_ACCESS_TOKEN_2`
- `IG_USER_ID_3`, `IG_ACCESS_TOKEN_3`
- `YT_CLIENT_ID`, `YT_CLIENT_SECRET`
- `YT_REFRESH_TOKEN_1`, `YT_REFRESH_TOKEN_2`, `YT_REFRESH_TOKEN_3`

---

## 6. Step 4: Deploy Cloudflare Worker Telegram Relay

1. Log into [Cloudflare Dashboard](https://dash.cloudflare.com/) (Free plan, no card needed).
2. Go to **Workers & Pages > Create Application > Create Worker**.
3. Name it (e.g. `autogram-telegram-relay`) and click **Deploy**.
4. Click **Edit Code**, paste the entire code from [`cloudflare-worker/worker.js`](file:///c:/Users/SandyPC/My%20Drive/ContentAutoGen/autogram-cloud-engine/cloudflare-worker/worker.js), and click **Deploy**.
5. In Worker **Settings > Variables**, add:
   - `TELEGRAM_BOT_TOKEN` : Bot token from @BotFather
   - `TELEGRAM_CHAT_ID` : Your numeric ID from @userinfobot
   - `GITHUB_PAT` : A GitHub Personal Access Token (generate at GitHub > Settings > Developer Settings > Personal Access Tokens with `repo` scope)
   - `GITHUB_OWNER` : Your GitHub username
   - `GITHUB_REPO` : `autogram-cloud-engine` (or your repository name)
6. Register the webhook with Telegram by running:
   ```bash
   python cloudflare-worker/set_webhook.py --worker_url https://autogram-telegram-relay.<your-subdomain>.workers.dev
   ```

---

## 7. Step 5: Daily Mobile Approval & Publishing

### Scheduled Automated Run
Every morning at **06:00, 06:10, and 06:20 AM IST**, GitHub Actions triggers workflow `01_daily_trend_and_render.yml`.

### Telegram Notification On Your Mobile Phone:
You receive the generated video preview directly in Telegram with 3 inline buttons:
```text
🎬 NEW SHORT/REEL READY FOR APPROVAL

📌 Niche: indian_finance
🏷️ Title: 3 Hidden Tax Hacks Under New Regime for 2026
⏱️ Duration: 38.4s

🗣️ Hook: "Did you know you could legally save ₹75,000 extra under section 80CCD(2)?"

📜 Full Script:
[Spoken script displayed here...]

⚖️ License Provenance:
[Pixabay Video ID: 855523 | Creator: Tima] ; [Pixabay Image ID: 41209]...

[ Buttons: ]
[ ✅ Approve & Publish ]
[ 🔄 Regenerate ]   [ ❌ Reject ]
```

### When You Tap:
- **`✅ Approve & Publish`:**
  - Cloudflare Worker immediately triggers GitHub Actions `02_publish_handler.yml`.
  - Publishes to Instagram Reels via direct Cloudinary HTTPS URL.
  - Publishes to YouTube Shorts with 2026 altered/synthetic content disclosures.
  - Archives the video to `AutoGram_Engine/archive/{niche}` in your 5 TB Google Drive.
  - Deletes the temporary video from Cloudinary (free tier usage remains ~0 MB).
  - Updates Master Google Sheet (`Status = PUBLISHED`).
  - Replies on Telegram with live links: `https://youtube.com/shorts/...` and `https://instagram.com/reel/...`.
- **`🔄 Regenerate`:** Purges Cloudinary buffer, marks row `REGENERATING`, and initiates a new scout & render cycle.
- **`❌ Reject`:** Purges Cloudinary buffer and updates row to `REJECTED`.

---

## 8. 2026 Copyright, Originality & Monetization Safeguards

```text
┌─────────────────────────────────────────────────────────────┐
│                 2026 COMPLIANCE SAFEGUARDS                  │
├───────────────────────────────┬─────────────────────────────┤
│ 1. Script Anti-Plagiarism     │ Trend feeds strictly for 1  │
│                               │ keyword; 100% original math/│
│                               │ comparisons; no fake expert │
│                               │ personas (no doctor/SEBI/CA)│
├───────────────────────────────┼─────────────────────────────┤
│ 2. Visual Provenance Log      │ Pixabay Videos (with Image  │
│                               │ zoompan fallback); audio    │
│                               │ stripped (-an); exact clip  │
│                               │ IDs logged in sheets.       │
├───────────────────────────────┼─────────────────────────────┤
│ 3. Transformative Editing     │ 5–6 cuts; Pillow data cards │
│                               │ overlaid; dynamic captions. │
├───────────────────────────────┼─────────────────────────────┤
│ 4. Zero Content ID Audio      │ Microsoft edge-tts + 100%   │
│                               │ NumPy/SciPy synthesized     │
│                               │ ambient tone (-26dB).       │
├───────────────────────────────┼─────────────────────────────┤
│ 5. Platform Disclosures       │ Altered/synthetic metadata  │
│                               │ sent in YouTube API payload │
│                               │ and video descriptions.     │
└───────────────────────────────┴─────────────────────────────┘
```

---

## 9. Token Lifecycle & Google Sheet Storage

Workflow `03_ig_token_refresher.yml` runs automatically on the **1st and 15th of every month** (`0 3 1,15 * *`).

It exchanges existing tokens for fresh 60-day tokens via the Meta Graph API and writes them into the `Config_Tokens` tab of your Master Google Sheet. This ensures the engine operates 24/7 forever with **zero token expiration interruptions**.
