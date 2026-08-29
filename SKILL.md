---
name: telegram-today-gain
description: Telegram Today Gain workflow. Automatically extracts US & Taiwan brokerage holdings from screenshots/videos using Gemini 3.6 Flash Vision OCR, computes 20D baselines via MarketData.app/TWSE, and updates a live Google Sheet document via Telegram bot (@today_gain_roland_bot).
---

# Telegram Today Gain

A production-ready Telegram Bot workflow hosted on Railway that converts user-uploaded stock brokerage screenshots or video clips into live Google Sheet profit & loss reports with 100% pixel-accurate Gemini 3.6 Flash Vision OCR.

## Core Features

- **Telegram Bot Webhook**: Receives stock holdings screenshots & scrolling MP4 video clips (`@today_gain_roland_bot`).
- **Gemini 3.6 Flash Vision OCR**: Analyzes video frames & image pixels to extract exact stock tickers, share counts, cost prices, and PnL.
- **MarketData.app & TWSE Integration**: Fetches real-time price quotes, prior closes, and 20D completed session baselines.
- **Google Sheets API v4**: Updates the user's designated Google Sheet (`18Dchu0x7jcbO33anbd0m5dNkGhvWr1tlX8BubxO_llo`) automatically with 0 manual data entry.
- **Zero Fallback Overwrite**: Features a 120s processing timeout to handle large scrolling video payloads without overwriting existing spreadsheet data.

## Architecture & Components

```
User Telegram App ──> Telegram Bot Webhook ──> Railway (app.py)
                                                     │
               ┌─────────────────────────────────────┼─────────────────────────────────────┐
               ▼                                     ▼                                     ▼
   Gemini 3.6 Flash Vision OCR            MarketData.app / TWSE API                 Google Sheets API v4
 (Extracts symbols/shares/costs)       (Calculates 20D price baselines)        (Updates Live Google Sheet)
```

### 1. Telegram Webhook Handler (`app.py`)
- Endpoint: `POST /webhook/telegram`
- Environment Variables required:
  - `TELEGRAM_BOT_TOKEN`: Telegram bot credentials.
  - `GEMINI_API_KEY`: Google AI Studio key for Gemini 3.6 Flash Vision.
  - `GOOGLE_SERVICE_ACCOUNT_JSON`: GCP Service Account credentials with Sheets permissions.
  - `GOOGLE_SPREADSHEET_ID`: Target Google Sheet ID (`18Dchu0x7jcbO33anbd0m5dNkGhvWr1tlX8BubxO_llo`).
  - `MARKETDATA_TOKEN`: Token for US stock candle & quote history.

### 2. Gemini 3.6 Flash Vision OCR (`extract_holdings_with_gemini`)
- Model: `models/gemini-3.6-flash`
- Endpoint: `POST https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent`
- Timeout: `120s` (Handles high-resolution 20-second scrolling MP4 videos cleanly).

### 3. Google Sheets Writer (`update_google_sheet`)
- Scope: `https://www.googleapis.com/auth/spreadsheets`
- Action: Clears old values (`POST /values/A1:Z100:clear`) then writes new data (`PUT /values/A1?valueInputOption=USER_ENTERED`).

## Running & Deployment

### Local Health Verification
```bash
curl -s https://today-gain-production.up.railway.app/healthz
```

Expected output:
```json
{
  "status": "ok",
  "marketdata_configured": true,
  "telegram_configured": true,
  "google_sheets_configured": true,
  "gemini_api_configured": true
}
```

### Deploy to Railway
```bash
npx -y @railway/cli up --detach
```

### Push to GitHub Repository
```bash
git add .
git commit -m "Update Telegram Today Gain workflow with Gemini 3.6 Flash Vision OCR & Live Google Sheets API"
git push origin main
```
