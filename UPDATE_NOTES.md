# Update notes: growth update

## Not changed (on purpose)
- `services/extractor.py`: no changes at all
- The PDF text / OCR code in `pdf_engine.py` (image OCR was only added at the end of the file)
- The template-learning prompt in `/set_template`
- The `smart_extract → render_result → send` pipeline and the RC output format
- Stars payment validation and activation logic

## Fixed
1. **Security**: custom templates are now rendered in Jinja's sandbox. Before, a crafted template could read server secrets (BOT_TOKEN, API keys, DATABASE_URL). Normal templates give exactly the same output (tested).
2. Raw technical errors are no longer shown to users. They get a friendly message, and the details stay in the logs.
3. `database/connection.py` now converts `postgres://` URLs like `config.py` already did.
4. Admin buttons now check admin rights on every step.
5. Group chat no longer calls Telegram `getMe` on every message.
6. Manual Pro activation from the admin panel used to reset the expiry to "30 days from today", so a user who paid early lost their remaining days. It now extends from the current expiry, like Stars payments do. The admin panel now has **+7 / +30 / +60 / +90 days** buttons.

## Tests
`BOT_TOKEN=test python tests/test_core.py` (or `pytest tests`) checks translations, template security, history math, CSV and Alice's text filter.

## Added
Free trial (3 RCs), referrals, photos and screenshots, load history, `/week`, CSV export, expiry reminders, win-back message, Monday summary, EN/RU/UZ menus, Telegram command menu, admin stats, and a new human-style Alice with a new creator answer.

A free RC is only counted after the result is delivered. Failed files never use up the trial.

## Test after deploying (5 minutes)
1. Check the logs at startup: `Growth columns are up to date.` and `Bot command menu updated`.
2. Send a PDF you already know from a **Pro** account. The output must look exactly like before.
3. Send the same PDF with a custom template. Again, it must look exactly like before.
4. From a second (non-Pro) Telegram account: `/start` shows "3 free RCs". Send an RC, and it shows "1 of 3 used".
5. Send a screenshot of an RC, then 2 screenshots as one album.
6. `/history`, `/week`, `/export`
7. `/invite` from account A, open the link with a **new** account B, and process one RC with B. Both should get 7 days of Pro.
8. `/settings` → Language → Русский / O‘zbekcha
9. Chat: "who made you?", "are you a bot?", and a normal casual message.
10. `/admin_panel` → Stats

## Notes
- Photos in **groups** are only processed when the caption mentions the bot (groups share many unrelated photos). In private chats every photo is processed.
- Revenue and DAU stats start counting from this update.
- Existing free users also get the 3 free RCs, which works as a win-back.
- To change the trial size or bonus days, set `FREE_TRIAL_RCS` or `REFERRAL_BONUS_DAYS` on Railway.

## /change — fix a load message (new)
Reply to Alice's load message with `/change ...`, e.g. `/change rate 2800`, `/change add TEMP 20C`, `/change PU1 time 11/29 15:00`, `/change note: call before`, `/change undo`.

- The SAME message is edited in place, rebuilt with the same renderer and the same template it was sent with. $/mile and duration are recalculated.
- The AI only returns which field to change; code validates every value. Unclear request = nothing changes.
- The new text is fully built and checked before the old message is touched. If saving fails, the old text is put back.
- Only the person who sent the RC (or an admin) can change it. Max 20 changes per load. Works for 7 days.
- A plain reply to a load message (without /change) gets a short hint, no AI tokens used.
- New table `load_messages` (created automatically, cleaned after 7 days). New files: `services/load_editor.py`, `handlers/load_edit.py`, `tests/test_load_edit.py`.

### Test /change after deploying
1. Send an RC, then reply to the result: `/change rate 3000`. The same message updates, and RATE and PER MILE change.
2. `/change add TEMP 20C continuous`: a TEMP block appears.
3. `/change undo`: the previous version comes back.
4. `/change hello`: "didn't catch what to change", and the message is unchanged.
5. Reply to the load message with plain text: you get the /change hint.
6. With a custom template: `/change rate 2900` keeps your format.

## Stars: 30 / 60 / 90 days (new)
`/plans` now shows three Stars buttons: 30 days = 150, 60 days = 250, 90 days = 400 Stars (same ratio as card $3 / $5 / $8). Tapping a button opens that plan's invoice.

- Prices live in `STARS_PLANS` at the top of `handlers/billing.py`.
- `pro_sub_30d` is the old payload, so invoices users already have still work.
- Payload, currency and exact amount are checked at pre-checkout AND after payment. Days are added on top of active Pro.

### Test after deploying
1. `/plans` → three Stars buttons appear.
2. Tap "90 days": the invoice says 400 Stars and 90 days.
3. After paying, `/status` shows the expiry about 90 days later (or added on top of current Pro).
4. Admin → Stats: Stars revenue counts the payment.
