# AutoGram Cloud Engine - Serverless Zero-Card Architecture (2026 Edition)

```mermaid
flowchart TD
    subgraph ScoutAndRender["Daily Generation: GitHub Actions (01_daily_trend_and_render.yml)"]
        CronIST["Staggered IST Cron (06:00, 06:10, 06:20)"] --> Dedup["Google Sheets 30-Row Deduplication"]
        Dedup --> Trends["Multi-Source Trends (Google Trends IN, Google News, Reddit IN)"]
        Trends --> Gemini["Gemini Flash-Lite (Original Script + 5-6 B-Roll + 2 Pillow Cards)"]
        Gemini --> Renderer["src/video_renderer.py (FFmpeg + edge-tts + NumPy/SciPy Ambient)"]
        Renderer --> CloudinaryUpload["Upload to Cloudinary Buffer (Direct HTTPS .mp4)"]
        CloudinaryUpload --> SheetAppend["Append Row to Google Sheet (PENDING_APPROVAL)"]
        SheetAppend --> TelegramPush["Telegram Push (Video Preview + Inline Buttons)"]
    end

    subgraph MobileGate["Mobile Operator Review (Telegram)"]
        TelegramPush --> MobileUser["Mobile Phone Notification (Telegram)"]
        MobileUser -- "Tap: Approve / Regen / Reject" --> CFWorker["Cloudflare Worker (Zero-Card Free Relay)"]
        CFWorker -- "answerCallbackQuery" --> MobileUser
        CFWorker -- "POST /dispatches repository_dispatch" --> GHDispatch["GitHub Actions Trigger"]
    end

    subgraph PublishEngine["Multi-Platform Publishing: GitHub Actions (02_publish_handler.yml)"]
        GHDispatch --> ReadSheet["Read Post Details from Master Google Sheet"]
        ReadSheet --> ReadTokens["Read Persistent Token from 'Config_Tokens' Tab"]
        ReadTokens --> IGReel["Instagram Graph API (Container + Publish)"]
        ReadTokens --> YTShort["YouTube Data API v3 (videos.insert + Altered/Synthetic Disclosures)"]
        IGReel & YTShort --> DriveArchive["Archive to 5 TB Google Drive (AutoGram_Engine/archive)"]
        DriveArchive --> PurgeCloudinary["Delete from Cloudinary (Usage remains ~0 MB)"]
        PurgeCloudinary --> SheetUpdate["Update Master Sheet: Status = PUBLISHED"]
        SheetUpdate --> TelegramReport["Telegram Confirmation with Live Links"]
    end

    subgraph TokenMaintenance["Token Lifecycle: GitHub Actions (03_ig_token_refresher.yml)"]
        RefreshCron["Cron: 1st & 15th of Every Month"] --> RefreshCLI["src/refresh_ig_tokens.py"]
        RefreshCLI --> MetaGraph["Meta Graph fb_exchange_token"]
        MetaGraph --> SaveSheet["Persist 60-Day Tokens in Config_Tokens Tab"]
    end
```

---

## 1. Executive Summary & Zero-Card Serverless Blueprint

AutoGram Cloud Engine is a **100% Zero-Card, Serverless Cloud Media Production Engine**. It eliminates all cloud virtual machines (no Oracle Cloud, no Docker, no Caddy, no n8n) and executes entirely across free-tier serverless infrastructure:

| Component | Role | Tier & Pricing | Card Required? |
| :--- | :--- | :--- | :--- |
| **GitHub Actions** | Execution runner (Ubuntu 22.04 with FFmpeg & Python 3.11) | Free (2,000 mins/month) | **NO** |
| **Cloudflare Workers** | Ultra-low latency webhook relay for Telegram mobile taps | Free (100,000 reqs/day) | **NO** |
| **Cloudinary** | Temporary direct HTTPS video buffer for Instagram Graph API | Free (25 GB credits/month) | **NO** |
| **Google Drive** | 5 TB permanent video archive (`AutoGram_Engine/archive/`) | Existing 5 TB storage | **NO** |
| **Google Sheets** | Master database, 30-row deduplication & token store | Free (Google Workspace) | **NO** |
| **Google AI Studio** | Gemini 3.5 / 2.5 Flash-Lite script & visual generation | Free Tier API | **NO** |
| **Pixabay** | 9:16 portrait stock video & photography APIs (with Ken Burns zoompan) | Free Tier API | **NO** |
| **Microsoft edge-tts** | Indian English neural voices (`PrabhatNeural`, `NeerjaNeural`) | Free | **NO** |
| **Telegram Bot API** | Mobile preview & single-tap approval gate | Free | **NO** |

