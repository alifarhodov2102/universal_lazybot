# Lazy Alice 🥱💅

Telegram bot for US trucking. Drivers and dispatchers send a **Rate Confirmation** (PDF, photo or screenshot) and Alice replies with a clean, ready-to-send load message in their own format.

## Features

- **RC extraction**: broker, load #, references, every pickup and delivery, rate, miles, weight, reefer temperature
- **PDF, scanned PDF, photo and screenshot** (OCR). Several screenshots of one RC are sent as one album
- **Custom templates**: the user pastes one formatted load message, and Alice learns the format
- **/change**: reply to a load message to fix the rate, times, temperature or add a note. The same message is updated
- **Free trial**: 3 free RCs for every account
- **Referrals**: `/invite` link. When the invited driver processes their first RC, both get 7 days of Pro
- **Load history**: `/history`, `/week` (gross, miles, $/mile, best load), `/export` (CSV for Excel / Google Sheets)
- **Retention**: reminders 3 days and 1 day before Pro expires, a "come back" message 7 days after it lapses, and a weekly summary every Monday
- **English / Russian / Uzbek** menus (auto-detected, can be changed in `/settings`)
- **Alice chat**: natural, human-style conversation with 24-hour memory, in the user's language
- **Payments**: Telegram Stars (automatic) and manual card payment (admin activation)
- **Admin panel** (`/admin_panel`): users, DAU/WAU, trial → paid conversion, referrals, Stars revenue, RC volume, broadcast, DB backup

## User commands

| Command | What it does |
|---|---|
| `/start` | Main menu |
| `/change ...` | Reply to a load message to fix it (rate, times, TEMP, notes, undo) |
| `/history` | Last 10 loads |
| `/week` | This week's earnings |
| `/export` | All loads as CSV |
| `/delete_history` | Delete stored load summaries |
| `/invite` | Referral link |
| `/plans` | Pro plans |
| `/status` | Subscription and trial status |
| `/set_template`, `/my_template`, `/reset_template` | Custom format |
| `/settings`, `/language` | Language and weekly summary |
| `/privacy`, `/help` | Info |

## Environment variables

| Variable | Required | Default | Notes |
|---|---|---|---|
| `BOT_TOKEN` | yes | | Telegram bot token |
| `DEEPSEEK_API_KEY` | yes | | AI extraction and chat |
| `DATABASE_URL` | no | local SQLite | `postgres://` URLs are converted automatically |
| `ADMIN_IDS` | no | | Comma-separated Telegram IDs |
| `FREE_TRIAL_RCS` | no | `3` | Free RCs per account |
| `REFERRAL_BONUS_DAYS` | no | `7` | Pro days for both people |
| `WEEKLY_SUMMARY_HOUR_UTC` | no | `14` | Monday hour for the weekly summary (14 UTC = 9 AM US Eastern) |
| `MAX_CONCURRENT_JOBS` / `MAX_CONCURRENT_OCR` / `MAX_CONCURRENT_AI` | no | `3` / `1` / `4` | Load limits |

## Run

```bash
pip install -r requirements.txt   # also needs poppler-utils and tesseract-ocr
python main.py
```

Or with Docker: `docker build -t lazy-alice . && docker run --env-file .env lazy-alice`

## Database

Tables are created automatically. On startup the bot **only adds** missing columns and tables (never drops or resets anything), so existing users, Pro subscriptions, expiry dates and templates are kept. Works on both SQLite and PostgreSQL.

New tables: `load_records` (short load summaries, not the document), `payments` (revenue log), `user_activity` (one row per active user per day).

## Project structure

```
main.py                 startup, migrations, routers, background tasks
config.py               environment settings
database/               SQLAlchemy models and engine
handlers/
  start.py              /start, referrals, templates, help, privacy
  processor.py          PDF / photo queue, trial, extraction pipeline
  chat.py               Alice conversation
  billing.py            Stars payments, /plans, /status
  growth.py             invite, history, week, export, language, reminders
  load_edit.py          /change: edit a sent load message in place
  settings.py           /settings
  admin.py              admin panel and stats
services/
  pdf_engine.py         PDF text, PDF OCR, image OCR
  extractor.py          AI + fallback extraction
  renderer.py           Telegram output (sandboxed templates)
  accounts.py           trial, Pro extension, referrals, load history
  load_editor.py        /change: validation, rebuild, storage
utils/
  i18n.py               EN / RU / UZ texts
  middlewares.py        throttling, subscription, activity tracking
```

Support: [@lazyalice_admin](https://t.me/lazyalice_admin)