---

## 2. 2026 Copyright, Originality & Monetization Safeguards Preserved

1. **Anti-Plagiarism & Inauthentic Content Rules (Gemini Prompt Layer):**
   - Feeds are used strictly to identify a single underlying topic keyword. Reciting or copying news headlines is strictly prohibited.
   - Every script delivers 100% original educational value: fresh Indian-context hook, 1 concrete calculation or comparison, and an actionable takeaway.
   - **No Fake Expert Personas:** Explicitly prohibits claiming to be a doctor, certified nutritionist, SEBI-registered advisor, or CA. Standard disclaimers are automatically attached.
2. **100% Commercial-Cleared Visuals & Provenance Tracking:**
   - Gemini outputs 5 to 6 generic, brandless visual queries.
   - Source clips fetched via Pixabay Videos API (with Pixabay Images Ken Burns zoompan fallback) with audio stripped immediately (`-an`).
   - Every clip ID, creator name, and source URL is recorded into a `Media_License_Log` string stored permanently in Google Sheets.
3. **Transformative Dynamic Visual Editing:**
   - Stitches 5–6 cuts (3–6s each) synced to voiceover pacing.
   - Overlays 1–2 custom on-screen data/key-point cards generated via Pillow (rounded glassmorphism cards with niche-specific color gradients).
   - Centered 3-to-4-word `.ass` subtitles rendered in the mobile safe zone (`MarginV=430`).
4. **Zero Content ID Audio Risk:**
   - No third-party recorded music is used.
   - Voiceover is mixed with mathematically synthesized ambient audio generated natively via NumPy and SciPy at `-26dB`, guaranteeing 0.0% Content ID or Meta Rights Manager claims.
5. **Platform Disclosure Compliance:**
   - YouTube uploads include `selfDeclaredMadeForKids: false` and altered/synthetic content declaration metadata.

---

## 3. Storage Lifecycle: Cloudinary Buffer to 5 TB Google Drive

Because the Instagram Graph API requires an accessible, redirect-free public HTTPS `.mp4` URL to download and ingest video reels, and GitHub Actions runners terminate immediately after execution:
1. Video is rendered in the GitHub Actions runner temp directory.
2. The file is uploaded to Cloudinary: `upload_temp_to_cloudinary(video_path, public_id="reel_{job_id}")`.
3. The Cloudinary direct HTTPS URL is passed to Instagram Graph API during publishing.
4. The approved video is archived permanently to `AutoGram_Engine/archive/{niche}` in your 5 TB Google Drive.
5. `delete_from_cloudinary(public_id)` is called immediately.
6. **Result:** Cloudinary storage usage stays at virtually 0 MB, keeping you indefinitely within the free tier.

---

## 4. Master Google Sheet Schema

### Tab 1: `Content_Schedule`
1. `Post_ID` (Unique Job ID)
2. `Timestamp_IST`
3. `Niche` (`indian_finance` | `ai_workflows` | `desi_fitness`)
4. `Topic_Title` (Used for 30-row deduplication)
5. `Script_Hook`
6. `Full_Script`
7. `Broll_Queries`
8. `Visual_Card_1_Title`
9. `Visual_Card_1_Body`
10. `Visual_Card_2_Title`
11. `Visual_Card_2_Body`
12. `Status` (`PENDING_APPROVAL` | `PUBLISHED` | `REJECTED` | `REGENERATING`)
13. `Telegram_Message_ID`
14. `Public_MP4_URL` (Temporary Cloudinary direct URL)
15. `Cloudinary_Public_ID` (Used for automated purge)
16. `Media_License_Log` (Pixabay video & image provenance)
17. `Drive_Archive_ID` (Permanent 5 TB Google Drive file ID)
18. `YouTube_Video_ID` (Live YouTube Shorts ID)
19. `Instagram_Media_ID` (Live Instagram Reel ID)
20. `Error_Log`

### Tab 2: `Config_Tokens`
Stores auto-renewed Meta/Instagram long-lived tokens:
`Niche` | `IG_User_ID` | `IG_Access_Token` | `Last_Refreshed_UTC` | `Expiry_Days` | `Status`
